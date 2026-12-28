"""SPI Modes 0-3 program checks against the tick model and assembler.

Expected wire bits are generated independently of the host-side reverse8()
helper. The tick model samples pin_in directly. This harness therefore
models the shell two-flop synchronizer and presents pin_sync to Machine.tick().
IN execution ticks are recorded from the pre-tick PC, opcode and hold state.
"""

from __future__ import annotations

import pathlib
import unittest

from pio_model import Machine, assemble, encode, load_stream
from spi_mode0 import (
    DIVIDER,
    TIMING,
    canonical_program,
    load_image,
    program_for_sclk,
    reverse8,
    timing_for_sclk,
)

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASM_PATH = ROOT / "sw" / "spi_mode0.asm"
SYS_CLK_HZ = 50_000_000
CLK_NS = 20.0
DIRECTED = (
    (0x00, 0xFF),
    (0xFF, 0x00),
    (0x55, 0xAA),
    (0x96, 0x37),
    (0x01, 0x80),
    (0x80, 0x01),
    (0xC3, 0x69),
)

EXPECTED_CANONICAL = [
    encode(0b001, 0, 0b000, 4),
    encode(0b001, 0, 0b001, 7),
    encode(0b011, 0, 0, 0),
    encode(0b001, 0, 0b010, 7),
    encode(0b001, 0, 0b011, (2 << 1) | 0),
    encode(0b010, 3, 0, 0),
    encode(0b001, 0, 0b011, (1 << 1) | 1),
    encode(0b100, 3, 0, 3),
    encode(0b001, 0, 0b011, (1 << 1) | 0),
    encode(0b000, 0, 0b010, 5),
    encode(0b001, 3, 0b011, (2 << 1) | 0),
    encode(0b001, 4, 0b011, (2 << 1) | 1),
    encode(0b101, 0, 0, 0),
    encode(0b000, 0, 0, 2),
]


def source_instruction_count(text: str) -> int:
    count = 0
    for raw in text.splitlines():
        line = raw.split(";", 1)[0].strip()
        if line and not line.endswith(":"):
            count += 1
    return count


def independent_reverse8(value: int) -> int:
    """Independent eight-bit reversal used only as a test oracle."""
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


class Mode0Peripheral:
    """Independent Mode 0 peripheral. Samples MOSI on rise, launches MISO after fall."""

    def __init__(self, logical_rx: int, delay_clocks: int = 0) -> None:
        self.bits = msb_first_bits(logical_rx)
        self.delay_clocks = delay_clocks
        self.miso = 0
        self.index = 0
        self.active = False
        self.prev_cs = 1
        self.prev_sclk = 0
        self.pending_bit: int | None = None
        self.pending_at: int | None = None
        self.mosi_bits: list[int] = []
        self.clock = 0

    def observe(self, pins: int, pindirs: int) -> None:
        driven = pindirs & 0b0111 == 0b0111
        cs = (pins >> 2) & 1 if driven else 1
        sclk = (pins >> 1) & 1 if driven else 0
        mosi = pins & 1
        if self.pending_at is not None and self.clock >= self.pending_at:
            self.miso = self.pending_bit if self.pending_bit is not None else 0
            self.pending_bit = None
            self.pending_at = None
        if driven and self.prev_cs == 1 and cs == 0:
            self.active = True
            self.index = 0
            self.mosi_bits = []
            self._schedule(self.bits[0])
        elif self.active and cs == 0 and self.prev_sclk == 0 and sclk == 1:
            self.mosi_bits.append(mosi)
        elif self.active and cs == 0 and self.prev_sclk == 1 and sclk == 0:
            self.index += 1
            if self.index < 8:
                self._schedule(self.bits[self.index])
        elif self.active and self.prev_cs == 0 and cs == 1:
            self.active = False
            self.pending_bit = None
            self.pending_at = None
        self.prev_cs = cs
        self.prev_sclk = sclk
        self.clock += 1

    def _schedule(self, bit: int) -> None:
        if self.delay_clocks <= 0:
            self.miso = bit
            self.pending_bit = None
            self.pending_at = None
        else:
            self.pending_bit = bit
            self.pending_at = self.clock + self.delay_clocks


def resolve_pad(pins: int, pindirs: int, miso: int) -> int:
    pad = 0
    for index in range(4):
        if pindirs & (1 << index):
            pad |= pins & (1 << index)
        elif index == 3:
            pad |= (miso & 1) << 3
    return pad


