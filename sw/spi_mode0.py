#!/usr/bin/env python3
"""Host-side SPI Mode 0 helpers.

This module does not change assembler or engine semantics. Logical SPI
bytes are MSB first. The pin engine shifts LSB first, so software reverses
each eight-bit payload before TX and after RX.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

from pio_model import assemble, load_stream

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASM_PATH = ROOT / "sw" / "spi_mode0.asm"

DIVIDER = 2
SYS_CLK_HZ = 50_000_000
TICK_NS = 40.0
IDLE_PINS = 0b0100
PROTOCOL_OE = 0b0111
RUNNING_UIO_OE = 0x5E

# Canonical source uses the 2.5 MHz delays. Frequency selection rewrites
# only the delay fields of these verified scheduling instructions.
DELAY_SITES = {
    5: {"opcode": 0b010, "name": "out"},
    7: {"opcode": 0b100, "pin": 3, "name": "in pin 3"},
    10: {"opcode": 0b001, "set_pin": 2, "value": 0, "name": "set pin 2, 0"},
    11: {"opcode": 0b001, "set_pin": 2, "value": 1, "name": "set pin 2, 1"},
}

TIMING = {
    2_500_000: {
        "sclk_hz": 2_500_000,
        "half_ticks": 5,
        "bit_ticks": 10,
        "out_delay": 3,
        "in_delay": 3,
        "cs_hold_delay": 3,
        "cs_high_delay": 4,
        "cs_setup_ns": 200.0,
        "high_ns": 200.0,
        "low_ns": 200.0,
        "mosi_setup_ns": 160.0,
        "final_hold_ns": 200.0,
        "cs_high_ns": 200.0,
    },
    1_250_000: {
        "sclk_hz": 1_250_000,
        "half_ticks": 10,
        "bit_ticks": 20,
        "out_delay": 8,
        "in_delay": 8,
        "cs_hold_delay": 8,
        "cs_high_delay": 9,
        "cs_setup_ns": 400.0,
        "high_ns": 400.0,
        "low_ns": 400.0,
        "mosi_setup_ns": 360.0,
        "final_hold_ns": 400.0,
        "cs_high_ns": 400.0,
    },
}


class SpiMode0Error(ValueError):
    """Raised when an SPI Mode 0 image cannot be prepared."""


def reverse8(value: int) -> int:
    """Return the eight-bit reversal of value."""
    if not 0 <= value <= 255:
        raise SpiMode0Error(f"byte out of range: {value}")
    result = 0
    for index in range(8):
        if value & (1 << index):
            result |= 1 << (7 - index)
    return result


def timing_for_sclk(sclk_hz: int) -> dict[str, float | int]:
    try:
        return dict(TIMING[int(sclk_hz)])
    except KeyError as exc:
        supported = ", ".join(str(freq) for freq in sorted(TIMING))
        raise SpiMode0Error(
            f"unsupported SCLK {sclk_hz} Hz; supported: {supported}"
        ) from exc


def _opcode(word: int) -> int:
    return (word >> 13) & 0x7


def _delay(word: int) -> int:
    return (word >> 8) & 0x1F


def _with_delay(word: int, delay: int) -> int:
    if not 0 <= delay <= 31:
        raise SpiMode0Error(f"delay out of range: {delay}")
    return (word & ~0x1F00) | (delay << 8)


def canonical_program() -> list[int]:
    """Assemble the canonical 2.5 MHz Mode 0 source."""
    return assemble(ASM_PATH.read_text())


def _check_delay_site(words: list[int], address: int, site: dict[str, int | str]) -> None:
    if not 0 <= address < len(words):
        raise SpiMode0Error(f"missing instruction at address {address}")
    word = words[address]
    if _opcode(word) != site["opcode"]:
        raise SpiMode0Error(
            f"address {address} is not {site['name']}: 0x{word:04x}"
        )
    if "pin" in site and (word & 0x1F) != site["pin"]:
        raise SpiMode0Error(
            f"address {address} is not {site['name']}: 0x{word:04x}"
        )
    if "set_pin" in site:
        op_a = (word >> 5) & 0x7
        op_b = word & 0x1F
        if op_a != 0b011 or (op_b >> 1) != site["set_pin"] or (op_b & 1) != site["value"]:
            raise SpiMode0Error(
                f"address {address} is not {site['name']}: 0x{word:04x}"
            )


def program_for_sclk(sclk_hz: int = 2_500_000) -> list[int]:
    """Return the 32-word Mode 0 program for a supported SCLK frequency."""
    timing = timing_for_sclk(sclk_hz)
    words = canonical_program()
    occupied = [word for word in words if word != 0]
    if len(words) != 32:
        raise SpiMode0Error("assembled image is not 32 words")
    if words[14:] != [0] * 18:
        raise SpiMode0Error("canonical program padding changed")
    for address, site in DELAY_SITES.items():
        _check_delay_site(words, address, site)

    selected = list(words)
    selected[5] = _with_delay(selected[5], int(timing["out_delay"]))
    selected[7] = _with_delay(selected[7], int(timing["in_delay"]))
    selected[10] = _with_delay(selected[10], int(timing["cs_hold_delay"]))
    selected[11] = _with_delay(selected[11], int(timing["cs_high_delay"]))

    if _delay(selected[5]) != timing["out_delay"]:
        raise SpiMode0Error("failed to select OUT delay")
    if _delay(selected[7]) != timing["in_delay"]:
        raise SpiMode0Error("failed to select IN delay")
    if _delay(selected[10]) != timing["cs_hold_delay"]:
        raise SpiMode0Error("failed to select CS hold delay")
    if _delay(selected[11]) != timing["cs_high_delay"]:
        raise SpiMode0Error("failed to select CS high delay")
    if occupied and selected[14:] != [0] * 18:
        raise SpiMode0Error("timing selection disturbed unused words")
    return selected


def load_image(sclk_hz: int = 2_500_000) -> bytes:
    """Return the 66-byte host image for a supported SCLK frequency."""
    return load_stream(program_for_sclk(sclk_hz), DIVIDER)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Emit a SPI Mode 0 host image or reverse one byte."
    )
    parser.add_argument(
        "--sclk",
        type=int,
        default=2_500_000,
        help="SCLK frequency in Hz: 2500000 or 1250000",
    )
    parser.add_argument("--reverse", type=lambda text: int(text, 0), help="reverse one byte")
    args = parser.parse_args()
    try:
        if args.reverse is not None:
            print(f"0x{reverse8(args.reverse):02x}")
            return 0
        print(load_image(args.sclk).hex(" "))
    except (OSError, SpiMode0Error, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
