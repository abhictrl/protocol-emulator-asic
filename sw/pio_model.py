#!/usr/bin/env python3
"""Assembler and tick-level model for the pin engine in docs/isa.md.

The model is checked against the same 8-N-1 frames the RTL bench sends.
The assembled UART program is checked against the reset image in src/pio_sm.sv.
"""

from __future__ import annotations

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASM_PATH = ROOT / "sw" / "uart_tx.asm"
RTL_PATH = ROOT / "src" / "pio_sm.sv"

DIRECTED = (0x00, 0xFF, 0x55, 0xAA, 0x01, 0x80, 0xA5)


def encode(op: int, delay: int, a: int, b: int) -> int:
    return ((op & 7) << 13) | ((delay & 31) << 8) | ((a & 7) << 5) | (b & 31)


def assemble(text: str) -> list[int]:
    lines: list[tuple[str, str]] = []
    labels: dict[str, int] = {}
    for raw in text.splitlines():
        line = raw.split(";", 1)[0].strip()
        if not line:
            continue
        if line.endswith(":"):
            labels[line[:-1].strip()] = len(lines)
            continue
        lines.append((line, raw))
    if len(lines) > 32:
        raise SystemExit(f"program is {len(lines)} instructions; the memory holds 32")

    words = [0] * 32
    for addr, (line, raw) in enumerate(lines):
        words[addr] = assemble_line(line, labels, raw)
    return words


def resolve(token: str, labels: dict[str, int], raw: str) -> int:
    if token in labels:
        return labels[token]
    try:
        return int(token, 0)
    except ValueError as exc:
        raise SystemExit(f"unknown target {token!r} in {raw}") from exc


def assemble_line(line: str, labels: dict[str, int], raw: str) -> int:
    parts = [p.strip() for p in line.replace(",", " ").split()]
    op = parts[0]
    if op == "pull":
        return encode(0b011, 0, 0, 0)
    if op == "out":
        return encode(0b010, 0, 0, 0)
    if op == "set":
        dest = {"pins": 0, "pindirs": 1, "x": 2}[parts[1]]
        imm = int(parts[2], 0)
        if not 0 <= imm <= 31:
            raise SystemExit(f"immediate out of range in {raw}")
        return encode(0b001, 0, dest, imm)
    if op == "jmp":
        if parts[1] == "x--":
            return encode(0b000, 0, 0b010, resolve(parts[2], labels, raw))
        if parts[1] == "x==0":
            return encode(0b000, 0, 0b001, resolve(parts[2], labels, raw))
        return encode(0b000, 0, 0b000, resolve(parts[1], labels, raw))
    raise SystemExit(f"unknown instruction {raw}")


class Machine:
    def __init__(self, program: list[int], divider: int = 434) -> None:
        self.mem = list(program)
        self.chain = 4 if divider >= 2 else 2
        self.pc = 0
        self.x = 0
        self.osr = 0
        self.pins = 0b00001
        self.pindirs = 0
        self.hold = 0

    def tick(self, data: int | None) -> bool:
        """Advance one divider tick. data is the waiting byte, or None.

        Returns True when pull consumes data.
        """
        if self.hold:
            self.hold -= 1
            return False
        took = False
        for _ in range(self.chain):
            word = self.mem[self.pc]
            op = (word >> 13) & 7
            delay = (word >> 8) & 31
            opa = (word >> 5) & 7
            opb = word & 31
            if op == 0b000:
                if opa == 0b001:
                    self.pc = opb if self.x == 0 else (self.pc + 1) & 31
                elif opa == 0b010:
                    if self.x != 0:
                        self.x = (self.x - 1) & 0xFF
                        self.pc = opb
                    else:
                        self.pc = (self.pc + 1) & 31
                else:
                    self.pc = opb
            elif op == 0b001 and opa == 0b010:
                self.x = opb
                self.pc = (self.pc + 1) & 31
            elif op == 0b011:
                if data is None:
                    return took
                self.osr = data & 0xFF
                took = True
                data = None
                self.pc = (self.pc + 1) & 31
            elif op == 0b001 and opa == 0b000:
                self.pins = opb
                self.pc = (self.pc + 1) & 31
                self.hold = delay
                return took
            elif op == 0b001 and opa == 0b001:
                self.pindirs = opb
                self.pc = (self.pc + 1) & 31
                self.hold = delay
                return took
            elif op == 0b010:
                self.pins = (self.pins & 0b11110) | (self.osr & 1)
                self.osr = (self.osr >> 1) & 0xFF
                self.pc = (self.pc + 1) & 31
                self.hold = delay
                return took
            else:
                self.pc = (self.pc + 1) & 31
        return took


def frame_bits(byte: int) -> list[int]:
    return [0] + [((byte >> i) & 1) for i in range(8)] + [1]


def run_bytes(program: list[int], payload: list[int]) -> list[int]:
    machine = Machine(program)
    waiting = list(payload)
    bits: list[int] = []
    # One tick past the last stop bit is enough for a queued next start,
    # and shows the stall level when the queue is empty.
    limit = 10 * len(payload) + 2
    for _ in range(limit):
        data = waiting[0] if waiting else None
        took = machine.tick(data)
        if took:
            waiting.pop(0)
        bits.append(machine.pins & 1)
    return bits


def rtl_image() -> list[int]:
    text = RTL_PATH.read_text()
    found = {
        int(idx): int(value, 16)
        for idx, value in re.findall(
            r"imem\[(\d+)\]\s*<=\s*16'h([0-9a-fA-F]+)\s*;", text
        )
    }
    words = [0] * 32
    for idx, value in found.items():
        words[idx] = value
    return words


def main() -> int:
    program = assemble(ASM_PATH.read_text())
    image = rtl_image()
    if program != image:
        for addr, (asm, rtl) in enumerate(zip(program, image)):
            if asm != rtl:
                print(f"word {addr}: assembler {asm:04x} rtl {rtl:04x}")
        print("assembler output does not match the pio_sm reset image")
        return 1

    for byte in DIRECTED:
        got = run_bytes(program, [byte])
        expect = frame_bits(byte)
        if got[:10] != expect:
            print(f"0x{byte:02x}: got {got[:10]} expected {expect}")
            return 1
        if got[10] != 1:
            print(f"0x{byte:02x}: line did not stay high after the stop bit")
            return 1

    back = run_bytes(program, [0x12, 0x34, 0x56])
    expect = frame_bits(0x12) + frame_bits(0x34) + frame_bits(0x56)
    if back[:30] != expect:
        print("back-to-back frames diverged")
        print(back[:30])
        print(expect)
        return 1

    print("model checked 7 directed bytes and 3 back-to-back frames")
    print("assembler matches the pio_sm reset image")
    return 0


if __name__ == "__main__":
    sys.exit(main())