class TransactionTrace:
    def __init__(self) -> None:
        self.cs_assert: int | None = None
        self.cs_deassert: int | None = None
        self.rises: list[int] = []
        self.falls: list[int] = []
        self.mosi_changes: list[tuple[int, int]] = []
        self.in_ticks: list[int] = []
        self.push_tick: int | None = None
        self.raw_rx: int | None = None
        self.mosi_bits: list[int] = []
        self.miso_bits: list[int] = []
        self.sclk_high_outside = False
        self.miso_driven = False
        self.pindirs_after_init: int | None = None
        self.idle_pins: int | None = None


class SpiMachine:
    def __init__(self, sclk_hz: int = 2_500_000) -> None:
        self.sclk_hz = sclk_hz
        self.timing = timing_for_sclk(sclk_hz)
        self.program = program_for_sclk(sclk_hz)
        self.machine = Machine(self.program, divider=DIVIDER)
        self.sync = PinSync()
        self.clock = 0
        self.tick_index = 0
        self.tx_queue: list[int] = []
        self.retire = True
        self.published: list[int] = []
        self.peripheral = Mode0Peripheral(0xFF)
        self.prev_cs = 1
        self.prev_sclk = 0
        self.prev_mosi = 0
        self.cs_assert_tick: int | None = None
        self.trace = TransactionTrace()
        self.init_done = False

    def set_response(self, logical_rx: int, delay_clocks: int = 0) -> None:
        self.peripheral = Mode0Peripheral(logical_rx, delay_clocks=delay_clocks)
        self.peripheral.clock = self.clock
        self.peripheral.prev_cs = (self.machine.pins >> 2) & 1 if self.machine.pindirs else 1
        self.peripheral.prev_sclk = (self.machine.pins >> 1) & 1 if self.machine.pindirs else 0

    def queue_logical(self, logical_tx: int) -> None:
        self.tx_queue.append(independent_reverse8(logical_tx))

    def _observe_tick(self, pc_before: int, hold_before: int) -> None:
        pins = self.machine.pins
        oe = self.machine.pindirs
        cs = (pins >> 2) & 1
        sclk = (pins >> 1) & 1
        mosi = pins & 1
        if oe & 0b1000:
            self.trace.miso_driven = True
        if self.init_done and oe == 0b0111:
            self.trace.pindirs_after_init = oe
        if self.prev_cs == 1 and cs == 0 and oe & 0b0100:
            self.cs_assert_tick = self.tick_index
            self.trace.cs_assert = self.tick_index
            self.trace.rises = []
            self.trace.falls = []
            self.trace.mosi_changes = []
            self.trace.in_ticks = []
            self.trace.mosi_bits = []
            self.trace.miso_bits = []
        if self.cs_assert_tick is not None:
            rel = self.tick_index - self.cs_assert_tick
            if mosi != self.prev_mosi:
                self.trace.mosi_changes.append((rel, mosi))
            if self.prev_sclk == 0 and sclk == 1 and cs == 0:
                self.trace.rises.append(rel)
                self.trace.mosi_bits.append(mosi)
            if self.prev_sclk == 1 and sclk == 0 and cs == 0:
                self.trace.falls.append(rel)
            if (
                hold_before == 0
                and pc_before == 7
                and self.machine.pc == 8
            ):
                self.trace.in_ticks.append(rel)
                self.trace.miso_bits.append(self.peripheral.miso)
            if self.prev_cs == 0 and cs == 1:
                self.trace.cs_deassert = self.tick_index
        if cs == 1 and sclk == 1 and self.init_done:
            self.trace.sclk_high_outside = True
        prev_valid = getattr(self, "_prev_rx", False)
        if self._retired_this_tick:
            prev_valid = False
        if self.machine.rx_valid and not prev_valid:
            self.published.append(self.machine.rx_data)
            self.trace.raw_rx = self.machine.rx_data
            self.trace.push_tick = self.tick_index
        self._prev_rx = self.machine.rx_valid
        self.prev_cs = cs
        self.prev_sclk = sclk
        self.prev_mosi = mosi

    def step_tick(self) -> None:
        data = self.tx_queue[0] if self.tx_queue else None
        pc_before = self.machine.pc
        hold_before = self.machine.hold
        sampled = self.sync.sample()
        self._retired_this_tick = self.retire and self.machine.rx_valid
        took = self.machine.tick(
            data,
            pin_in=sampled,
            rx_read=self._retired_this_tick,
        )
        if took:
            self.tx_queue.pop(0)
        self.peripheral.observe(self.machine.pins, self.machine.pindirs)
        pad = resolve_pad(self.machine.pins, self.machine.pindirs, self.peripheral.miso)
        self.sync.clock(pad)
        self.clock += 1
        for _ in range(DIVIDER - 1):
            self.peripheral.observe(self.machine.pins, self.machine.pindirs)
            pad = resolve_pad(self.machine.pins, self.machine.pindirs, self.peripheral.miso)
            self.sync.clock(pad)
            self.clock += 1
        if self.machine.pindirs == 0b0111:
            self.init_done = True
            if self.trace.idle_pins is None and ((self.machine.pins >> 2) & 1) == 1:
                self.trace.idle_pins = self.machine.pins
        self._observe_tick(pc_before, hold_before)
        self.tick_index += 1

    def run_ticks(self, count: int) -> None:
        for _ in range(count):
            self.step_tick()

    def initialize(self) -> None:
        self.run_ticks(2)
        if self.machine.pins != 0b0100 or self.machine.pindirs != 0b0111:
            raise AssertionError(
                f"idle init failed pins={self.machine.pins:04b} dirs={self.machine.pindirs:04b}"
            )
        self.run_ticks(4)
        if self.machine.pc != 2:
            raise AssertionError(f"expected pull stall, pc={self.machine.pc}")

    def run_until_push(self, limit: int = 400) -> TransactionTrace:
        start_published = len(self.published)
        for _ in range(limit):
            self.step_tick()
            if len(self.published) > start_published:
                return self.trace
        raise AssertionError("transaction did not publish a byte")


