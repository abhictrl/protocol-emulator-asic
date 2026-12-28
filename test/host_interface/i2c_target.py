"""Pin-level I2C write target for Tiny Tapeout shell tests.

The target observes resolved SDA/SCL, reconstructs address and payload
bytes independently of the firmware schedule, and drives SDA only for ACK
or NACK. SDA and SCL inputs are updated with a read-modify-write so host
handshake bits on uio_in[0] and uio_in[7] stay intact.

Drive and sample both occur on the falling system-clock edge, after the
controller outputs from the preceding rising edge have settled. Optional
release delays keep a line low after the controller or target lets go.
Drive-low remains immediate.
"""

from __future__ import annotations

from cocotb.simtime import get_sim_time
from cocotb.triggers import FallingEdge

SYS_CLK_NS = 20.0
PIN0_BIT = 2
SDA_BIT = 3
SCL_BIT = 4
PIN3_BIT = 5
SDA_MASK = 1 << SDA_BIT
SCL_MASK = 1 << SCL_BIT
PROTOCOL_MASK = 0x3C
HOST_MASK = 0x81


class I2cTargetError(AssertionError):
    """Raised when the I2C target sees an illegal bus sequence."""


def msb_first_bits(value: int) -> list[int]:
    return [(value >> index) & 1 for index in range(7, -1, -1)]


def assemble_msb_first(bits: list[int]) -> int:
    value = 0
    for bit in bits:
        value = ((value << 1) | (bit & 1)) & 0xFF
    return value


def set_i2c_inputs(dut, sda: int, scl: int) -> None:
    """Drive released SDA/SCL inputs without disturbing host handshake bits."""
    current = int(dut.uio_in.value)
    updated = (current & ~(SDA_MASK | SCL_MASK)) | ((sda & 1) << SDA_BIT) | ((scl & 1) << SCL_BIT)
    if updated != current:
        dut.uio_in.value = updated


def resolve_bus(dut) -> dict[str, int]:
    oe = int(dut.uio_oe.value)
    out = int(dut.uio_out.value)
    inn = int(dut.uio_in.value)
    sda_oe = (oe >> SDA_BIT) & 1
    scl_oe = (oe >> SCL_BIT) & 1
    sda_out = (out >> SDA_BIT) & 1
    scl_out = (out >> SCL_BIT) & 1
    sda = sda_out if sda_oe else (inn >> SDA_BIT) & 1
    scl = scl_out if scl_oe else (inn >> SCL_BIT) & 1
    return {
        "sda": sda,
        "scl": scl,
        "sda_oe": sda_oe,
        "scl_oe": scl_oe,
        "sda_out": sda_out,
        "scl_out": scl_out,
        "pin0_oe": (oe >> PIN0_BIT) & 1,
        "pin3_oe": (oe >> PIN3_BIT) & 1,
        "uio_oe": oe,
        "uio_out": out,
        "uio_in": inn,
        "rst_n": int(dut.rst_n.value),
    }


class RiseHold:
    """Digital delayed release. Drive-low is immediate."""

    def __init__(self, delay_ns: float = 0.0) -> None:
        self.delay_ns = float(delay_ns)
        self.level = 1
        self.release_at_ns: float | None = None

    def resolve(self, driven_low: bool, now_ns: float) -> int:
        if driven_low:
            self.level = 0
            self.release_at_ns = None
            return 0
        if self.level == 0:
            if self.release_at_ns is None:
                self.release_at_ns = now_ns + self.delay_ns
            if now_ns + 1e-9 < self.release_at_ns:
                return 0
        self.level = 1
        self.release_at_ns = None
        return 1


