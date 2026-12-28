"""I2C write-controller checks against the tick model and assembler.

Expected wire bytes are reconstructed from the resolved open-drain bus,
not from engine PC or the host reverse helper. Machine.tick() is unchanged.
The harness models the shell pad resolve and two-flop synchronizer, and it
advances one system clock at a time.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys
import unittest

from i2c import (
    DELAY_SITES,
    SUPPORTED_SCL,
    canonical_program,
    decode_status,
    encode_write,
    is_reserved_address,
    load_image,
    program_for,
    reverse8,
    timing_for_scl,
    validate_address,
    validate_payload,
)
from pio_model import Machine, assemble, load_stream

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASM_PATH = ROOT / "sw" / "i2c_write.asm"
SYS_CLK_HZ = 50_000_000
CLK_NS = 20.0
DIRECTED = (
    (0x50, 0x96),
    (0x08, 0x00),
    (0x77, 0xFF),
    (0x2A, 0x55),
    (0x55, 0xAA),
    (0x13, 0x01),
    (0x6C, 0x80),
)


def source_instruction_count(text: str) -> int:
    count = 0
    for raw in text.splitlines():
        line = raw.split(";", 1)[0].strip()
        if line and not line.endswith(":"):
            count += 1
    return count


def independent_reverse8(value: int) -> int:
    return int(f"{value:08b}"[::-1], 2)


def msb_first_bits(value: int) -> list[int]:
    return [(value >> index) & 1 for index in range(7, -1, -1)]


def assemble_msb_first(bits: list[int]) -> int:
    value = 0
    for bit in bits:
        value = ((value << 1) | (bit & 1)) & 0xFF
    return value


class PinSync:
    """Two-flop protocol-pin synchronizer matching the shell."""

    def __init__(self) -> None:
        self.meta = 0
        self.sync = 0

    def sample(self) -> int:
        return self.sync

    def clock(self, pad: int) -> None:
        self.sync = self.meta
        self.meta = pad & 0xF


class RiseDelay:
    """Digital delayed-release model. Drive-low is immediate."""

    def __init__(self, clocks: int = 0) -> None:
        self.clocks = clocks
        self.level = 1
        self.release_at: int | None = None

    def resolve(self, driven_low: bool, clock: int) -> int:
        if driven_low:
            self.level = 0
            self.release_at = None
            return 0
        if self.level == 0:
            if self.release_at is None:
                self.release_at = clock + self.clocks
            if clock < self.release_at:
                return 0
        self.level = 1
        self.release_at = None
        return 1


class I2cTarget:
    """Independent write target. Samples on SCL rise and ACKs after the eighth fall."""

    def __init__(
        self,
        address: int,
        ack_address: bool = True,
        ack_data: bool = True,
        ack_delay: int = 0,
    ) -> None:
        self.address = address
        self.ack_address = ack_address
        self.ack_data = ack_data
        self.ack_delay = ack_delay
        self.sda_drive = False
        self.active = False
        self.phase = "idle"
        self.bits: list[int] = []
        self.clocks = 0
        self.got_address: int | None = None
        self.got_data: int | None = None
        self.pending: tuple[int, bool] | None = None
        self.starts = 0
        self.stops = 0
        self.sampled: list[tuple[str, int, int]] = []

    def observe(self, sda: int, scl: int, prev_sda: int, prev_scl: int, clock: int) -> None:
        if self.pending is not None and clock >= self.pending[0]:
            self.sda_drive = self.pending[1]
            self.pending = None
        if prev_scl == 1 and scl == 1 and prev_sda == 1 and sda == 0:
            self.active = True
            self.phase = "address"
            self.bits = []
            self.clocks = 0
            self.sda_drive = False
            self.pending = None
            self.starts += 1
            return
        if prev_scl == 1 and scl == 1 and prev_sda == 0 and sda == 1:
            self.active = False
            self.phase = "idle"
            self.sda_drive = False
            self.pending = None
            self.stops += 1
            return
        if not self.active:
            return
        if prev_scl == 0 and scl == 1:
            self.clocks += 1
            if self.clocks <= 8:
                self.bits.append(sda)
                self.sampled.append((self.phase, self.clocks, sda))
        if prev_scl == 1 and scl == 0:
            if self.clocks == 8:
                byte = assemble_msb_first(self.bits)
                if self.phase == "address":
                    self.got_address = byte
                    match = ((byte >> 1) == self.address) and ((byte & 1) == 0)
                    self.pending = (clock + self.ack_delay, match and self.ack_address)
                    self.phase = "ack_address"
                elif self.phase == "data":
                    self.got_data = byte
                    self.pending = (clock + self.ack_delay, self.ack_data)
                    self.phase = "ack_data"
            elif self.clocks == 9:
                self.sda_drive = False
                self.pending = None
                if self.phase == "ack_address":
                    self.phase = "data"
                    self.bits = []
                    self.clocks = 0
                elif self.phase == "ack_data":
                    self.phase = "done"
                    self.bits = []
                    self.clocks = 0


def resolve_pad(pins: int, pindirs: int, sda: int, scl: int) -> int:
    pad = 0
    for index in range(4):
        if pindirs & (1 << index):
            bit = (pins >> index) & 1
        elif index == 1:
            bit = sda
        elif index == 2:
            bit = scl
        else:
            bit = 1
        pad |= bit << index
    return pad


class HostPort:
    """One-byte TX occupancy and optional RX retirement delay."""

    def __init__(self) -> None:
        self.queue: list[tuple[int, int]] = []
        self.waiting: int | None = None
        self.consumed: list[int] = []
        self.retire = True
        self.retire_delay = 0
        self.hold = 0
        self.published: list[int] = []
        self.seen_status: int | None = None

    def offer(self, byte: int, ready_at: int) -> None:
        self.queue.append((byte, ready_at))

    def present(self, clock: int) -> int | None:
        if self.waiting is None and self.queue and clock >= self.queue[0][1]:
            self.waiting = self.queue.pop(0)[0]
        return self.waiting

    def take(self) -> None:
        if self.waiting is None:
            raise AssertionError("pull consumed a byte that was not presented")
        self.consumed.append(self.waiting)
        self.waiting = None


class I2cMachine:
    def __init__(
        self,
        scl_hz: int = 100_000,
        address: int = 0x50,
        ack_address: bool = True,
        ack_data: bool = True,
        ack_delay: int = 0,
        rise_clocks: int = 0,
        sda_rise_clocks: int | None = None,
        scl_rise_clocks: int | None = None,
        program: list[int] | None = None,
    ) -> None:
        self.scl_hz = scl_hz
        self.timing = timing_for_scl(scl_hz)
        self.divider = int(self.timing["divider"])
        self.program = list(program) if program is not None else program_for(scl_hz)
        self.machine = Machine(self.program, divider=self.divider)
        self.sync = PinSync()
        self.target = I2cTarget(address, ack_address, ack_data, ack_delay)
        self.host = HostPort()
        self.sda_line = RiseDelay(rise_clocks if sda_rise_clocks is None else sda_rise_clocks)
        self.scl_line = RiseDelay(rise_clocks if scl_rise_clocks is None else scl_rise_clocks)
        self.clock = 0
        self.tick_div = 0
        self.sda = 1
        self.scl = 1
        self.history_sda: list[int] = []
        self.history_scl: list[int] = []
        self.history_pins: list[int] = []
        self.history_dirs: list[int] = []
        self.in_samples: list[dict[str, int]] = []
        self.jmp_samples: list[dict[str, int]] = []
        self.open_drain_ok = True
        self.aux_driven_ok = True
        self.saw_start_before_address = False
        self.address_available = False

    def queue_write(
        self,
        address: int,
        payload: int,
        address_ready: int | None = None,
        payload_ready: int | None = None,
    ) -> None:
        raw_addr = independent_reverse8((address << 1) | 0)
        raw_payload = independent_reverse8(payload)
        now = self.clock
        self.host.offer(raw_addr, now if address_ready is None else address_ready)
        self.host.offer(raw_payload, now if payload_ready is None else payload_ready)

    def _controller_drive_low(self, pin: int) -> bool:
        return bool(self.machine.pindirs & (1 << pin)) and ((self.machine.pins >> pin) & 1) == 0

    def step_clock(self) -> None:
        tick = self.tick_div == 0
        if tick:
            data = self.host.present(self.clock)
            pc_before = self.machine.pc
            hold_before = self.machine.hold
            word = self.machine.mem[self.machine.pc]
            sampled = self.sync.sample()
            pending_status = self.machine.rx_data if self.machine.rx_valid else None
            rx_read = False
            if self.machine.rx_valid:
                if self.host.seen_status is None:
                    self.host.seen_status = self.machine.rx_data
                    self.host.hold = self.host.retire_delay
                if self.host.retire and self.host.hold == 0:
                    rx_read = True
                elif self.host.hold > 0:
                    self.host.hold -= 1
            took = self.machine.tick(data, pin_in=sampled, rx_read=rx_read)
            if took:
                self.host.take()
                if len(self.host.consumed) == 1:
                    self.address_available = True
            if rx_read and pending_status is not None:
                self.host.published.append(pending_status)
                self.host.seen_status = None
            if hold_before == 0 and ((word >> 13) & 7) == 0b100:
                self.in_samples.append(
                    {
                        "clock": self.clock,
                        "pc": pc_before,
                        "pin": word & 0x1F,
                        "sda": (sampled >> 1) & 1,
                        "isr": self.machine.isr,
                    }
                )
            if hold_before == 0 and ((word >> 13) & 7) == 0 and ((word >> 5) & 7) == 0b011:
                self.jmp_samples.append(
                    {
                        "clock": self.clock,
                        "pc": pc_before,
                        "pin": (word >> 8) & 0x1F,
                        "sync": sampled,
                    }
                )
        driven_sda = self._controller_drive_low(1) or self.target.sda_drive
        driven_scl = self._controller_drive_low(2)
        prev_sda, prev_scl = self.sda, self.scl
        self.sda = self.sda_line.resolve(driven_sda, self.clock)
        self.scl = self.scl_line.resolve(driven_scl, self.clock)
        self.target.observe(self.sda, self.scl, prev_sda, prev_scl, self.clock)
        driven_sda = self._controller_drive_low(1) or self.target.sda_drive
        self.sda = self.sda_line.resolve(driven_sda, self.clock)
        pad = resolve_pad(self.machine.pins, self.machine.pindirs, self.sda, self.scl)
        self.sync.clock(pad)
        if (self.machine.pins & 0b0110) != 0:
            self.open_drain_ok = False
        if self._controller_drive_low(1) is False and (self.machine.pindirs & 0b0010) and ((self.machine.pins >> 1) & 1):
            self.open_drain_ok = False
        if self._controller_drive_low(2) is False and (self.machine.pindirs & 0b0100) and ((self.machine.pins >> 2) & 1):
            self.open_drain_ok = False
        if self.machine.pindirs & 0b1001 != 0b1001 and self.clock > 20:
            # After init, pins 0 and 3 remain driven. During the first ticks pindirs may still be 0.
            if self.machine.pc != 0:
                self.aux_driven_ok = self.aux_driven_ok and ((self.machine.pindirs & 0b1001) == 0b1001)
        if not self.address_available and prev_sda == 1 and self.sda == 0 and self.scl == 1:
            self.saw_start_before_address = True
        self.history_sda.append(self.sda)
        self.history_scl.append(self.scl)
        self.history_pins.append(self.machine.pins)
        self.history_dirs.append(self.machine.pindirs)
        self.clock += 1
        self.tick_div = (self.tick_div + 1) % self.divider

    def run_clocks(self, count: int) -> None:
        for _ in range(count):
            self.step_clock()

    def run_until_status(self, limit: int = 200_000) -> int:
        start = len(self.host.published)
        for _ in range(limit):
            self.step_clock()
            if self.host.retire and len(self.host.published) > start:
                return self.host.published[-1]
            if not self.host.retire and self.machine.rx_valid and self.target.stops:
                return self.machine.rx_data
        raise AssertionError("transaction did not publish status")

    def initialize(self, idle_clocks: int = 80) -> None:
        self.run_clocks(idle_clocks)
        if self.sda != 1 or self.scl != 1:
            raise AssertionError(f"bus not idle after init sda={self.sda} scl={self.scl}")
        if (self.machine.pindirs & 0b0110) != 0:
            raise AssertionError("SDA/SCL still driven after idle init")


def reconstruct_transactions(sda: list[int], scl: list[int]) -> list[dict[str, object]]:
    """Rebuild START/bits/ACK/STOP from resolved bus edges only."""
    transactions: list[dict[str, object]] = []
    current: dict[str, object] | None = None
    clocks = 0
    bits: list[int] = []
    bytes_out: list[int] = []
    acks: list[int] = []
    start_clock = None
    scl_rises: list[int] = []
    scl_falls: list[int] = []
    for clock in range(1, len(sda)):
        prev_sda, prev_scl = sda[clock - 1], scl[clock - 1]
        now_sda, now_scl = sda[clock], scl[clock]
        if prev_scl == 1 and now_scl == 1 and prev_sda == 1 and now_sda == 0:
            current = {
                "start": clock,
                "bytes": [],
                "acks": [],
                "rises": [],
                "falls": [],
            }
            clocks = 0
            bits = []
            bytes_out = []
            acks = []
            start_clock = clock
            scl_rises = []
            scl_falls = []
            continue
        if current is None:
            continue
        if prev_scl == 0 and now_scl == 1:
            clocks += 1
            scl_rises.append(clock)
            if clocks <= 8:
                bits.append(now_sda)
            elif clocks == 9:
                bytes_out.append(assemble_msb_first(bits))
                acks.append(now_sda)
                bits = []
                clocks = 0
        if prev_scl == 1 and now_scl == 0:
            scl_falls.append(clock)
        if prev_scl == 1 and now_scl == 1 and prev_sda == 0 and now_sda == 1:
            current["stop"] = clock
            current["bytes"] = list(bytes_out)
            current["acks"] = list(acks)
            current["rises"] = list(scl_rises)
            current["falls"] = list(scl_falls)
            current["start"] = start_clock
            current["stop_rise"] = scl_rises[-1] if scl_rises else None
            current["transfer_rises"] = list(scl_rises[:-1]) if scl_rises else []
            transactions.append(current)
            current = None
    return transactions


SPEC_NS = {
    100_000: {
        "low": 4700.0,
        "high": 4000.0,
        "period": 10000.0,
        "hd_sta": 4000.0,
        "su_sto": 4000.0,
        "buf": 4700.0,
        "su_dat": 250.0,
        "vd_dat": 3450.0,
        "max_rise_clocks": 50,
    },
    400_000: {
        "low": 1300.0,
        "high": 600.0,
        "period": 2500.0,
        "hd_sta": 600.0,
        "su_sto": 600.0,
        "buf": 1300.0,
        "su_dat": 100.0,
        "vd_dat": 900.0,
        "max_rise_clocks": 15,
    },
}

NOMINAL_TICKS = {
    100_000: {"low": 25, "high": 25, "period": 50, "addr_ack_high": (25, 26), "data_ack_high": 25},
    400_000: {"low": 15, "high": 10, "period": 25, "addr_ack_high": (10, 11), "data_ack_high": 10},
}


def _edges(signal: list[int]) -> tuple[list[int], list[int]]:
    rises: list[int] = []
    falls: list[int] = []
    for clock in range(1, len(signal)):
        if signal[clock - 1] == 0 and signal[clock] == 1:
            rises.append(clock)
        elif signal[clock - 1] == 1 and signal[clock] == 0:
            falls.append(clock)
    return rises, falls


def measure_frame_timing(
    frame: dict[str, object],
    sda: list[int],
    scl: list[int],
    dirs: list[int] | None = None,
) -> dict[str, object]:
    """Measure one reconstructed frame from resolved bus edges only."""
    start = int(frame["start"])
    stop = int(frame["stop"])
    rises = [int(value) for value in frame["rises"]]
    falls = [int(value) for value in frame["falls"]]
    if not rises:
        raise AssertionError("frame has no SCL rise")
    stop_rise = rises[-1]
    transfer_rises = rises[:-1]
    clocks: list[dict[str, float | int | str]] = []
    scl_rises_all, scl_falls_all = _edges(scl)
    for index, rise in enumerate(transfer_rises):
        fall_before = max(edge for edge in scl_falls_all if edge < rise)
        fall_after = min(edge for edge in scl_falls_all if edge > rise)
        next_rise = min(edge for edge in scl_rises_all if edge > rise)
        role = "address" if index < 8 else "address_ack" if index == 8 else "data" if index < 17 else "data_ack"
        last_sda_change = None
        # Include a transition coincident with the SCL rising edge. That is
        # zero setup and must not be treated as "no change".
        for clock in range(fall_before + 1, rise + 1):
            if sda[clock] != sda[clock - 1]:
                last_sda_change = clock
        clocks.append(
            {
                "index": index + 1,
                "role": role,
                "fall": fall_before,
                "rise": rise,
                "high_clocks": fall_after - rise,
                "low_clocks": rise - fall_before,
                "period_clocks": next_rise - rise,
                "setup_clocks": None if last_sda_change is None else rise - last_sda_change,
                "sda_at_rise": sda[rise],
                "sda_oe_at_rise": None if dirs is None else (dirs[rise] >> 1) & 1,
            }
        )
    first_fall = min(edge for edge in scl_falls_all if edge > start)
    pre_stop_low = stop_rise - max(edge for edge in scl_falls_all if edge < stop_rise)
    sda_high_changes = [
        clock
        for clock in range(start + 1, stop)
        if sda[clock] != sda[clock - 1] and scl[clock] == 1 and scl[clock - 1] == 1
    ]
    return {
        "start": start,
        "stop": stop,
        "stop_rise": stop_rise,
        "transfer_count": len(transfer_rises),
        "clocks": clocks,
        "hd_sta_clocks": first_fall - start,
        "su_sto_clocks": stop - stop_rise,
        "pre_stop_low_clocks": pre_stop_low,
        "sda_high_changes": sda_high_changes,
        "rises": rises,
        "falls": falls,
    }


def check_data_setup(clock: dict[str, float | int | str], su_dat_ns: float) -> None:
    if clock["setup_clocks"] is None:
        setup_ns = int(clock["low_clocks"]) * CLK_NS
    else:
        setup_ns = int(clock["setup_clocks"]) * CLK_NS
    if clock["setup_clocks"] == 0 or setup_ns < su_dat_ns:
        raise AssertionError(f"clock {clock['index']} data setup {setup_ns} ns")


def check_resolved_timing(
    bus: I2cMachine,
    *,
    expect_clocks: int,
    require_nominal: bool,
    next_start: int | None = None,
) -> dict[str, object]:
    frames = reconstruct_transactions(bus.history_sda, bus.history_scl)
    if not frames:
        raise AssertionError("no reconstructed transaction")
    measured = measure_frame_timing(frames[0], bus.history_sda, bus.history_scl, bus.history_dirs)
    spec = SPEC_NS[bus.scl_hz]
    nominal = NOMINAL_TICKS[bus.scl_hz]
    divider = bus.divider
    if measured["transfer_count"] != expect_clocks:
        raise AssertionError(
            f"expected {expect_clocks} transfer clocks, observed {measured['transfer_count']}"
        )
    if int(measured["stop_rise"]) >= int(measured["stop"]):
        raise AssertionError("STOP SCL release was not distinguished from STOP")
    for clock in measured["clocks"]:
        low_ns = int(clock["low_clocks"]) * CLK_NS
        high_ns = int(clock["high_clocks"]) * CLK_NS
        period_ns = int(clock["period_clocks"]) * CLK_NS
        if low_ns < spec["low"] or high_ns < spec["high"] or period_ns < spec["period"]:
            raise AssertionError(
                f"clock {clock['index']} {clock['role']} "
                f"LOW {low_ns} HIGH {high_ns} PER {period_ns} below specification"
            )
        if require_nominal:
            if int(clock["low_clocks"]) != nominal["low"] * divider:
                raise AssertionError(f"clock {clock['index']} LOW {clock['low_clocks']} clocks")
            if clock["role"] == "address_ack":
                allowed = {ticks * divider for ticks in nominal["addr_ack_high"]}
                if int(clock["high_clocks"]) not in allowed:
                    raise AssertionError(
                        f"address ACK HIGH {clock['high_clocks']} clocks, allowed {sorted(allowed)}"
                    )
            elif clock["role"] == "data_ack":
                if int(clock["high_clocks"]) < nominal["data_ack_high"] * divider:
                    raise AssertionError(f"data ACK HIGH {clock['high_clocks']} clocks")
            elif int(clock["high_clocks"]) != nominal["high"] * divider:
                raise AssertionError(f"clock {clock['index']} HIGH {clock['high_clocks']} clocks")
            if clock["role"] != "address_ack" and int(clock["period_clocks"]) < nominal["period"] * divider:
                raise AssertionError(f"clock {clock['index']} period {clock['period_clocks']} clocks")
        if clock["role"] in ("address", "data"):
            check_data_setup(clock, spec["su_dat"])
        if clock["role"] in ("address_ack", "data_ack") and clock["sda_oe_at_rise"] not in (None, 0):
            raise AssertionError(f"SDA still driven at ACK rise of clock {clock['index']}")
    if int(measured["pre_stop_low_clocks"]) * CLK_NS < spec["low"]:
        raise AssertionError("pre-STOP LOW below specification")
    if int(measured["hd_sta_clocks"]) * CLK_NS < spec["hd_sta"]:
        raise AssertionError("START hold below specification")
    if int(measured["su_sto_clocks"]) * CLK_NS < spec["su_sto"]:
        raise AssertionError(
            f"STOP setup {int(measured['su_sto_clocks']) * CLK_NS} ns below specification"
        )
    if measured["sda_high_changes"]:
        raise AssertionError(f"SDA changed while SCL HIGH at {measured['sda_high_changes']}")
    if next_start is not None:
        buf_ns = (next_start - int(measured["stop"])) * CLK_NS
        if buf_ns < spec["buf"]:
            raise AssertionError(f"bus-free {buf_ns} ns below specification")
        measured["buf_clocks"] = next_start - int(measured["stop"])
    return measured


def scl_intervals(scl: list[int]) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    lows: list[tuple[int, int]] = []
    highs: list[tuple[int, int]] = []
    fall = None
    rise = None
    for clock in range(1, len(scl)):
        if scl[clock - 1] == 1 and scl[clock] == 0:
            if rise is not None:
                highs.append((rise, clock - rise))
            fall = clock
        elif scl[clock - 1] == 0 and scl[clock] == 1:
            if fall is not None:
                lows.append((fall, clock - fall))
            rise = clock
    return lows, highs


def find_start_stop(sda: list[int], scl: list[int]) -> tuple[int | None, int | None]:
    start = stop = None
    for clock in range(1, len(sda)):
        if scl[clock] == 1 and scl[clock - 1] == 1 and sda[clock - 1] == 1 and sda[clock] == 0:
            if start is None:
                start = clock
        if scl[clock] == 1 and scl[clock - 1] == 1 and sda[clock - 1] == 0 and sda[clock] == 1:
            stop = clock
    return start, stop


def run_write(
    address: int = 0x50,
    payload: int = 0x96,
    scl_hz: int = 100_000,
    ack_address: bool = True,
    ack_data: bool = True,
    ack_delay: int = 0,
    rise_clocks: int = 0,
    sda_rise_clocks: int | None = None,
    scl_rise_clocks: int | None = None,
    address_delay: int = 0,
    payload_delay: int = 0,
    retire: bool = True,
    retire_delay: int = 0,
    program: list[int] | None = None,
) -> I2cMachine:
    bus = I2cMachine(
        scl_hz=scl_hz,
        address=address,
        ack_address=ack_address,
        ack_data=ack_data,
        ack_delay=ack_delay,
        rise_clocks=rise_clocks,
        sda_rise_clocks=sda_rise_clocks,
        scl_rise_clocks=scl_rise_clocks,
        program=program,
    )
    bus.host.retire = retire
    bus.host.retire_delay = retire_delay
    bus.initialize()
    bus.queue_write(
        address,
        payload,
        address_ready=bus.clock + address_delay,
        payload_ready=bus.clock + payload_delay,
    )
    bus.run_until_status()
    bus.run_clocks(40)
    return bus


class I2cAssemblyTests(unittest.TestCase):
    def test_canonical_source_and_images(self):
        text = ASM_PATH.read_text()
        assembled = assemble(text)
        self.assertEqual(source_instruction_count(text), 32)
        self.assertEqual(len(assembled), 32)
        self.assertEqual(canonical_program(), assembled)
        labels_ok = assembled[7] & 0x1F == 10
        self.assertTrue(labels_ok)
        self.assertEqual(assembled[9] & 0x1F, 11)
        self.assertEqual(assembled[13] & 0x1F, 6)
        self.assertEqual(assembled[17] & 0x1F, 24)
        self.assertEqual(assembled[18] & 0x1F, 24)
        self.assertEqual(assembled[23] & 0x1F, 6)
        self.assertEqual(assembled[28] & 0x1F, 31)
        for scl_hz in SUPPORTED_SCL:
            program = program_for(scl_hz)
            image = load_image(scl_hz)
            timing = timing_for_scl(scl_hz)
            self.assertEqual(len(program), 32)
            self.assertEqual(len(image), 66)
            self.assertEqual(image, load_stream(program, int(timing["divider"])))
            self.assertEqual(image[:2], int(timing["divider"]).to_bytes(2, "little"))
            for address, before, after in zip(range(32), assembled, program):
                if address in DELAY_SITES:
                    self.assertEqual(before & ~0x1F00, after & ~0x1F00)
                    self.assertEqual((after >> 8) & 31, timing["delays"][address])
                else:
                    self.assertEqual(before, after)
        self.assertEqual(program_for(100_000), assembled)

    def test_unsupported_arguments_are_rejected(self):
        with self.assertRaises(Exception):
            program_for(200_000)
        with self.assertRaises(Exception):
            load_image(1)
        with self.assertRaises(Exception):
            encode_write(0x80, 0x00)
        with self.assertRaises(Exception):
            encode_write(-1, 0x00)
        with self.assertRaises(Exception):
            encode_write(0x50, 0x100)
        with self.assertRaises(Exception):
            validate_address(128)
        with self.assertRaises(Exception):
            validate_payload(-1)
        with self.assertRaises(Exception):
            reverse8(256)
        cli = subprocess.run(
            [sys.executable, str(ROOT / "sw" / "i2c.py"), "--scl", "123"],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(cli.returncode, 0)

    def test_host_encoding_and_status_helpers(self):
        self.assertEqual(reverse8(0xA0), 0x05)
        self.assertEqual(reverse8(0x96), 0x69)
        self.assertEqual(encode_write(0x50, 0x96), (0x05, 0x69))
        self.assertEqual(decode_status(0b00000000)["name"], "address ACK, data ACK")
        self.assertEqual(decode_status(0b10111111)["name"], "address ACK, data NACK")
        self.assertEqual(decode_status(0b11000000)["name"], "address NACK")
        self.assertEqual(decode_status(0b01010101)["name"], "reserved/unexpected")
        self.assertTrue(is_reserved_address(0x00))
        self.assertTrue(is_reserved_address(0x7F))
        self.assertFalse(is_reserved_address(0x50))
        self.assertEqual(validate_address(0x00), 0x00)
        image_100 = load_image(100_000)
        image_400 = load_image(400_000)
        self.assertEqual(image_100[:2], bytes.fromhex("0a 00"))
        self.assertEqual(image_400[:2], bytes.fromhex("05 00"))
        cli = subprocess.run(
            [sys.executable, str(ROOT / "sw" / "i2c.py"), "--scl", "100000"],
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertEqual(cli.stdout.strip(), image_100.hex(" "))


class I2cProtocolTests(unittest.TestCase):
    def test_idle_open_drain_and_no_start_before_address(self):
        bus = I2cMachine()
        bus.initialize(120)
        self.assertEqual(bus.sda, 1)
        self.assertEqual(bus.scl, 1)
        self.assertTrue(bus.open_drain_ok)
        self.assertEqual(set((pin >> 1) & 1 for pin in bus.history_pins), {0})
        self.assertEqual(set((pin >> 2) & 1 for pin in bus.history_pins), {0})
        self.assertFalse(bus.saw_start_before_address)
        self.assertEqual(bus.machine.pc, 2)
        self.assertTrue(all(dirs & 0b0110 == 0 for dirs in bus.history_dirs[20:]))
        self.assertTrue(all(dirs & 0b1001 == 0b1001 for dirs in bus.history_dirs[20:]))
        start, _ = find_start_stop(bus.history_sda, bus.history_scl)
        self.assertIsNone(start)

    def test_successful_write_reconstructs_from_bus(self):
        for scl_hz in SUPPORTED_SCL:
            for address, payload in DIRECTED:
                bus = run_write(address, payload, scl_hz=scl_hz)
                frames = reconstruct_transactions(bus.history_sda, bus.history_scl)
                self.assertEqual(len(frames), 1, (scl_hz, address, payload, frames))
                frame = frames[0]
                self.assertEqual(frame["bytes"], [(address << 1) | 0, payload])
                self.assertEqual(frame["acks"], [0, 0])
                self.assertEqual(len(frame["rises"]) - 1, 18)
                self.assertEqual(decode_status(bus.host.published[-1])["code"], 0b00)
                self.assertEqual(bus.host.consumed, list(encode_write(address, payload)))
                self.assertEqual(bus.target.got_address, (address << 1) | 0)
                self.assertEqual(bus.target.got_data, payload)
                self.assertTrue(bus.open_drain_ok)
                self.assertEqual(set((pin >> 1) & 1 for pin in bus.history_pins), {0})
                self.assertEqual(set((pin >> 2) & 1 for pin in bus.history_pins), {0})

    def test_nack_paths_and_following_success(self):
        for scl_hz in SUPPORTED_SCL:
            addr_nack = run_write(0x50, 0x96, scl_hz=scl_hz, ack_address=False)
            frames = reconstruct_transactions(addr_nack.history_sda, addr_nack.history_scl)
            self.assertEqual(len(frames), 1)
            self.assertEqual(frames[0]["bytes"], [0xA0])
            self.assertEqual(frames[0]["acks"], [1])
            self.assertEqual(len(frames[0]["rises"]) - 1, 9)
            self.assertEqual(decode_status(addr_nack.host.published[-1])["code"], 0b11)
            self.assertEqual(addr_nack.host.consumed, [0x05, 0x69])
            self.assertIsNone(addr_nack.target.got_data)

            data_nack = run_write(0x50, 0x96, scl_hz=scl_hz, ack_data=False)
            frames = reconstruct_transactions(data_nack.history_sda, data_nack.history_scl)
            self.assertEqual(frames[0]["bytes"], [0xA0, 0x96])
            self.assertEqual(frames[0]["acks"], [0, 1])
            self.assertEqual(decode_status(data_nack.host.published[-1])["code"], 0b10)

            bus = I2cMachine(scl_hz=scl_hz, address=0x50, ack_address=False)
            bus.initialize()
            bus.queue_write(0x50, 0x11)
            status1 = bus.run_until_status()
            bus.target.ack_address = True
            bus.target.ack_data = True
            bus.queue_write(0x50, 0x22)
            status2 = bus.run_until_status()
            bus.target.ack_data = False
            bus.queue_write(0x50, 0x33)
            status3 = bus.run_until_status()
            bus.target.ack_data = True
            bus.queue_write(0x50, 0x44)
            status4 = bus.run_until_status()
            self.assertEqual(
                [decode_status(value)["code"] for value in (status1, status2, status3, status4)],
                [0b11, 0b00, 0b10, 0b00],
            )
            self.assertEqual(
                bus.host.consumed,
                [
                    independent_reverse8(0xA0),
                    independent_reverse8(0x11),
                    independent_reverse8(0xA0),
                    independent_reverse8(0x22),
                    independent_reverse8(0xA0),
                    independent_reverse8(0x33),
                    independent_reverse8(0xA0),
                    independent_reverse8(0x44),
                ],
            )
            frames = reconstruct_transactions(bus.history_sda, bus.history_scl)
            self.assertEqual([frame["bytes"] for frame in frames], [[0xA0], [0xA0, 0x22], [0xA0, 0x33], [0xA0, 0x44]])

    def test_timing_nominal_and_equal_bit_paths(self):
        for scl_hz, payload in (
            (100_000, 0x96),
            (100_000, 0x00),
            (100_000, 0xFF),
            (400_000, 0x96),
            (400_000, 0x00),
            (400_000, 0xFF),
        ):
            success = run_write(0x50, payload, scl_hz=scl_hz)
            measured = check_resolved_timing(success, expect_clocks=18, require_nominal=True)
            self.assertEqual(measured["clocks"][8]["role"], "address_ack")
            self.assertEqual(measured["clocks"][17]["role"], "data_ack")
            self.assertGreater(int(measured["stop_rise"]), int(measured["clocks"][17]["rise"]))
            data_nack = run_write(0x50, payload, scl_hz=scl_hz, ack_data=False)
            check_resolved_timing(data_nack, expect_clocks=18, require_nominal=True)
            addr_nack = run_write(0x50, payload, scl_hz=scl_hz, ack_address=False)
            nack_measured = check_resolved_timing(addr_nack, expect_clocks=9, require_nominal=True)
            self.assertEqual(nack_measured["clocks"][8]["role"], "address_ack")
            self.assertTrue(success.open_drain_ok)

        for scl_hz in SUPPORTED_SCL:
            bus = I2cMachine(scl_hz=scl_hz, address=0x50)
            bus.initialize()
            bus.queue_write(0x50, 0x96)
            bus.run_until_status()
            bus.queue_write(0x50, 0x3C)
            bus.run_until_status()
            frames = reconstruct_transactions(bus.history_sda, bus.history_scl)
            self.assertEqual(len(frames), 2)
            check_resolved_timing(
                bus,
                expect_clocks=18,
                require_nominal=True,
                next_start=int(frames[1]["start"]),
            )

    def test_payload_and_address_coverage(self):
        for scl_hz in SUPPORTED_SCL:
            for payload in range(256):
                bus = run_write(0x50, payload, scl_hz=scl_hz)
                frames = reconstruct_transactions(bus.history_sda, bus.history_scl)
                self.assertEqual(frames[0]["bytes"], [0xA0, payload], (scl_hz, payload))
                self.assertEqual(decode_status(bus.host.published[-1])["code"], 0b00)
            for address in range(128):
                payload = (address * 3) & 0xFF
                bus = run_write(address, payload, scl_hz=scl_hz)
                frames = reconstruct_transactions(bus.history_sda, bus.history_scl)
                self.assertEqual(frames[0]["bytes"][0], (address << 1) | 0)
                self.assertEqual(frames[0]["bytes"][1], payload)
            for address, payload, ack_address, ack_data, code in (
                (0x08, 0xA5, True, True, 0b00),
                (0x77, 0x5A, True, False, 0b10),
                (0x2A, 0xC3, False, True, 0b11),
                (0x00, 0x96, True, True, 0b00),
                (0x7F, 0x69, True, True, 0b00),
            ):
                bus = run_write(address, payload, scl_hz=scl_hz, ack_address=ack_address, ack_data=ack_data)
                self.assertEqual(decode_status(bus.host.published[-1])["code"], code)

    def test_host_starvation_backpressure_and_repeated_wrap(self):
        bus = I2cMachine(address=0x50)
        bus.initialize()
        idle_scl = list(bus.history_scl)
        bus.run_clocks(200)
        self.assertEqual(bus.history_scl[-200:], [1] * 200)
        self.assertEqual(bus.sda, 1)
        self.assertFalse(any(level == 0 for level in bus.history_scl[len(idle_scl) :]))

        bus.queue_write(0x50, 0x96, address_ready=bus.clock + 300, payload_ready=bus.clock + 300)
        # Address still delayed: no START yet.
        bus.run_clocks(200)
        start, _ = find_start_stop(bus.history_sda, bus.history_scl)
        self.assertIsNone(start)
        status = bus.run_until_status()
        self.assertEqual(decode_status(status)["code"], 0b00)

        delayed = I2cMachine(address=0x50)
        delayed.initialize()
        delayed.queue_write(0x50, 0x96, payload_ready=10**9)
        # Run through address ACK, then confirm SCL stays low while payload is absent.
        for _ in range(80_000):
            delayed.step_clock()
            if delayed.target.phase == "data" and delayed.scl == 0 and delayed.host.waiting is None and len(delayed.host.consumed) == 1:
                break
        else:
            self.fail("did not reach payload stall")
        stall_start = delayed.clock
        scl_during = []
        for _ in range(400):
            delayed.step_clock()
            scl_during.append(delayed.scl)
        self.assertTrue(all(level == 0 for level in scl_during))
        delayed.host.queue[0] = (delayed.host.queue[0][0], delayed.clock)
        delayed.run_until_status()
        frames = reconstruct_transactions(delayed.history_sda, delayed.history_scl)
        self.assertEqual(frames[0]["bytes"], [0xA0, 0x96])
        lows, _ = scl_intervals(delayed.history_scl)
        self.assertGreater(lows[9][1] * CLK_NS, 5000.0)

        nack_delay = I2cMachine(address=0x50, ack_address=False)
        nack_delay.initialize()
        nack_delay.queue_write(0x50, 0x96, payload_ready=10**9)
        for _ in range(80_000):
            nack_delay.step_clock()
            if nack_delay.target.stops and len(nack_delay.host.consumed) == 1:
                break
        else:
            self.fail("address NACK did not reach unused-payload stall")
        for _ in range(200):
            nack_delay.step_clock()
            self.assertEqual(nack_delay.sda, 1)
            self.assertEqual(nack_delay.scl, 1)
        nack_delay.host.queue[0] = (nack_delay.host.queue[0][0], nack_delay.clock)
        status = nack_delay.run_until_status()
        self.assertEqual(decode_status(status)["code"], 0b11)
        self.assertEqual(nack_delay.host.consumed, [0x05, 0x69])

        held = run_write(0x50, 0x96, retire=False)
        self.assertTrue(held.machine.rx_valid)
        first = held.machine.rx_data
        held.run_clocks(300)
        self.assertTrue(held.machine.rx_valid)
        self.assertEqual(held.machine.rx_data, first)
        self.assertEqual(held.sda, 1)
        self.assertEqual(held.scl, 1)
        held.host.retire = True
        held.host.hold = 0
        held.run_clocks(20)
        held.queue_write(0x50, 0x11)
        status = held.run_until_status()
        self.assertEqual(decode_status(status)["code"], 0b00)
        frames = reconstruct_transactions(held.history_sda, held.history_scl)
        self.assertEqual(len(frames), 2)

        wrap = I2cMachine(address=0x50)
        wrap.initialize()
        for payload in (0x01, 0x02, 0x03, 0x04):
            wrap.queue_write(0x50, payload)
            wrap.run_until_status()
        frames = reconstruct_transactions(wrap.history_sda, wrap.history_scl)
        self.assertEqual([frame["bytes"][1] for frame in frames], [0x01, 0x02, 0x03, 0x04])
        self.assertEqual(len(wrap.host.consumed), 8)
        self.assertEqual(wrap.target.starts, 4)
        wrap.run_clocks(40)
        self.assertEqual(wrap.machine.pc, 2)

    def test_nonideal_rise_and_ack_delay(self):
        rise_cases = {
            100_000: (
                (0, 0),
                (20, 20),
                (50, 50),
                (0, 50),
                (50, 0),
            ),
            400_000: (
                (0, 0),
                (8, 8),
                (15, 15),
                (0, 15),
                (15, 0),
            ),
        }
        for scl_hz, pairs in rise_cases.items():
            for sda_rise, scl_rise in pairs:
                for ack_address, ack_data, clocks, code in (
                    (True, True, 18, 0b00),
                    (False, True, 9, 0b11),
                    (True, False, 18, 0b10),
                ):
                    bus = run_write(
                        0x50,
                        0x96,
                        scl_hz=scl_hz,
                        ack_address=ack_address,
                        ack_data=ack_data,
                        sda_rise_clocks=sda_rise,
                        scl_rise_clocks=scl_rise,
                    )
                    frames = reconstruct_transactions(bus.history_sda, bus.history_scl)
                    self.assertEqual(len(frames), 1, (scl_hz, sda_rise, scl_rise, code, frames))
                    self.assertEqual(decode_status(bus.host.published[-1])["code"], code)
                    check_resolved_timing(
                        bus,
                        expect_clocks=clocks,
                        require_nominal=sda_rise == 0 and scl_rise == 0,
                    )
                if sda_rise or scl_rise:
                    bus = I2cMachine(
                        scl_hz=scl_hz,
                        address=0x50,
                        sda_rise_clocks=sda_rise,
                        scl_rise_clocks=scl_rise,
                    )
                    bus.initialize()
                    bus.queue_write(0x50, 0x96)
                    bus.run_until_status()
                    bus.queue_write(0x50, 0x3C)
                    bus.run_until_status()
                    frames = reconstruct_transactions(bus.history_sda, bus.history_scl)
                    self.assertEqual(len(frames), 2)
                    check_resolved_timing(
                        bus,
                        expect_clocks=18,
                        require_nominal=False,
                        next_start=int(frames[1]["start"]),
                    )
        for scl_hz, ack_delay in ((100_000, 40), (100_000, 80), (400_000, 10), (400_000, 20)):
            bus = run_write(0x50, 0x96, scl_hz=scl_hz, ack_delay=ack_delay)
            self.assertEqual(decode_status(bus.host.published[-1])["code"], 0b00)
            check_resolved_timing(bus, expect_clocks=18, require_nominal=True)
        late_100 = run_write(0x50, 0x96, scl_hz=100_000, ack_delay=520)
        late_400 = run_write(0x50, 0x96, scl_hz=400_000, ack_delay=140)
        self.assertEqual(decode_status(late_100.host.published[-1])["code"], 0b11)
        self.assertEqual(decode_status(late_400.host.published[-1])["code"], 0b11)

    def test_mutation_detects_short_ack_and_stop_setup(self):
        shortened = program_for(100_000)
        shortened[15] = (shortened[15] & ~0x1F00) | (22 << 8)
        bus = run_write(0x50, 0x96, scl_hz=100_000, program=shortened)
        with self.assertRaises(AssertionError):
            check_resolved_timing(bus, expect_clocks=18, require_nominal=True)

        weak_stop = program_for(100_000)
        weak_stop[26] = (weak_stop[26] & ~0x1F00) | (21 << 8)
        bus = run_write(
            0x50,
            0x96,
            scl_hz=100_000,
            program=weak_stop,
            sda_rise_clocks=0,
            scl_rise_clocks=50,
        )
        with self.assertRaises(AssertionError):
            check_resolved_timing(bus, expect_clocks=18, require_nominal=False)

        shortened_400 = program_for(400_000)
        shortened_400[15] = (shortened_400[15] & ~0x1F00) | (7 << 8)
        bus = run_write(0x50, 0x96, scl_hz=400_000, program=shortened_400)
        with self.assertRaises(AssertionError):
            check_resolved_timing(bus, expect_clocks=18, require_nominal=True)

    def test_mutation_detects_zero_data_setup(self):
        bus = run_write(0x50, 0x96, scl_hz=100_000)
        frames = reconstruct_transactions(bus.history_sda, bus.history_scl)
        measured = measure_frame_timing(frames[0], bus.history_sda, bus.history_scl, bus.history_dirs)
        rise = int(measured["clocks"][0]["rise"])
        bus.history_sda[rise] = 1 - bus.history_sda[rise - 1]
        mutated = measure_frame_timing(frames[0], bus.history_sda, bus.history_scl, bus.history_dirs)
        self.assertEqual(mutated["clocks"][0]["setup_clocks"], 0)
        with self.assertRaises(AssertionError) as caught:
            check_data_setup(mutated["clocks"][0], SPEC_NS[100_000]["su_dat"])
        self.assertIn("data setup 0", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
