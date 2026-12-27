"""UART RX program checks against the tick model and assembler.

Wire timing is derived from the requested baud rate and the 50 MHz
system clock. Receiver divider and instruction schedule are not used
as the UART reference.
"""

from __future__ import annotations

import pathlib
import unittest

from pio_model import Machine, assemble, encode, load_stream

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASM_PATH = ROOT / "sw" / "uart_rx.asm"
SYS_CLK_HZ = 50_000_000
BIT_TICKS = 31
BAUD_DIVIDERS = {
    115200: 14,
    57600: 28,
    9600: 168,
}
DIRECTED = (0x00, 0xFF, 0x55, 0xAA, 0x01, 0x80, 0x96, 0x37)
SAMPLE_TICKS = (46, 77, 108, 139, 170, 201, 232, 263)
STOP_TICK = 294
START_VALIDATE_TICK = 15

EXPECTED_WORDS = [
    encode(0b110, 0, 1, 0),
    encode(0b110, 0, 0, 0),
    encode(0b001, 14, 1, 0),
    encode(0b000, 0, 0b011, 0),
    encode(0b001, 30, 1, 0),
    encode(0b001, 0, 2, 7),
    encode(0b100, 30, 0, 0),
    encode(0b000, 0, 0b010, 6),
    encode(0b000, 0, 0b011, 10),
    encode(0b000, 0, 0, 0),
    encode(0b101, 0, 0, 0),
    encode(0b000, 0, 0, 0),
]


def source_instruction_count(text: str) -> int:
    count = 0
    for raw in text.splitlines():
        line = raw.split(";", 1)[0].strip()
        if line and not line.endswith(":"):
            count += 1
    return count


class Wire:
    """Asynchronous UART line. Level changes are stored in system clocks."""

    def __init__(self) -> None:
        self.events: list[tuple[float, int]] = [(0.0, 1)]

    def drive(self, clock: float, level: int) -> None:
        self.events.append((float(clock), 1 if level else 0))

    def level_at(self, clock: float) -> int:
        level = 1
        for when, value in self.events:
            if when <= clock:
                level = value
            else:
                break
        return level


def bit_clocks(baud: float) -> float:
    if baud <= 0:
        raise ValueError("baud must be positive")
    return SYS_CLK_HZ / float(baud)


def emit_frame(
    wire: Wire,
    start_clock: float,
    baud: float,
    payload: int,
    stop: int = 1,
    data_bits: int = 8,
) -> float:
    period = bit_clocks(baud)
    wire.drive(start_clock, 0)
    clock = start_clock + period
    for index in range(data_bits):
        wire.drive(clock, (payload >> index) & 1)
        clock += period
    wire.drive(clock, stop)
    clock += period
    wire.drive(clock, 1)
    return clock


class Receiver:
    def __init__(self, divider: int) -> None:
        self.divider = divider
        self.program = assemble(ASM_PATH.read_text())
        self.machine = Machine(self.program, divider=divider)
        self.wire = Wire()
        self.tick_index = 0
        self.published: list[int] = []
        self.sample_ticks: list[int] = []
        self.start_detect_tick: int | None = None
        self.pindirs_trace: list[int] = []

    def sample_clock(self) -> float:
        return float(self.tick_index * self.divider)

    def step(self, rx_read: bool = False) -> None:
        pin = self.wire.level_at(self.sample_clock())
        prev_pc = self.machine.pc
        prev_hold = self.machine.hold
        prev_rx = self.machine.rx_valid
        prev_data = self.machine.rx_data
        self.machine.tick(None, pin_in=pin, rx_read=rx_read)
        self.pindirs_trace.append(self.machine.pindirs)
        if self.start_detect_tick is None and prev_pc == 1 and self.machine.pc != 1:
            self.start_detect_tick = self.tick_index
        if self.machine.hold == 30 and prev_hold == 0 and self.machine.pc == 7:
            self.sample_ticks.append(self.tick_index)
        if self.machine.rx_valid and (
            not prev_rx or self.machine.rx_data != prev_data
        ):
            self.published.append(self.machine.rx_data)
        self.tick_index += 1

    def run_ticks(self, count: int, retire: bool = True) -> None:
        for _ in range(count):
            self.step(rx_read=retire and self.machine.rx_valid)

    def arm(self, idle_ticks: int = 8) -> None:
        self.run_ticks(idle_ticks, retire=True)
        if self.machine.pc != 1:
            raise AssertionError(f"receiver did not arm on wait 0, pc={self.machine.pc}")

    def ticks_for_clocks(self, clocks: float) -> int:
        return int(clocks / self.divider) + 8