def run_logical_pair(
    logical_tx: int,
    logical_rx: int,
    sclk_hz: int = 2_500_000,
    delay_clocks: int = 0,
    retire: bool = True,
) -> SpiMachine:
    spi = SpiMachine(sclk_hz)
    spi.retire = retire
    spi.initialize()
    spi.set_response(logical_rx, delay_clocks=delay_clocks)
    spi.queue_logical(logical_tx)
    spi.run_until_push()
    return spi


class SpiAssemblyTests(unittest.TestCase):
    def test_canonical_encoding_and_image(self):
        text = ASM_PATH.read_text()
        program = assemble(text)
        self.assertEqual(source_instruction_count(text), 14)
        self.assertEqual(program[:14], EXPECTED_CANONICAL)
        self.assertEqual(program[14:], [0] * 18)
        self.assertEqual(
            [f"{word:04x}" for word in program[:14]],
            [
                "2004",
                "2027",
                "6000",
                "2047",
                "2064",
                "4300",
                "2063",
                "8303",
                "2062",
                "0045",
                "2364",
                "2465",
                "a000",
                "0002",
            ],
        )
        image = load_stream(program, 2)
        self.assertEqual(len(image), 66)
        self.assertEqual(image[:2], bytes.fromhex("02 00"))
        self.assertEqual(
            image,
            bytes.fromhex(
                "02 00 04 20 27 20 00 60 47 20 64 20 00 43 63 20 "
                "03 83 62 20 45 00 64 23 65 24 00 a0 02 00"
            )
            + bytes(36),
        )
        self.assertEqual(canonical_program(), program)
        self.assertEqual(load_image(2_500_000), image)

    def test_frequency_selection_rewrites_only_verified_delays(self):
        slow = program_for_sclk(1_250_000)
        self.assertEqual(
            [f"{word:04x}" for word in slow[:14]],
            [
                "2004",
                "2027",
                "6000",
                "2047",
                "2064",
                "4800",
                "2063",
                "8803",
                "2062",
                "0045",
                "2864",
                "2965",
                "a000",
                "0002",
            ],
        )
        self.assertEqual(slow[14:], [0] * 18)
        self.assertEqual(load_image(1_250_000)[:2], bytes.fromhex("02 00"))
        self.assertEqual(len(load_image(1_250_000)), 66)
        fast = program_for_sclk(2_500_000)
        for address in range(32):
            if address not in (5, 7, 10, 11):
                self.assertEqual(slow[address], fast[address])
        with self.assertRaises(Exception):
            program_for_sclk(1_000_000)

    def test_all_reversal_inputs(self):
        for value in range(256):
            self.assertEqual(reverse8(value), independent_reverse8(value))
        self.assertEqual(reverse8(0x96), 0x69)
        self.assertEqual(independent_reverse8(0x96), 0x69)


