#!/usr/bin/env python3
"""Host-side I2C write-controller helpers.

This module does not change assembler or engine semantics. Logical I2C
bytes are MSB first. The pin engine shifts LSB first, so software reverses
each eight-bit host byte before TX.

Canonical delays in sw/i2c_write.asm are the 100 kHz schedule. Frequency
selection rewrites only verified delay fields.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

from pio_model import assemble, load_stream

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASM_PATH = ROOT / "sw" / "i2c_write.asm"

SYS_CLK_HZ = 50_000_000
SUPPORTED_SCL = (100_000, 400_000)
IDLE_PINDIRS = 0b1001
PROTOCOL_PINS = {
    0: "auxiliary shifted-data output",
    1: "SDA open-drain",
    2: "SCL open-drain",
    3: "auxiliary address/data phase indicator",
}

# Canonical 100 kHz delay sites. JMP PIN fields are pin indexes, not delays.
DELAY_SITES = {
    4: {"opcode": 0b001, "set_pindir": 1, "value": 1, "name": "set pindir 1, 1"},
    5: {"opcode": 0b001, "set_pindir": 2, "value": 1, "name": "set pindir 2, 1"},
    8: {"opcode": 0b001, "set_pindir": 1, "value": 1, "name": "set pindir 1, 1"},
    10: {"opcode": 0b001, "set_pindir": 1, "value": 0, "name": "set pindir 1, 0"},
    11: {"opcode": 0b001, "set_pindir": 2, "value": 0, "name": "set pindir 2, 0"},
    12: {"opcode": 0b001, "set_pindir": 2, "value": 1, "name": "set pindir 2, 1"},
    14: {"opcode": 0b001, "set_pindir": 1, "value": 0, "name": "set pindir 1, 0"},
    15: {"opcode": 0b001, "set_pindir": 2, "value": 0, "name": "set pindir 2, 0"},
    19: {"opcode": 0b001, "set_pindir": 2, "value": 1, "name": "set pindir 2, 1"},
    24: {"opcode": 0b001, "set_pindir": 2, "value": 1, "name": "set pindir 2, 1"},
    25: {"opcode": 0b001, "set_pindir": 1, "value": 1, "name": "set pindir 1, 1"},
    26: {"opcode": 0b001, "set_pindir": 2, "value": 0, "name": "set pindir 2, 0"},
    27: {"opcode": 0b001, "set_pindir": 1, "value": 0, "name": "set pindir 1, 0"},
}

TIMING = {
    100_000: {
        "scl_hz": 100_000,
        "divider": 10,
        "tick_ns": 200.0,
        "low_ticks": 25,
        "high_ticks": 25,
        "period_ticks": 50,
        "sda_hold_ticks": 4,
        "delays": {
            4: 21,
            5: 2,
            8: 20,
            10: 20,
            11: 24,
            12: 2,
            14: 21,
            15: 23,
            19: 1,
            24: 1,
            25: 22,
            26: 25,
            27: 28,
        },
    },
    400_000: {
        "scl_hz": 400_000,
        "divider": 5,
        "tick_ns": 100.0,
        "low_ticks": 15,
        "high_ticks": 10,
        "period_ticks": 25,
        "sda_hold_ticks": 4,
        "delays": {
            4: 7,
            5: 2,
            8: 10,
            10: 10,
            11: 9,
            12: 2,
            14: 11,
            15: 8,
            19: 1,
            24: 1,
            25: 12,
            26: 9,
            27: 18,
        },
    },
}

STATUS_ACK_ACK = 0b00
STATUS_RESERVED = 0b01
STATUS_DATA_NACK = 0b10
STATUS_ADDR_NACK = 0b11
STATUS_NAMES = {
    STATUS_ACK_ACK: "address ACK, data ACK",
    STATUS_RESERVED: "reserved/unexpected",
    STATUS_DATA_NACK: "address ACK, data NACK",
    STATUS_ADDR_NACK: "address NACK",
}


class I2cError(ValueError):
    """Raised when an I2C image or transaction cannot be prepared."""


def reverse8(value: int) -> int:
    """Return the eight-bit reversal of value."""
    if not 0 <= value <= 255:
        raise I2cError(f"byte out of range: {value}")
    result = 0
    for index in range(8):
        if value & (1 << index):
            result |= 1 << (7 - index)
    return result


def validate_address(address: int) -> int:
    """Return a structurally valid seven-bit address."""
    if not isinstance(address, int) or isinstance(address, bool):
        raise I2cError(f"address must be an integer: {address!r}")
    if not 0 <= address <= 0x7F:
        raise I2cError(f"address out of seven-bit range: {address}")
    return address


def is_reserved_address(address: int) -> bool:
    """True for I2C reserved seven-bit addresses 0000xxx and 1111xxx."""
    address = validate_address(address)
    return address <= 0x07 or address >= 0x78


def validate_payload(payload: int) -> int:
    if not isinstance(payload, int) or isinstance(payload, bool):
        raise I2cError(f"payload must be an integer: {payload!r}")
    if not 0 <= payload <= 0xFF:
        raise I2cError(f"payload out of range: {payload}")
    return payload


def encode_write(address: int, payload: int) -> tuple[int, int]:
    """Return the two raw host TX bytes for one write transaction."""
    address = validate_address(address)
    payload = validate_payload(payload)
    return reverse8((address << 1) | 0), reverse8(payload)


def decode_status(rx_data: int) -> dict[str, int | str]:
    """Decode the upper two status bits. Lower six bits are ignored."""
    if not 0 <= rx_data <= 255:
        raise I2cError(f"status byte out of range: {rx_data}")
    code = (rx_data >> 6) & 0b11
    return {
        "raw": rx_data,
        "code": code,
        "name": STATUS_NAMES[code],
        "address_ack": code in (STATUS_ACK_ACK, STATUS_DATA_NACK),
        "data_ack": code == STATUS_ACK_ACK,
        "address_nack": code == STATUS_ADDR_NACK,
    }


def timing_for_scl(scl_hz: int) -> dict[str, float | int | dict[int, int]]:
    try:
        timing = TIMING[int(scl_hz)]
    except KeyError as exc:
        supported = ", ".join(str(freq) for freq in SUPPORTED_SCL)
        raise I2cError(f"unsupported SCL {scl_hz} Hz; supported: {supported}") from exc
    selected = dict(timing)
    selected["delays"] = dict(timing["delays"])
    return selected


def _opcode(word: int) -> int:
    return (word >> 13) & 0x7


def _delay(word: int) -> int:
    return (word >> 8) & 0x1F


def _with_delay(word: int, delay: int) -> int:
    if not 0 <= delay <= 31:
        raise I2cError(f"delay out of range: {delay}")
    return (word & ~0x1F00) | (delay << 8)


def _check_delay_site(words: list[int], address: int, site: dict[str, int | str]) -> None:
    if not 0 <= address < len(words):
        raise I2cError(f"missing instruction at address {address}")
    word = words[address]
    if _opcode(word) != site["opcode"]:
        raise I2cError(f"address {address} is not {site['name']}: 0x{word:04x}")
    op_a = (word >> 5) & 0x7
    op_b = word & 0x1F
    if (
        op_a != 0b100
        or (op_b >> 1) != site["set_pindir"]
        or (op_b & 1) != site["value"]
    ):
        raise I2cError(f"address {address} is not {site['name']}: 0x{word:04x}")


def canonical_program() -> list[int]:
    words = assemble(ASM_PATH.read_text())
    if len(words) != 32:
        raise I2cError("assembled image is not 32 words")
    return words


def program_for(scl_hz: int = 100_000) -> list[int]:
    """Return the 32-word I2C write program for a supported SCL frequency."""
    timing = timing_for_scl(scl_hz)
    divider = int(timing["divider"])
    if not 1 <= divider <= 65535:
        raise I2cError(f"divider out of range: {divider}")
    words = canonical_program()
    delays = timing["delays"]
    if set(delays) != set(DELAY_SITES):
        raise I2cError("timing table does not match the verified delay sites")
    for address, site in DELAY_SITES.items():
        _check_delay_site(words, address, site)
    selected = list(words)
    for address, delay in delays.items():
        selected[address] = _with_delay(selected[address], int(delay))
        if _delay(selected[address]) != delay:
            raise I2cError(f"failed to select delay at address {address}")
        if (selected[address] & ~0x1F00) != (words[address] & ~0x1F00):
            raise I2cError(f"timing selection disturbed non-delay fields at {address}")
    for address, (before, after) in enumerate(zip(words, selected)):
        if address not in DELAY_SITES and before != after:
            raise I2cError(f"timing selection disturbed address {address}")
    return selected


def load_image(scl_hz: int = 100_000) -> bytes:
    """Return the 66-byte host image for a supported SCL frequency."""
    timing = timing_for_scl(scl_hz)
    image = load_stream(program_for(scl_hz), int(timing["divider"]))
    if len(image) != 66:
        raise I2cError(f"host image length {len(image)} is not 66")
    return image


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Emit an I2C write-controller host image or encode one transaction."
    )
    parser.add_argument(
        "--scl",
        type=int,
        default=100_000,
        help="SCL frequency in Hz: 100000 or 400000",
    )
    parser.add_argument("--address", type=lambda text: int(text, 0), help="seven-bit address")
    parser.add_argument("--payload", type=lambda text: int(text, 0), help="write payload byte")
    parser.add_argument("--status", type=lambda text: int(text, 0), help="decode one RX status byte")
    args = parser.parse_args()
    try:
        if args.status is not None:
            decoded = decode_status(args.status)
            print(f"0x{decoded['raw']:02x} {decoded['name']}")
            return 0
        if args.address is not None or args.payload is not None:
            if args.address is None or args.payload is None:
                parser.error("provide --address and --payload together")
            raw_addr, raw_payload = encode_write(args.address, args.payload)
            reserved = " reserved" if is_reserved_address(args.address) else ""
            print(
                f"address 0x{args.address:02x}{reserved} "
                f"raw 0x{raw_addr:02x} 0x{raw_payload:02x}"
            )
            return 0
        print(load_image(args.scl).hex(" "))
    except (OSError, I2cError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