def receive_payloads(
    payloads: list[int],
    baud: float,
    divider: int,
    phase_clocks: float = 0.0,
    retire: bool = True,
    idle_clocks: float = 40.0,
) -> Receiver:
    rx = Receiver(divider)
    rx.arm()
    clock = rx.sample_clock() + idle_clocks + phase_clocks
    for payload in payloads:
        clock = emit_frame(rx.wire, clock, baud, payload)
        clock += idle_clocks
    end_clock = clock + 4 * bit_clocks(baud)
    while rx.sample_clock() <= end_clock:
        rx.step(rx_read=retire and rx.machine.rx_valid)
        if len(rx.published) >= len(payloads) and retire:
            rx.run_ticks(4, retire=True)
            break
    return rx


class UartRxAssemblyTests(unittest.TestCase):
    def test_successful_assembly_and_encoding(self):
        text = ASM_PATH.read_text()
        program = assemble(text)
        self.assertEqual(source_instruction_count(text), 12)
        self.assertEqual(program[:12], EXPECTED_WORDS)
        self.assertEqual(program[12:], [0] * 20)
        self.assertEqual(
            [f"{word:04x}" for word in program[:12]],
            [
                "c020",
                "c000",
                "2e20",
                "0060",
                "3e20",
                "2047",
                "9e00",
                "0046",
                "006a",
                "0000",
                "a000",
                "0000",
            ],
        )

    def test_load_stream_and_divider_encoding(self):
        program = assemble(ASM_PATH.read_text())
        image14 = load_stream(program, 14)
        self.assertEqual(len(image14), 66)
        self.assertEqual(
            image14,
            bytes.fromhex(
                "0e 00 20 c0 00 c0 20 2e 60 00 20 3e 47 20 00 9e 46 00 "
                "6a 00 00 00 00 a0 00 00"
            )
            + bytes(40),
        )
        self.assertEqual(load_stream(program, 28)[:2], bytes.fromhex("1c 00"))
        self.assertEqual(load_stream(program, 168)[:2], bytes.fromhex("a8 00"))
        self.assertEqual(load_stream(program, 28)[2:], image14[2:])
        self.assertEqual(load_stream(program, 168)[2:], image14[2:])