class SpiModelTests(unittest.TestCase):
    def _check_trace(self, spi: SpiMachine, logical_tx: int, logical_rx: int) -> None:
        timing = spi.timing
        half = int(timing["half_ticks"])
        trace = spi.trace
        self.assertEqual(trace.rises, [half + index * 2 * half for index in range(8)])
        self.assertEqual(trace.falls, [2 * half + index * 2 * half for index in range(8)])
        self.assertEqual(trace.in_ticks, [half + 1 + index * 2 * half for index in range(8)])
        self.assertEqual(len(trace.rises), 8)
        self.assertEqual(len(trace.falls), 8)
        self.assertEqual(trace.mosi_bits, msb_first_bits(logical_tx))
        self.assertEqual(spi.peripheral.mosi_bits, msb_first_bits(logical_tx))
        self.assertEqual(assemble_msb_first(trace.mosi_bits), logical_tx)
        self.assertEqual(trace.miso_bits, msb_first_bits(logical_rx))
        raw_rx = 0
        for bit in msb_first_bits(logical_rx):
            raw_rx = ((raw_rx >> 1) | (bit << 7)) & 0xFF
        self.assertEqual(trace.raw_rx, raw_rx)
        self.assertEqual(independent_reverse8(trace.raw_rx), logical_rx)
        self.assertEqual(spi.published[-1], raw_rx)
        self.assertFalse(trace.sclk_high_outside)
        self.assertFalse(trace.miso_driven)
        self.assertEqual(spi.machine.pindirs, 0b0111)
        self.assertEqual((spi.machine.pins >> 1) & 1, 0)
        self.assertEqual((spi.machine.pins >> 2) & 1, 1)
        assert trace.cs_assert is not None and trace.cs_deassert is not None
        self.assertEqual(trace.cs_deassert - trace.cs_assert, 17 * half)
        self.assertEqual(trace.rises[0], half)
        self.assertEqual(trace.cs_deassert - trace.cs_assert - trace.falls[-1], half)
        self.assertEqual(trace.mosi_bits[0], msb_first_bits(logical_tx)[0])
        self.assertEqual(trace.rises[0] - 1, half - 1)

    def test_initialization_order_and_starvation(self):
        spi = SpiMachine()
        spi.step_tick()
        self.assertEqual(spi.machine.pins, 0b0100)
        self.assertEqual(spi.machine.pindirs, 0)
        spi.step_tick()
        self.assertEqual(spi.machine.pins, 0b0100)
        self.assertEqual(spi.machine.pindirs, 0b0111)
        spi.run_ticks(20)
        self.assertEqual(spi.machine.pc, 2)
        self.assertEqual(spi.machine.pins, 0b0100)
        self.assertEqual(spi.published, [])
        self.assertEqual(spi.trace.rises, [])
        self.assertFalse(spi.trace.miso_driven)

    def test_primary_schedule_and_directed_pairs(self):
        for logical_tx, logical_rx in DIRECTED:
            spi = run_logical_pair(logical_tx, logical_rx, 2_500_000)
            self._check_trace(spi, logical_tx, logical_rx)
            self.assertEqual(spi.trace.in_ticks[0], 6)
            self.assertEqual(spi.trace.rises[0], 5)
            self.assertEqual(spi.trace.falls[-1], 80)
            self.assertEqual(spi.trace.cs_deassert - spi.trace.cs_assert, 85)
            self.assertEqual(spi.trace.push_tick - spi.trace.cs_assert, 90)

    def test_secondary_frequency_schedule(self):
        spi = run_logical_pair(0x96, 0x37, 1_250_000)
        self._check_trace(spi, 0x96, 0x37)
        self.assertEqual(spi.trace.rises[0], 10)
        self.assertEqual(spi.trace.in_ticks[0], 11)
        self.assertEqual(spi.trace.falls[-1], 160)
        self.assertEqual(spi.trace.cs_deassert - spi.trace.cs_assert, 170)
        self.assertEqual(spi.trace.push_tick - spi.trace.cs_assert, 180)

    def test_all_tx_and_rx_bytes(self):
        cases = 0
        for value in range(256):
            spi_tx = run_logical_pair(value, value ^ 0xA5, 2_500_000)
            self._check_trace(spi_tx, value, value ^ 0xA5)
            spi_rx = run_logical_pair(value ^ 0x3C, value, 2_500_000)
            self._check_trace(spi_rx, value ^ 0x3C, value)
            cases += 2
        self.assertEqual(cases, 512)

    def test_consecutive_transactions(self):
        spi = SpiMachine()
        spi.initialize()
        pairs = list(DIRECTED)
        traces = []
        for logical_tx, logical_rx in pairs:
            spi.set_response(logical_rx)
            spi.queue_logical(logical_tx)
            spi.run_until_push()
            traces.append(
                (
                    spi.trace.cs_assert,
                    spi.trace.cs_deassert,
                    list(spi.trace.rises),
                )
            )
            self._check_trace(spi, logical_tx, logical_rx)
        self.assertEqual(len(spi.published), len(pairs))
        for first, second in zip(traces, traces[1:]):
            assert first[1] is not None and second[0] is not None
            self.assertGreaterEqual(second[0] - first[1], 5)

    def test_blocked_push_does_not_stretch_or_start_next(self):
        spi = SpiMachine()
        spi.retire = False
        spi.initialize()
        spi.set_response(0x11)
        spi.queue_logical(0xA5)
        spi.run_until_push()
        first_raw = spi.published[0]
        first_trace = spi.trace
        self.assertEqual(first_trace.rises, [5, 15, 25, 35, 45, 55, 65, 75])
        spi.set_response(0x22)
        spi.queue_logical(0x3C)
        second_deassert = None
        prev_cs = 1
        for _ in range(200):
            spi.step_tick()
            cs = (spi.machine.pins >> 2) & 1
            if prev_cs == 0 and cs == 1 and spi.trace.rises == [5, 15, 25, 35, 45, 55, 65, 75]:
                second_deassert = spi.tick_index
                break
            prev_cs = cs
        self.assertIsNotNone(second_deassert)
        self.assertEqual(spi.trace.rises, [5, 15, 25, 35, 45, 55, 65, 75])
        self.assertEqual(spi.machine.rx_data, first_raw)
        self.assertTrue(spi.machine.rx_valid)
        self.assertEqual(len(spi.published), 1)
        spi.queue_logical(0x5A)
        cs_asserts = 0
        prev_cs = 1
        for _ in range(40):
            spi.step_tick()
            cs = (spi.machine.pins >> 2) & 1
            if prev_cs == 1 and cs == 0:
                cs_asserts += 1
            prev_cs = cs
            self.assertEqual(spi.machine.rx_data, first_raw)
            self.assertEqual((spi.machine.pins >> 1) & 1, 0)
            self.assertEqual((spi.machine.pins >> 2) & 1, 1)
        self.assertEqual(cs_asserts, 0)
        self.assertEqual(spi.machine.pc, 12)
        spi.retire = True
        spi.run_ticks(4)
        self.assertEqual(len(spi.published), 2)
        self.assertEqual(independent_reverse8(spi.published[1]), 0x22)
        spi.run_until_push()
        self.assertEqual(len(spi.published), 3)

    def test_pull_stalls_only_while_cs_inactive(self):
        spi = SpiMachine()
        spi.initialize()
        spi.run_ticks(10)
        self.assertEqual((spi.machine.pins >> 2) & 1, 1)
        self.assertEqual(spi.machine.pc, 2)
        spi.set_response(0x96)
        spi.queue_logical(0x96)
        saw_stall_with_cs_low = False
        for _ in range(120):
            waiting = not spi.tx_queue and spi.machine.pc == 2
            spi.step_tick()
            if waiting and ((spi.machine.pins >> 2) & 1) == 0:
                saw_stall_with_cs_low = True
            if spi.published:
                break
        self.assertFalse(saw_stall_with_cs_low)
        self.assertEqual(len(spi.published), 1)

    def test_peripheral_delay_within_sample_window(self):
        for delay_clocks in (0, 1, 3, 5):
            spi = run_logical_pair(0xC3, 0x69, 2_500_000, delay_clocks=delay_clocks)
            self._check_trace(spi, 0xC3, 0x69)


