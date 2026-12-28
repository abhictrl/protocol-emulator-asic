#!/usr/bin/env python3
"""Host-side SPI controller helpers for Modes 0 through 3.

This module does not change assembler or engine semantics. Logical SPI
bytes are MSB first. The pin engine shifts LSB first, so software reverses
each eight-bit payload before TX and after RX.

Two scheduling families are used:
- CPHA=0: Mode 0 canonical source, Mode 2 by SCLK polarity rewrite
- CPHA=1: Mode 1 canonical source, Mode 3 by SCLK polarity rewrite
"""

from __future__ import annotations

import argparse
import pathlib
import sys

from pio_model import assemble, load_stream

ROOT = pathlib.Path(__file__).resolve().parents[1]
CPHA0_ASM = ROOT / "sw" / "spi_mode0.asm"
CPHA1_ASM = ROOT / "sw" / "spi_cpha1.asm"

DIVIDER = 2
SYS_CLK_HZ = 50_000_000
TICK_NS = 40.0
PROTOCOL_OE = 0b0111
RUNNING_UIO_OE = 0x5E
SUPPORTED_MODES = (0, 1, 2, 3)
SUPPORTED_SCLK = (2_500_000, 1_250_000)

MODE_TABLE = {
    0: {"cpol": 0, "cpha": 0, "family": "cpha0"},
    1: {"cpol": 0, "cpha": 1, "family": "cpha1"},
    2: {"cpol": 1, "cpha": 0, "family": "cpha0"},
    3: {"cpol": 1, "cpha": 1, "family": "cpha1"},
}

# Canonical CPHA=0 / Mode 0 delay sites. Frequency selection rewrites only these.
CPHA0_DELAY_SITES = {
    5: {"opcode": 0b010, "name": "out"},
    7: {"opcode": 0b100, "pin": 3, "name": "in pin 3"},
    10: {"opcode": 0b001, "set_pin": 2, "value": 0, "name": "set pin 2, 0"},
    11: {"opcode": 0b001, "set_pin": 2, "value": 1, "name": "set pin 2, 1"},
}

# Canonical CPHA=1 / Mode 1 delay sites.
CPHA1_DELAY_SITES = {
    4: {"opcode": 0b001, "set_pin": 2, "value": 0, "name": "set pin 2, 0"},
    6: {"opcode": 0b010, "name": "out"},
    8: {"opcode": 0b100, "pin": 3, "name": "in pin 3"},
    10: {"opcode": 0b001, "set_pin": 2, "value": 1, "name": "set pin 2, 1"},
}

CPHA0_POLARITY_SITES = {
    0: {"kind": "pins", "cpol0": 4, "cpol1": 6},
    6: {"kind": "sclk", "cpol0": 1, "cpol1": 0, "name": "leading SCLK"},
    8: {"kind": "sclk", "cpol0": 0, "cpol1": 1, "name": "trailing SCLK"},
}

CPHA1_POLARITY_SITES = {
    0: {"kind": "pins", "cpol0": 4, "cpol1": 6},
    5: {"kind": "sclk", "cpol0": 1, "cpol1": 0, "name": "leading SCLK"},
    7: {"kind": "sclk", "cpol0": 0, "cpol1": 1, "name": "trailing SCLK"},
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
        "cs_setup_delay": 4,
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
        "cs_setup_delay": 9,
        "cs_setup_ns": 400.0,
        "high_ns": 400.0,
        "low_ns": 400.0,
        "mosi_setup_ns": 360.0,
        "final_hold_ns": 400.0,
        "cs_high_ns": 400.0,
    },
}


class SpiError(ValueError):
    """Raised when an SPI image cannot be prepared."""


def reverse8(value: int) -> int:
    """Return the eight-bit reversal of value."""
    if not 0 <= value <= 255:
        raise SpiError(f"byte out of range: {value}")
    result = 0
    for index in range(8):
        if value & (1 << index):
            result |= 1 << (7 - index)
    return result


def mode_info(mode: int) -> dict[str, int | str]:
    try:
        return dict(MODE_TABLE[int(mode)])
    except KeyError as exc:
        raise SpiError(f"unsupported SPI mode {mode}; supported: 0, 1, 2, 3") from exc


def timing_for_sclk(sclk_hz: int) -> dict[str, float | int]:
    try:
        return dict(TIMING[int(sclk_hz)])
    except KeyError as exc:
        supported = ", ".join(str(freq) for freq in SUPPORTED_SCLK)
        raise SpiError(
            f"unsupported SCLK {sclk_hz} Hz; supported: {supported}"
        ) from exc


def idle_pins(mode: int) -> int:
    info = mode_info(mode)
    return 0b0100 | (int(info["cpol"]) << 1)


