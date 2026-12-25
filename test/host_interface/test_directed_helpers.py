"""Standalone checks for corrected D09/D10 directed-test helpers."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sw"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from pio_model import Machine, assemble  # noqa: E402
from uart_checker import UartCheckError, check_uart_trace, frame_bits  # noqa: E402


def word31_source() -> str:
    return "set pindirs, 15\njmp 31\n" + "jmp 0\n" * 29 + "set pins, 5\n"


def correct_uart_trace(byte: int, divider: int) -> list[tuple[int, int]]:
    samples = [(1, 1)] * 3
    for bit in frame_bits(byte):
        samples.extend([(bit, 1)] * divider)
    samples.extend([(1, 1)] * 3)
    return samples


class Word31ImageTests(unittest.TestCase):
    def test_word31_image_places_set_pins_at_address_31(self):
        words = assemble(word31_source())
        self.assertEqual(len(words), 32)
        self.assertEqual(words[31], 0x2005)
        self.assertEqual(words[30], 0x0000)
        machine = Machine(words, divider=2)
        seen = False
        for _ in range(8):
            machine.tick(None)
            if machine.pindirs == 15 and machine.pins == 5:
                seen = True
                break
        self.assertTrue(seen, f"model never reached pins=5 dirs=15, last pins={machine.pins}")


class UartCheckerTests(unittest.TestCase):
    def test_correctly_timed_frame_passes(self):
        check_uart_trace(correct_uart_trace(0x3C, 434), 0x3C, 434)

    def test_incorrect_start_duration_fails(self):
        samples = correct_uart_trace(0x01, 8)
        # 0x01 has data bit 0 = 1, so a short start is visible immediately.
        del samples[3]
        with self.assertRaises(UartCheckError):
            check_uart_trace(samples, 0x01, 8)

    def test_incorrect_data_bit_fails(self):
        samples = correct_uart_trace(0x3C, 8)
        # First data bit of 0x3C is 0. Flip one sample inside that bit.
        samples[3 + 8] = (1, 1)
        with self.assertRaises(UartCheckError) as ctx:
            check_uart_trace(samples, 0x3C, 8)
        self.assertIn("data", str(ctx.exception))

    def test_incorrect_stop_bit_fails(self):
        samples = correct_uart_trace(0x3C, 8)
        samples[3 + 9 * 8] = (0, 1)
        with self.assertRaises(UartCheckError) as ctx:
            check_uart_trace(samples, 0x3C, 8)
        self.assertIn("stop", str(ctx.exception))

    def test_output_enable_deassertion_fails(self):
        samples = correct_uart_trace(0x3C, 8)
        samples[3 + 4] = (0, 0)
        with self.assertRaises(UartCheckError) as ctx:
            check_uart_trace(samples, 0x3C, 8)
        self.assertIn("output enable", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