class SpiAllModePeripheral:
    """Independent SPI peripheral for Modes 0-3."""

    def __init__(self, mode: int, logical_rx: int, delay_clocks: int = 0) -> None:
        from spi import mode_info

        info = mode_info(mode)
        self.cpol = int(info["cpol"])
        self.cpha = int(info["cpha"])
        self.bits = msb_first_bits(logical_rx)
        self.delay_clocks = delay_clocks
        self.miso = 0
        self.index = 0
        self.active = False
        self.prev_cs = 1
        self.prev_sclk = self.cpol
        self.pending_bit: int | None = None
        self.pending_at: int | None = None
        self.mosi_bits: list[int] = []
        self.clock = 0

    def observe(self, pins: int, pindirs: int) -> None:
        driven = pindirs & 0b0111 == 0b0111
        cs = (pins >> 2) & 1 if driven else 1
        sclk = (pins >> 1) & 1 if driven else self.cpol
        mosi = pins & 1
        if self.pending_at is not None and self.clock >= self.pending_at:
            self.miso = self.pending_bit if self.pending_bit is not None else 0
            self.pending_bit = None
            self.pending_at = None
        leading = self.prev_sclk == self.cpol and sclk != self.cpol
        trailing = self.prev_sclk != self.cpol and sclk == self.cpol
        if driven and self.prev_cs == 1 and cs == 0:
            self.active = True
            self.index = 0
            self.mosi_bits = []
            if self.cpha == 0:
                self._schedule(self.bits[0])
        elif self.active and cs == 0:
            if self.cpha == 0:
                if leading:
                    self.mosi_bits.append(mosi)
                if trailing:
                    self.index += 1
                    if self.index < 8:
                        self._schedule(self.bits[self.index])
            else:
                if leading and self.index < 8:
                    self._schedule(self.bits[self.index])
                if trailing:
                    self.mosi_bits.append(mosi)
                    self.index += 1
        elif self.active and self.prev_cs == 0 and cs == 1:
            self.active = False
            self.pending_bit = None
            self.pending_at = None
        self.prev_cs = cs
        self.prev_sclk = sclk
        self.clock += 1

    def _schedule(self, bit: int) -> None:
        if self.delay_clocks <= 0:
            self.miso = bit
            self.pending_bit = None
            self.pending_at = None
        else:
            self.pending_bit = bit
            self.pending_at = self.clock + self.delay_clocks