def _opcode(word: int) -> int:
    return (word >> 13) & 0x7


def _delay(word: int) -> int:
    return (word >> 8) & 0x1F


def _with_delay(word: int, delay: int) -> int:
    if not 0 <= delay <= 31:
        raise SpiError(f"delay out of range: {delay}")
    return (word & ~0x1F00) | (delay << 8)


def _check_delay_site(words: list[int], address: int, site: dict[str, int | str]) -> None:
    if not 0 <= address < len(words):
        raise SpiError(f"missing instruction at address {address}")
    word = words[address]
    if _opcode(word) != site["opcode"]:
        raise SpiError(f"address {address} is not {site['name']}: 0x{word:04x}")
    if "pin" in site and (word & 0x1F) != site["pin"]:
        raise SpiError(f"address {address} is not {site['name']}: 0x{word:04x}")
    if "set_pin" in site:
        op_a = (word >> 5) & 0x7
        op_b = word & 0x1F
        if op_a != 0b011 or (op_b >> 1) != site["set_pin"] or (op_b & 1) != site["value"]:
            raise SpiError(f"address {address} is not {site['name']}: 0x{word:04x}")


def _check_sclk_site(words: list[int], address: int, expected_value: int, name: str) -> None:
    word = words[address]
    op_a = (word >> 5) & 0x7
    op_b = word & 0x1F
    if _opcode(word) != 0b001 or op_a != 0b011 or (op_b >> 1) != 1 or (op_b & 1) != expected_value:
        raise SpiError(f"address {address} is not {name}: 0x{word:04x}")


def _set_sclk_value(word: int, value: int) -> int:
    return (word & ~0x1) | (value & 1)


def canonical_program(mode: int = 0) -> list[int]:
    info = mode_info(mode)
    path = CPHA0_ASM if info["family"] == "cpha0" else CPHA1_ASM
    return assemble(path.read_text())


def program_for(mode: int = 0, sclk_hz: int = 2_500_000) -> list[int]:
    """Return the 32-word SPI program for a supported mode and frequency."""
    info = mode_info(mode)
    timing = timing_for_sclk(sclk_hz)
    words = canonical_program(mode)
    if len(words) != 32:
        raise SpiError("assembled image is not 32 words")

    if info["family"] == "cpha0":
        occupied = 14
        delay_sites = CPHA0_DELAY_SITES
        polarity_sites = CPHA0_POLARITY_SITES
        delay_map = {
            5: int(timing["out_delay"]),
            7: int(timing["in_delay"]),
            10: int(timing["cs_hold_delay"]),
            11: int(timing["cs_high_delay"]),
        }
    else:
        occupied = 13
        delay_sites = CPHA1_DELAY_SITES
        polarity_sites = CPHA1_POLARITY_SITES
        delay_map = {
            4: int(timing["cs_setup_delay"]),
            6: int(timing["out_delay"]),
            8: int(timing["in_delay"]),
            10: int(timing["cs_high_delay"]),
        }

    if words[occupied:] != [0] * (32 - occupied):
        raise SpiError("canonical program padding changed")
    for address, site in delay_sites.items():
        _check_delay_site(words, address, site)
    for address, site in polarity_sites.items():
        if site["kind"] == "pins":
            if words[address] & 0xF != site["cpol0"] or _opcode(words[address]) != 0b001:
                raise SpiError(f"address {address} is not the idle pin write")
        else:
            _check_sclk_site(words, address, int(site["cpol0"]), str(site["name"]))

    selected = list(words)
    cpol = int(info["cpol"])
    for address, site in polarity_sites.items():
        if site["kind"] == "pins":
            selected[address] = (selected[address] & ~0xF) | int(site[f"cpol{cpol}"])
        else:
            selected[address] = _set_sclk_value(selected[address], int(site[f"cpol{cpol}"]))
    for address, delay in delay_map.items():
        selected[address] = _with_delay(selected[address], delay)
        if _delay(selected[address]) != delay:
            raise SpiError(f"failed to select delay at address {address}")
    if selected[occupied:] != [0] * (32 - occupied):
        raise SpiError("timing selection disturbed unused words")
    return selected


def load_image(mode: int = 0, sclk_hz: int = 2_500_000) -> bytes:
    """Return the 66-byte host image for a supported mode and frequency."""
    return load_stream(program_for(mode, sclk_hz), DIVIDER)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Emit a SPI Modes 0-3 host image or reverse one byte."
    )
    parser.add_argument("--mode", type=int, default=0, help="SPI mode: 0, 1, 2 or 3")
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
        print(load_image(args.mode, args.sclk).hex(" "))
    except (OSError, SpiError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
