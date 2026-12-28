"""Pin-level SPI peripheral for Tiny Tapeout shell tests.

The peripheral observes external CS# and SCLK, drives only MISO, and
assembles MOSI independently. Modes 0-3 share the same pin ownership.

MISO updates use a synchronous read-modify-write of uio_in[5] so host
handshake bits remain intact. Zero-delay responses are applied on the
falling clock edge after the controller outputs have settled.
"""

from __future__ import annotations

from cocotb.triggers import FallingEdge
from cocotb.simtime import get_sim_time

MOSI_BIT = 2
SCLK_BIT = 3
CS_BIT = 4
MISO_BIT = 5
MISO_MASK = 1 << MISO_BIT
PROTOCOL_OE_MASK = 0x3C
SYS_CLK_NS = 20.0

# Leading edge leaves CPOL. Trailing edge returns to CPOL.
# CPHA=0 samples on the leading edge and launches after CS# / trailing edges.
# CPHA=1 launches on leading edges and samples on trailing edges.
MODE_TIMING = {
    0: {"cpol": 0, "cpha": 0},
    1: {"cpol": 0, "cpha": 1},
    2: {"cpol": 1, "cpha": 0},
    3: {"cpol": 1, "cpha": 1},
}


class SpiPeripheralError(AssertionError):
    """Raised when the SPI peripheral sees an illegal sequence."""


def msb_first_bits(value: int) -> list[int]:
    return [(value >> index) & 1 for index in range(7, -1, -1)]


def assemble_msb_first(bits: list[int]) -> int:
    value = 0
    for bit in bits:
        value = ((value << 1) | (bit & 1)) & 0xFF
    return value


def set_miso_level(dut, level: int) -> None:
    """Drive protocol pin 3 without disturbing host handshake bits."""
    current = int(dut.uio_in.value)
    if level:
        updated = current | MISO_MASK
    else:
        updated = current & ~MISO_MASK
    if updated != current:
        dut.uio_in.value = updated


def protocol_snapshot(dut) -> dict[str, int]:
    oe = int(dut.uio_oe.value)
    out = int(dut.uio_out.value)
    driven = ((oe >> 2) & 0xF)
    return {
        "mosi": (out >> MOSI_BIT) & 1,
        "sclk": (out >> SCLK_BIT) & 1,
        "cs": (out >> CS_BIT) & 1,
        "miso": (int(dut.uio_in.value) >> MISO_BIT) & 1,
        "oe": driven,
        "uio_oe": oe,
        "cs_driven": 1 if driven & 0b0100 else 0,
        "sclk_driven": 1 if driven & 0b0010 else 0,
        "mosi_driven": 1 if driven & 0b0001 else 0,
        "miso_driven": 1 if driven & 0b1000 else 0,
    }


class SpiPeripheral:
    """External SPI peripheral for Modes 0-3."""

    def __init__(self, dut, mode: int = 0, delay_ns: float = 0.0) -> None:
        if mode not in MODE_TIMING:
            raise ValueError(f"unsupported SPI mode {mode}")
        self.dut = dut
        self.mode = mode
        self.timing = MODE_TIMING[mode]
        self.delay_ns = float(delay_ns)
        self.logical_rx = 0xFF
        self.bits = msb_first_bits(self.logical_rx)
        self.response_queue: list[int] = []
        self.index = 0
        self.active = False
        self.mosi_bits: list[int] = []
        self.completed: list[int] = []
        self.prev_cs = 1
        self.prev_sclk = self.timing["cpol"]
        self.pending_bit: int | None = None
        self.pending_at_ns: float | None = None
        self.stopped = False
        self._task = None

    def set_response(self, logical_rx: int) -> None:
        self.logical_rx = logical_rx & 0xFF
        self.bits = msb_first_bits(self.logical_rx)

    def queue_response(self, logical_rx: int) -> None:
        self.response_queue.append(logical_rx & 0xFF)

    def start(self):
        import cocotb

        self.stopped = False
        set_miso_level(self.dut, 0)
        self._task = cocotb.start_soon(self.run())
        return self._task

    def stop(self) -> None:
        self.stopped = True
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def _schedule(self, bit: int) -> None:
        now = float(get_sim_time(unit="ns"))
        if self.delay_ns <= 0.0:
            set_miso_level(self.dut, bit)
            self.pending_bit = None
            self.pending_at_ns = None
        else:
            self.pending_bit = bit
            self.pending_at_ns = now + self.delay_ns

    def _apply_pending(self) -> None:
        if self.pending_at_ns is None or self.pending_bit is None:
            return
        if float(get_sim_time(unit="ns")) + 1e-9 >= self.pending_at_ns:
            set_miso_level(self.dut, self.pending_bit)
            self.pending_bit = None
            self.pending_at_ns = None

    def _leading(self, prev_sclk: int, sclk: int) -> bool:
        return prev_sclk == self.timing["cpol"] and sclk != self.timing["cpol"]

    def _trailing(self, prev_sclk: int, sclk: int) -> bool:
        return prev_sclk != self.timing["cpol"] and sclk == self.timing["cpol"]

    async def run(self) -> None:
        while not self.stopped:
            await FallingEdge(self.dut.clk)
            if int(self.dut.rst_n.value) == 0:
                self.active = False
                self.pending_bit = None
                self.pending_at_ns = None
                set_miso_level(self.dut, 0)
                self.prev_cs = 1
                self.prev_sclk = self.timing["cpol"]
                continue
            self._apply_pending()
            snap = protocol_snapshot(self.dut)
            if snap["miso_driven"]:
                raise SpiPeripheralError("ASIC drove MISO")
            cs = snap["cs"] if snap["cs_driven"] else 1
            sclk = snap["sclk"] if snap["sclk_driven"] else self.timing["cpol"]
            if snap["cs_driven"] and self.prev_cs == 1 and cs == 0:
                if self.response_queue:
                    self.set_response(self.response_queue.pop(0))
                self.active = True
                self.index = 0
                self.mosi_bits = []
                if self.timing["cpha"] == 0:
                    self._schedule(self.bits[0])
            elif self.active and cs == 0:
                if self.timing["cpha"] == 0:
                    if self._leading(self.prev_sclk, sclk):
                        self.mosi_bits.append(snap["mosi"] if snap["mosi_driven"] else 0)
                    if self._trailing(self.prev_sclk, sclk):
                        self.index += 1
                        if self.index < 8:
                            self._schedule(self.bits[self.index])
                else:
                    if self._leading(self.prev_sclk, sclk) and self.index < 8:
                        self._schedule(self.bits[self.index])
                    if self._trailing(self.prev_sclk, sclk):
                        self.mosi_bits.append(snap["mosi"] if snap["mosi_driven"] else 0)
                        self.index += 1
            if self.active and self.prev_cs == 0 and cs == 1:
                if len(self.mosi_bits) == 8:
                    self.completed.append(assemble_msb_first(self.mosi_bits))
                self.active = False
                self.pending_bit = None
                self.pending_at_ns = None
            if not snap["cs_driven"]:
                self.active = False
                self.pending_bit = None
                self.pending_at_ns = None
            self.prev_cs = cs
            self.prev_sclk = sclk