class SpiModeMachine:
    def __init__(self, mode: int, sclk_hz: int = 2_500_000) -> None:
        from spi import DIVIDER as SPI_DIVIDER
        from spi import idle_pins, mode_info, program_for, timing_for_sclk as spi_timing

        self.mode = mode
        self.info = mode_info(mode)
        self.sclk_hz = sclk_hz
        self.timing = spi_timing(sclk_hz)
        self.program = program_for(mode, sclk_hz)
        self.machine = Machine(self.program, divider=SPI_DIVIDER)
        self.sync = PinSync()
        self.clock = 0
        self.tick_index = 0
        self.tx_queue: list[int] = []
        self.retire = True
        self.published: list[int] = []
        self.peripheral = SpiAllModePeripheral(mode, 0xFF)
        self.prev_cs = 1
        self.prev_sclk = int(self.info["cpol"])
        self.idle = idle_pins(mode)
        self.cs_assert_tick: int | None = None
        self.leading: list[int] = []
        self.trailing: list[int] = []
        self.in_ticks: list[int] = []
        self.mosi_bits: list[int] = []
        self.miso_bits: list[int] = []
        self.cs_deassert: int | None = None
        self.push_tick: int | None = None
        self.raw_rx: int | None = None
        self.init_done = False
        self._prev_rx = False
        self._retired_this_tick = False

    def set_response(self, logical_rx: int, delay_clocks: int = 0) -> None:
        self.peripheral = SpiAllModePeripheral(self.mode, logical_rx, delay_clocks)
        self.peripheral.clock = self.clock
        self.peripheral.prev_cs = (self.machine.pins >> 2) & 1 if self.machine.pindirs else 1
        self.peripheral.prev_sclk = (
            (self.machine.pins >> 1) & 1 if self.machine.pindirs else int(self.info["cpol"])
        )

    def queue_logical(self, logical_tx: int) -> None:
        self.tx_queue.append(independent_reverse8(logical_tx))

    def step_tick(self) -> None:
        data = self.tx_queue[0] if self.tx_queue else None
        sampled = self.sync.sample()
        pc_before = self.machine.pc
        hold_before = self.machine.hold
        opcode_before = (self.machine.mem[pc_before] >> 13) & 0x7
        self._retired_this_tick = self.retire and self.machine.rx_valid
        took = self.machine.tick(data, pin_in=sampled, rx_read=self._retired_this_tick)
        if took:
            self.tx_queue.pop(0)
        self.peripheral.observe(self.machine.pins, self.machine.pindirs)
        pad = resolve_pad(self.machine.pins, self.machine.pindirs, self.peripheral.miso)
        self.sync.clock(pad)
        self.clock += 1
        for _ in range(DIVIDER - 1):
            self.peripheral.observe(self.machine.pins, self.machine.pindirs)
            pad = resolve_pad(self.machine.pins, self.machine.pindirs, self.peripheral.miso)
            self.sync.clock(pad)
            self.clock += 1
        pins = self.machine.pins
        cs = (pins >> 2) & 1
        sclk = (pins >> 1) & 1
        mosi = pins & 1
        cpol = int(self.info["cpol"])
        cpha = int(self.info["cpha"])
        if self.machine.pindirs == 0b0111:
            self.init_done = True
        if self.prev_cs == 1 and cs == 0:
            self.cs_assert_tick = self.tick_index
            self.leading = []
            self.trailing = []
            self.in_ticks = []
            self.mosi_bits = []
            self.miso_bits = []
        if self.cs_assert_tick is not None:
            rel = self.tick_index - self.cs_assert_tick
            leading = self.prev_sclk == cpol and sclk != cpol and cs == 0
            trailing = self.prev_sclk != cpol and sclk == cpol and cs == 0
            if hold_before == 0 and opcode_before == 0b100:
                self.in_ticks.append(rel)
            if leading:
                self.leading.append(rel)
                if cpha == 0:
                    self.mosi_bits.append(mosi)
                    self.miso_bits.append(self.peripheral.miso)
            if trailing:
                self.trailing.append(rel)
                if cpha == 1:
                    self.mosi_bits.append(mosi)
                    self.miso_bits.append(self.peripheral.miso)
            if self.prev_cs == 0 and cs == 1:
                self.cs_deassert = self.tick_index
        prev_valid = self._prev_rx
        if self._retired_this_tick:
            prev_valid = False
        if self.machine.rx_valid and not prev_valid:
            self.published.append(self.machine.rx_data)
            self.raw_rx = self.machine.rx_data
            self.push_tick = self.tick_index
        self._prev_rx = self.machine.rx_valid
        self.prev_cs = cs
        self.prev_sclk = sclk
        self.tick_index += 1

    def initialize(self) -> None:
        for _ in range(2):
            self.step_tick()
        if self.machine.pindirs != 0b0111:
            raise AssertionError("SPI directions were not enabled")
        if ((self.machine.pins >> 2) & 1) != 1:
            raise AssertionError("CS# was not idle high after init")
        if ((self.machine.pins >> 1) & 1) != int(self.info["cpol"]):
            raise AssertionError("SCLK idle polarity is wrong")
        for _ in range(4):
            self.step_tick()

    def run_until_push(self, limit: int = 500) -> None:
        start = len(self.published)
        for _ in range(limit):
            self.step_tick()
            if len(self.published) > start:
                return
        raise AssertionError("transaction did not publish a byte")


