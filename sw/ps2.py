#!/usr/bin/env python3
"""Host-side PS/2 device-to-host receiver helpers.

This module does not change assembler or engine semantics. The firmware
configuration is fixed at divider 250. The host supplies no runtime TX
bytes. Each valid device frame publishes one original payload byte.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

from pio_model import assemble, load_stream

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASM_PATH = ROOT / "sw" / "ps2_rx.asm"

SYS_CLK_HZ = 50_000_000
DIVIDER = 250
TICK_NS = 5_000.0
TICK_US = 5.0
IMAGE_BYTES = 66
PROGRAM_WORDS = 32

PIN_DATA = 0
PIN_CLK = 1
UIO_DATA = 2
UIO_CLK = 3
PROTOCOL_PINS = {
    PIN_DATA: "DATA input",
    PIN_CLK: "CLK input and open-drain inhibition",
    2: "released",
    3: "released",
}

# Reset initializes pins to 0001 and directions to 0. Pin 1 therefore
# resets to 0. The firmware never writes pin values, so enabling pin 1
# output drives CLK LOW and releasing that output lets CLK rise.
RESET_PINS = 0b0001
RESET_PINDIRS = 0
PIN1_RESET_VALUE = 0
INHIBIT_DELAY = 31
INHIBIT_TICKS = 32


class Ps2Error(ValueError):
    """Raised when a PS/2 image cannot be prepared."""


def canonical_source() -> str:
    """Return the canonical PS/2 receive assembly source."""
    return ASM_PATH.read_text()


def canonical_program() -> list[int]:
    """Assemble the canonical 32-word PS/2 receive program."""
    words = assemble(canonical_source())
    if len(words) != PROGRAM_WORDS:
        raise Ps2Error("assembled image is not 32 words")
    return words


def load_image() -> bytes:
    """Return the 66-byte host image at the fixed divider 250."""
    image = load_stream(canonical_program(), DIVIDER)
    if len(image) != IMAGE_BYTES:
        raise Ps2Error(f"host image length {len(image)} is not 66")
    return image


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Emit the PS/2 device-to-host receiver host image."
    )
    parser.parse_args()
    try:
        print(load_image().hex(" "))
    except (OSError, Ps2Error, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