class UartRxModelTests(unittest.TestCase):
    def test_sampling_schedule(self):
        rx = Receiver(14)
        rx.arm()
        start_clock = rx.sample_clock()
        emit_frame(rx.wire, start_clock, 115200, 0x96)
        rx.run_ticks(STOP_TICK + 8, retire=True)
        self.assertIsNotNone(rx.start_detect_tick)
        detect = rx.start_detect_tick
        self.assertEqual(
            [tick - detect for tick in rx.sample_ticks],
            list(SAMPLE_TICKS),
        )
        self.assertEqual(rx.published, [0x96])
        self.assertEqual(rx.machine.pindirs, 0)
        self.assertTrue(all(value == 0 for value in rx.pindirs_trace))

        probe = Receiver(14)
        probe.arm()
        emit_frame(probe.wire, probe.sample_clock(), 115200, 0x96)
        seen_validate = False
        seen_stop = False
        published_tick = None
        for _ in range(STOP_TICK + 8):
            prev_pc = probe.machine.pc
            prev_rx = probe.machine.rx_valid
            probe.step(rx_read=False)
            if probe.start_detect_tick is None:
                continue
            rel = probe.tick_index - 1 - probe.start_detect_tick
            if rel == START_VALIDATE_TICK:
                self.assertEqual(prev_pc, 3)
                seen_validate = True
            if rel == STOP_TICK:
                self.assertEqual(prev_pc, 7)
                seen_stop = True
            if probe.machine.rx_valid and not prev_rx:
                published_tick = rel
        self.assertTrue(seen_validate)
        self.assertTrue(seen_stop)
        self.assertEqual(published_tick, STOP_TICK)

    def test_all_byte_values(self):
        for baud, divider in BAUD_DIVIDERS.items():
            for payload in range(256):
                rx = receive_payloads([payload], baud, divider)
                self.assertEqual(
                    rx.published,
                    [payload],
                    f"baud {baud} payload 0x{payload:02x} got {rx.published}",
                )
                self.assertEqual(rx.machine.pindirs, 0)

    def test_directed_and_consecutive_frames(self):
        for baud, divider in BAUD_DIVIDERS.items():
            rx = receive_payloads(list(DIRECTED), baud, divider, idle_clocks=0.0)
            self.assertEqual(rx.published, list(DIRECTED), f"baud {baud}")

    def test_idle_high(self):
        rx = Receiver(14)
        rx.arm()
        rx.run_ticks(BIT_TICKS * 20, retire=True)
        self.assertEqual(rx.published, [])
        self.assertFalse(rx.machine.rx_valid)
        self.assertEqual(rx.machine.pc, 1)
        self.assertEqual(rx.machine.pindirs, 0)

    def test_false_start_rejection_and_recovery(self):
        rx = Receiver(14)
        rx.arm()
        period = bit_clocks(115200)
        start = rx.sample_clock() + 20
        rx.wire.drive(start, 0)
        rx.wire.drive(start + 0.25 * period, 1)
        recover = start + 2 * period
        emit_frame(rx.wire, recover, 115200, 0x5A)
        end = recover + 12 * period
        while rx.sample_clock() <= end:
            rx.step(rx_read=rx.machine.rx_valid)
        self.assertEqual(rx.published, [0x5A])

    def test_invalid_stop_rejection_and_recovery(self):
        rx = Receiver(14)
        rx.arm()
        period = bit_clocks(115200)
        start = rx.sample_clock() + 20
        emit_frame(rx.wire, start, 115200, 0xA5, stop=0)
        rx.wire.drive(start + 10 * period, 1)
        recover = start + 12 * period
        emit_frame(rx.wire, recover, 115200, 0x3C)
        end = recover + 12 * period
        while rx.sample_clock() <= end:
            rx.step(rx_read=rx.machine.rx_valid)
        self.assertEqual(rx.published, [0x3C])

    def test_extended_low_and_recovery(self):
        rx = Receiver(14)
        rx.arm()
        period = bit_clocks(115200)
        start = rx.sample_clock() + 20
        rx.wire.drive(start, 0)
        hold_until = start + 25 * period
        while rx.sample_clock() <= hold_until:
            rx.step(rx_read=rx.machine.rx_valid)
        self.assertEqual(rx.published, [])
        self.assertFalse(rx.machine.rx_valid)
        rx.wire.drive(hold_until, 1)
        recover = hold_until + 2 * period
        emit_frame(rx.wire, recover, 115200, 0x81)
        end = recover + 12 * period
        while rx.sample_clock() <= end:
            rx.step(rx_read=rx.machine.rx_valid)
        self.assertEqual(rx.published, [0x81])

    def test_blocked_push_and_publication_after_retirement(self):
        rx = Receiver(14)
        rx.arm()
        period = bit_clocks(115200)
        start = rx.sample_clock() + 20
        emit_frame(rx.wire, start, 115200, 0x11)
        second = start + 12 * period
        emit_frame(rx.wire, second, 115200, 0x22)
        end_first = start + 11 * period
        while rx.sample_clock() <= end_first:
            rx.step(rx_read=False)
        self.assertTrue(rx.machine.rx_valid)
        self.assertEqual(rx.machine.rx_data, 0x11)
        held = rx.machine.rx_data
        end_second = second + 11 * period
        while rx.sample_clock() <= end_second:
            rx.step(rx_read=False)
            self.assertEqual(rx.machine.rx_data, held)
            self.assertTrue(rx.machine.rx_valid)
        self.assertEqual(rx.published, [0x11])
        self.assertEqual(rx.machine.isr, 0x22)
        rx.step(rx_read=True)
        for _ in range(8):
            if rx.machine.rx_valid and rx.machine.rx_data == 0x22:
                break
            rx.step(rx_read=False)
        self.assertTrue(rx.machine.rx_valid)
        self.assertEqual(rx.machine.rx_data, 0x22)
        self.assertEqual(rx.published, [0x11, 0x22])

    def test_phase_and_baud_offset(self):
        payloads = (0x00, 0x96, 0xC3, 0x7E)
        phases = (0.0, 1.0, 3.5, 7.0, 13.0)
        offsets = (-0.02, 0.0, 0.02)
        cases = 0
        for baud, divider in BAUD_DIVIDERS.items():
            for offset in offsets:
                wire_baud = baud * (1.0 + offset)
                for phase in phases:
                    rx = receive_payloads(
                        list(payloads),
                        wire_baud,
                        divider,
                        phase_clocks=phase,
                    )
                    self.assertEqual(
                        rx.published,
                        list(payloads),
                        f"baud {baud} offset {offset} phase {phase} got {rx.published}",
                    )
                    cases += 1
        self.assertEqual(cases, 3 * 3 * 5)

    def test_protocol_outputs_remain_released(self):
        rx = receive_payloads([0x55, 0xAA], 57600, 28)
        self.assertEqual(rx.published, [0x55, 0xAA])
        self.assertTrue(all(value == 0 for value in rx.pindirs_trace))
        self.assertEqual(rx.machine.pins, 0b0001)


if __name__ == "__main__":
    unittest.main()