def run_mode_pair(mode: int, logical_tx: int, logical_rx: int, sclk_hz: int, delay_clocks: int = 0):
    spi = SpiModeMachine(mode, sclk_hz)
    spi.initialize()
    spi.set_response(logical_rx, delay_clocks=delay_clocks)
    spi.queue_logical(logical_tx)
    spi.run_until_push()
    return spi


class SpiSharedGeneratorTests(unittest.TestCase):
    def test_mode0_image_identity(self):
        from spi import load_image as shared_image
        from spi_mode0 import load_image as mode0_image

        for freq in (2_500_000, 1_250_000):
            self.assertEqual(shared_image(0, freq), mode0_image(freq))

    def test_invalid_helper_arguments(self):
        from spi import SpiError, load_image, program_for, reverse8

        with self.assertRaises(SpiError):
            program_for(4, 2_500_000)
        with self.assertRaises(SpiError):
            program_for(0, 1_000_000)
        with self.assertRaises(SpiError):
            reverse8(256)
        with self.assertRaises(SpiError):
            load_image(-1, 2_500_000)

    def test_cpha1_canonical_encodings(self):
        from spi import program_for

        mode1 = program_for(1, 2_500_000)
        self.assertEqual(
            [f"{word:04x}" for word in mode1[:13]],
            [
                "2004",
                "2027",
                "6000",
                "2047",
                "2464",
                "2063",
                "4300",
                "2062",
                "8303",
                "0045",
                "2465",
                "a000",
                "0002",
            ],
        )
        self.assertEqual(mode1[13:], [0] * 19)
        mode3 = program_for(3, 2_500_000)
        self.assertEqual(mode3[0] & 0xF, 6)
        self.assertEqual(mode3[5] & 1, 0)
        self.assertEqual(mode3[7] & 1, 1)