class I2cTarget:
    """External I2C write target and open-drain bus resolver."""

    def __init__(
        self,
        dut,
        address: int = 0x50,
        ack_address: bool = True,
        ack_data: bool = True,
        ack_delay_ns: float = 0.0,
        sda_rise_ns: float = 0.0,
        scl_rise_ns: float = 0.0,
    ) -> None:
        self.dut = dut
        self.address = address & 0x7F
        self.ack_address = ack_address
        self.ack_data = ack_data
        self.ack_delay_ns = float(ack_delay_ns)
        self.sda_line = RiseHold(sda_rise_ns)
        self.scl_line = RiseHold(scl_rise_ns)
        self.target_sda_low = False
        self.pending_ack: tuple[float, bool] | None = None
        self.active = False
        self.phase = "idle"
        self.bits: list[int] = []
        self.clocks = 0
        self.prev_sda = 1
        self.prev_scl = 1
        self.samples: list[dict[str, float | int]] = []
        self.transactions: list[dict[str, object]] = []
        self.current: dict[str, object] | None = None
        self.stopped = False
        self._task = None

    def configure(
        self,
        address: int | None = None,
        ack_address: bool | None = None,
        ack_data: bool | None = None,
        ack_delay_ns: float | None = None,
    ) -> None:
        if address is not None:
            self.address = address & 0x7F
        if ack_address is not None:
            self.ack_address = ack_address
        if ack_data is not None:
            self.ack_data = ack_data
        if ack_delay_ns is not None:
            self.ack_delay_ns = float(ack_delay_ns)

    def start(self):
        import cocotb

        self.stopped = False
        set_i2c_inputs(self.dut, 1, 1)
        self._task = cocotb.start_soon(self.run())
        return self._task

    def stop(self) -> None:
        self.stopped = True
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def _apply_pending_ack(self, now_ns: float) -> None:
        if self.pending_ack is not None and now_ns + 1e-9 >= self.pending_ack[0]:
            self.target_sda_low = self.pending_ack[1]
            self.pending_ack = None

    def _drive_external(self, snap: dict[str, int], now_ns: float) -> tuple[int, int]:
        controller_sda_low = bool(snap["sda_oe"] and snap["sda_out"] == 0)
        controller_scl_low = bool(snap["scl_oe"] and snap["scl_out"] == 0)
        sda = self.sda_line.resolve(controller_sda_low or self.target_sda_low, now_ns)
        scl = self.scl_line.resolve(controller_scl_low, now_ns)
        set_i2c_inputs(self.dut, sda, scl)
        return sda, scl

    def _observe(self, sda: int, scl: int, now_ns: float) -> None:
        prev_sda, prev_scl = self.prev_sda, self.prev_scl
        if prev_scl == 1 and scl == 1 and prev_sda == 1 and sda == 0:
            self.active = True
            self.phase = "address"
            self.bits = []
            self.clocks = 0
            self.target_sda_low = False
            self.pending_ack = None
            self.current = {
                "start_ns": now_ns,
                "address_byte": None,
                "payload": None,
                "acks": [],
                "stop_ns": None,
            }
            return
        if prev_scl == 1 and scl == 1 and prev_sda == 0 and sda == 1:
            if self.current is not None:
                self.current["stop_ns"] = now_ns
                self.transactions.append(self.current)
            self.active = False
            self.phase = "idle"
            self.target_sda_low = False
            self.pending_ack = None
            self.current = None
            return
        if not self.active:
            return
        if prev_scl == 0 and scl == 1:
            self.clocks += 1
            if self.clocks <= 8:
                self.bits.append(sda)
            elif self.clocks == 9 and self.current is not None:
                self.current["acks"].append(sda)
        if prev_scl == 1 and scl == 0:
            if self.clocks == 8:
                byte = assemble_msb_first(self.bits)
                if self.phase == "address":
                    if self.current is not None:
                        self.current["address_byte"] = byte
                    match = ((byte >> 1) == self.address) and ((byte & 1) == 0)
                    self.pending_ack = (now_ns + self.ack_delay_ns, match and self.ack_address)
                    self.phase = "ack_address"
                elif self.phase == "data":
                    if self.current is not None:
                        self.current["payload"] = byte
                    self.pending_ack = (now_ns + self.ack_delay_ns, self.ack_data)
                    self.phase = "ack_data"
            elif self.clocks == 9:
                self.target_sda_low = False
                self.pending_ack = None
                if self.phase == "ack_address":
                    acked = bool(self.current and self.current["acks"] and self.current["acks"][-1] == 0)
                    if acked:
                        self.phase = "data"
                        self.bits = []
                        self.clocks = 0
                    else:
                        self.phase = "nack_wait_stop"
                elif self.phase == "ack_data":
                    self.phase = "done"
                    self.bits = []
                    self.clocks = 0

    async def run(self) -> None:
        while not self.stopped:
            await FallingEdge(self.dut.clk)
            now_ns = float(get_sim_time(unit="ns"))
            if int(self.dut.rst_n.value) == 0:
                self.active = False
                self.phase = "idle"
                self.target_sda_low = False
                self.pending_ack = None
                self.current = None
                self.prev_sda = 1
                self.prev_scl = 1
                self.sda_line = RiseHold(self.sda_line.delay_ns)
                self.scl_line = RiseHold(self.scl_line.delay_ns)
                set_i2c_inputs(self.dut, 1, 1)
                continue
            snap = resolve_bus(self.dut)
            self._apply_pending_ack(now_ns)
            ext_sda, ext_scl = self._drive_external(snap, now_ns)
            # uio_in writes are not always visible to an immediate re-read, so
            # resolve from controller OE/OUT plus the external level just driven.
            resolved_sda = snap["sda_out"] if snap["sda_oe"] else ext_sda
            resolved_scl = snap["scl_out"] if snap["scl_oe"] else ext_scl
            self._observe(resolved_sda, resolved_scl, now_ns)
            # Re-drive after target ACK decisions so the pad sees the new SDA.
            ext_sda, ext_scl = self._drive_external(snap, now_ns)
            resolved_sda = snap["sda_out"] if snap["sda_oe"] else ext_sda
            resolved_scl = snap["scl_out"] if snap["scl_oe"] else ext_scl
            sample = {
                "time_ns": now_ns,
                "sda": resolved_sda,
                "scl": resolved_scl,
                "sda_oe": snap["sda_oe"],
                "scl_oe": snap["scl_oe"],
                "sda_out": snap["sda_out"],
                "scl_out": snap["scl_out"],
                "uio_oe": snap["uio_oe"],
                "uio_in": int(self.dut.uio_in.value),
            }
            self.samples.append(sample)
            self.prev_sda = int(resolved_sda)
            self.prev_scl = int(resolved_scl)