class SpiAllModeModelTests(unittest.TestCase):
    def _check(self, spi: SpiModeMachine, logical_tx: int, logical_rx: int) -> None:
        half = int(spi.timing["half_ticks"])
        cpha = int(spi.info["cpha"])
        self.assertEqual(spi.leading, [half + index * 2 * half for index in range(8)])
        self.assertEqual(spi.trailing, [2 * half + index * 2 * half for index in range(8)])
        if cpha == 0:
            self.assertEqual(spi.in_ticks, [half + 1 + index * 2 * half for index in range(8)])
        else:
            self.assertEqual(spi.in_ticks, [2 * half + 1 + index * 2 * half for index in range(8)])
        self.assertEqual(spi.mosi_bits, msb_first_bits(logical_tx))
        self.assertEqual(spi.peripheral.mosi_bits, msb_first_bits(logical_tx))
        self.assertEqual(assemble_msb_first(spi.mosi_bits), logical_tx)
        self.assertEqual(spi.miso_bits, msb_first_bits(logical_rx))
        raw_rx = 0
        for bit in msb_first_bits(logical_rx):
            raw_rx = ((raw_rx >> 1) | (bit << 7)) & 0xFF
        self.assertEqual(spi.raw_rx, raw_rx)
        self.assertEqual(independent_reverse8(spi.raw_rx), logical_rx)
        assert spi.cs_assert_tick is not None and spi.cs_deassert is not None
        self.assertEqual(spi.cs_deassert - spi.cs_assert_tick, 17 * half)
        self.assertEqual(spi.push_tick - spi.cs_assert_tick, 18 * half)
        self.assertEqual((spi.machine.pins >> 2) & 1, 1)
        self.assertEqual((spi.machine.pins >> 1) & 1, int(spi.info["cpol"]))
        self.assertEqual(spi.machine.pindirs, 0b0111)

    def test_all_modes_and_frequencies_directed(self):
        for mode in (0, 1, 2, 3):
            for freq in (2_500_000, 1_250_000):
                for logical_tx, logical_rx in DIRECTED:
                    spi = run_mode_pair(mode, logical_tx, logical_rx, freq)
                    self._check(spi, logical_tx, logical_rx)

    def test_all_tx_and_rx_bytes_all_modes(self):
        cases = 0
        for mode in (0, 1, 2, 3):
            for freq in (2_500_000, 1_250_000):
                for value in range(256):
                    spi_tx = run_mode_pair(mode, value, value ^ 0xA5, freq)
                    self._check(spi_tx, value, value ^ 0xA5)
                    spi_rx = run_mode_pair(mode, value ^ 0x3C, value, freq)
                    self._check(spi_rx, value ^ 0x3C, value)
                    cases += 2
        self.assertEqual(cases, 4096)

    def test_starvation_backpressure_consecutive_and_delays(self):
        for mode in (0, 1, 2, 3):
            spi = SpiModeMachine(mode, 2_500_000)
            spi.initialize()
            spi.run_ticks = lambda count, target=spi: [target.step_tick() for _ in range(count)]
            for _ in range(20):
                spi.step_tick()
            self.assertEqual(spi.published, [])
            self.assertEqual(spi.leading, [])
            spi.retire = False
            spi.set_response(0x11)
            spi.queue_logical(0xA5)
            spi.run_until_push()
            first_raw = spi.published[0]
            spi.set_response(0x22)
            spi.queue_logical(0x3C)
            for _ in range(200):
                spi.step_tick()
                if spi.cs_deassert is not None and len(spi.leading) == 8 and not spi.machine.rx_valid:
                    break
                if spi.cs_deassert is not None and (spi.machine.pins >> 2) & 1:
                    if spi.leading == [5, 15, 25, 35, 45, 55, 65, 75]:
                        break
            self.assertEqual(spi.machine.rx_data, first_raw)
            spi.queue_logical(0x5A)
            asserts = 0
            prev_cs = 1
            for _ in range(40):
                spi.step_tick()
                cs = (spi.machine.pins >> 2) & 1
                if prev_cs == 1 and cs == 0:
                    asserts += 1
                prev_cs = cs
            self.assertEqual(asserts, 0)
            spi.retire = True
            for _ in range(8):
                spi.step_tick()
            self.assertGreaterEqual(len(spi.published), 2)
            for delay in (0, 1, 3, 5):
                delayed = run_mode_pair(mode, 0xC3, 0x69, 2_500_000, delay_clocks=delay)
                self._check(delayed, 0xC3, 0x69)

    def test_mode3_delayed_in_mutation_is_rejected(self):
        from spi import program_for

        words = program_for(3, 2_500_000)
        delay7 = (words[7] >> 8) & 0x1F
        delay8 = (words[8] >> 8) & 0x1F
        words[7] = (words[7] & ~0x1F00) | ((delay7 + 1) << 8)
        words[8] = (words[8] & ~0x1F00) | ((delay8 - 1) << 8)
        spi = SpiModeMachine(3, 2_500_000)
        spi.program = list(words)
        spi.machine = Machine(spi.program, divider=DIVIDER)
        spi.initialize()
        spi.set_response(0x37)
        spi.queue_logical(0x96)
        spi.run_until_push()
        self.assertEqual(spi.leading, [5, 15, 25, 35, 45, 55, 65, 75])
        self.assertEqual(spi.trailing, [10, 20, 30, 40, 50, 60, 70, 80])
        self.assertEqual(spi.in_ticks, [12, 22, 32, 42, 52, 62, 72, 82])
        with self.assertRaises(AssertionError):
            self._check(spi, 0x96, 0x37)


if __name__ == "__main__":
    unittest.main()
