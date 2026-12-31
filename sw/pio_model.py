#!/usr/bin/env python3
"""Assembler and tick-level model for the pin engine in docs/isa.md.

The model is checked against the same 8-N-1 frames the RTL bench sends.
The assembled UART program is checked against the reset image in src/pio_sm.sv.
"""

from __future__ import annotations

import argparse
import pathlib
import re
import struct
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASM_PATH = ROOT / "sw" / "uart_tx.asm"
RTL_PATH = ROOT / "src" / "pio_sm.sv"

DIRECTED = (0x00, 0xFF, 0x55, 0xAA, 0x01, 0x80, 0xA5)


def encode(op: int, delay: int, a: int, b: int) -> int:
    if not (0 <= op < 8 and 0 <= delay < 32 and 0 <= a < 8 and 0 <= b < 32):
        raise ValueError("instruction field out of range")
    return (op << 13) | (delay << 8) | (a << 5) | b


def assemble(text: str) -> list[int]:
    lines: list[tuple[str, str]] = []
    labels: dict[str, int] = {}
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.split(";", 1)[0].strip()
        if not line:
            continue
        context = f"line {number}: {raw.strip()}"
        if line.endswith(":"):
            label = line[:-1].strip()
            if not re.fullmatch(r"[A-Za-z_]\w*", label) or label in labels:
                raise ValueError(f"invalid or duplicate label at {context}")
            if len(lines) >= 32:
                raise ValueError(f"label outside memory at {context}")
            labels[label] = len(lines)
            continue
        lines.append((line, context))
    if not 1 <= len(lines) <= 32:
        raise ValueError(f"expected 1..32 instructions, got {len(lines)}")

    words = [0] * 32
    for addr, (line, raw) in enumerate(lines):
        words[addr] = assemble_line(line, labels, raw)
    return words


def field(token: str, raw: str) -> int:
    try:
        value = int(token, 0)
    except ValueError as exc:
        raise ValueError(f"unknown operand {token!r} at {raw}") from exc
    if not 0 <= value <= 31:
        raise ValueError(f"operand outside 0..31 at {raw}")
    return value


def pin_field(token: str, raw: str) -> int:
    value = field(token, raw)
    if value > 3:
        raise ValueError(f"pin outside 0..3 at {raw}")
    return value


def mask_field(token: str, raw: str) -> int:
    value = field(token, raw)
    if value > 15:
        raise ValueError(f"pin mask outside 0..15 at {raw}")
    return value


def assemble_line(line: str, labels: dict[str, int], raw: str) -> int:
    suffix = re.search(r"\s*\[([^\[\]]+)\]$", line)
    delay = 0
    if suffix:
        delay = field(suffix[1], raw)
        line = line[:suffix.start()]
    if line == "out":
        return encode(0b010, delay, 0, 0)
    pin_set = re.fullmatch(
        r"set\s+(pin|pindir)\s+([^,\s]+)\s*,\s*(\S+)", line
    )
    if pin_set:
        dest = 0b011 if pin_set[1] == "pin" else 0b100
        pin = pin_field(pin_set[2], raw)
        value = field(pin_set[3], raw)
        if value > 1:
            raise ValueError(f"pin value must be 0 or 1 at {raw}")
        return encode(0b001, delay, dest, (pin << 1) | value)
    assignment = re.fullmatch(r"set\s+(pins|pindirs|x)(?:\s*,\s*|\s+)(\S+)", line)
    if assignment and assignment[1] != "x":
        dest = 0 if assignment[1] == "pins" else 1
        return encode(0b001, delay, dest, mask_field(assignment[2], raw))
    incoming = re.fullmatch(r"in\s+pin\s+(\S+)", line)
    if incoming:
        return encode(0b100, delay, 0, pin_field(incoming[1], raw))
    if suffix:
        raise ValueError(f"delay requires a scheduling instruction at {raw}")
    if assignment:
        return encode(0b001, 0, 2, field(assignment[2], raw))
    if line == "pull":
        return encode(0b011, 0, 0, 0)
    if line == "push":
        return encode(0b101, 0, 0, 0)
    wait = re.fullmatch(r"wait\s+([01])\s+pin\s+(\S+)", line)
    if wait:
        return encode(0b110, 0, int(wait[1]), pin_field(wait[2], raw))
    pin_jump = re.fullmatch(r"jmp\s+pin\s+([^,\s]+)\s*,\s*(\S+)", line)
    if pin_jump:
        pin = pin_field(pin_jump[1], raw)
        target = pin_jump[2]
        addr = labels[target] if target in labels else field(target, raw)
        return encode(0b000, pin, 0b011, addr)
    branch = re.fullmatch(r"jmp\s+(?:(x--|x==0)(?:\s*,\s*|\s+))?(\S+)", line)
    if branch:
        cond = {None: 0, "x==0": 1, "x--": 2}[branch[1]]
        target = branch[2]
        addr = labels[target] if target in labels else field(target, raw)
        return encode(0b000, 0, cond, addr)
    raise ValueError(f"invalid instruction at {raw}")


def load_stream(program: list[int], divider: int) -> bytes:
    """Pack one full host image: divider then 32 words, low byte first."""
    if not 1 <= divider <= 65535:
        raise ValueError("divider must be in 1..65535")
    if len(program) != 32 or any(not 0 <= word <= 65535 for word in program):
        raise ValueError("expected 32 unsigned 16-bit words")
    return struct.pack("<33H", divider, *program)


def pin_bit(pin_in: int, index: int) -> int:
    if not 0 <= index <= 3:
        return 0
    return (pin_in >> index) & 1


class Machine:
    def __init__(self, program: list[int], divider: int = 434) -> None:
        self.mem = list(program)
        self.chain = 4 if divider >= 2 else 2
        self.pc = 0
        self.x = 0
        self.osr = 0
        self.isr = 0
        self.pins = 0b0001
        self.pindirs = 0
        self.hold = 0
        self.rx_data = 0
        self.rx_valid = False

    def tick(
        self,
        data: int | None,
        pin_in: int = 0,
        rx_read: bool = False,
    ) -> bool:
        """Advance one divider tick.

        data is the waiting pull byte, or None. pin_in is the sampled
        protocol input. rx_read consumes a pending push. Returns True
        when pull consumes data.
        """
        if rx_read:
            self.rx_valid = False
        if self.hold:
            self.hold -= 1
            return False
        took = False
        data_box = [data]

        def step(preview: bool) -> str:
            nonlocal took
            word = self.mem[self.pc]
            op = (word >> 13) & 7
            delay = (word >> 8) & 31
            opa = (word >> 5) & 7
            opb = word & 31
            tick_only = (
                op in (0b101, 0b110)
                or (op == 0b000 and opa == 0b011)
            )
            if preview and tick_only:
                return "block"
            if op == 0b000:
                if opa == 0b001:
                    self.pc = opb if self.x == 0 else (self.pc + 1) & 31
                elif opa == 0b010:
                    if self.x != 0:
                        self.x = (self.x - 1) & 0xFF
                        self.pc = opb
                    else:
                        self.pc = (self.pc + 1) & 31
                elif opa == 0b011:
                    self.pc = opb if pin_bit(pin_in, delay) else (self.pc + 1) & 31
                else:
                    self.pc = opb
                return "cont"
            if op == 0b001 and opa == 0b010:
                self.x = opb
                self.pc = (self.pc + 1) & 31
                return "cont"
            if op == 0b011:
                if data_box[0] is None:
                    return "stall"
                self.osr = data_box[0] & 0xFF
                took = True
                data_box[0] = None
                self.pc = (self.pc + 1) & 31
                return "cont"
            if op == 0b101:
                if self.rx_valid:
                    return "stall"
                self.rx_data = self.isr
                self.rx_valid = True
                self.pc = (self.pc + 1) & 31
                return "cont"
            if op == 0b110:
                if pin_bit(pin_in, opb) != (opa & 1):
                    return "stall"
                self.pc = (self.pc + 1) & 31
                return "cont"
            # Reserved opcode 111 and undefined SET destinations are instant
            # NOPs. They advance PC during preview, matching docs/isa.md.
            if op == 0b111 or (op == 0b001 and opa > 0b100):
                self.pc = (self.pc + 1) & 31
                return "cont"
            if preview:
                return "block"
            if op == 0b001 and opa == 0b000:
                self.pins = opb & 0xF
                self.pc = (self.pc + 1) & 31
                self.hold = delay
                return "sched"
            if op == 0b001 and opa == 0b001:
                self.pindirs = opb & 0xF
                self.pc = (self.pc + 1) & 31
                self.hold = delay
                return "sched"
            if op == 0b001 and opa == 0b011:
                pin = opb >> 1
                if pin <= 3:
                    if opb & 1:
                        self.pins |= 1 << pin
                    else:
                        self.pins &= ~(1 << pin)
                self.pins &= 0xF
                self.pc = (self.pc + 1) & 31
                self.hold = delay
                return "sched"
            if op == 0b001 and opa == 0b100:
                pin = opb >> 1
                if pin <= 3:
                    if opb & 1:
                        self.pindirs |= 1 << pin
                    else:
                        self.pindirs &= ~(1 << pin)
                self.pindirs &= 0xF
                self.pc = (self.pc + 1) & 31
                self.hold = delay
                return "sched"
            if op == 0b010:
                self.pins = (self.pins & 0b1110) | (self.osr & 1)
                self.osr = (self.osr >> 1) & 0xFF
                self.pc = (self.pc + 1) & 31
                self.hold = delay
                return "sched"
            if op == 0b100:
                self.isr = ((pin_bit(pin_in, opb) << 7) | (self.isr >> 1)) & 0xFF
                self.pc = (self.pc + 1) & 31
                self.hold = delay
                return "sched"
            self.pc = (self.pc + 1) & 31
            return "cont"

        if self.chain == 4:
            for _ in range(2):
                status = step(preview=True)
                if status != "cont":
                    break
        for _ in range(2):
            status = step(preview=False)
            if status != "cont":
                break
        return took


def frame_bits(byte: int) -> list[int]:
    return [0] + [((byte >> i) & 1) for i in range(8)] + [1]


def run_bytes(program: list[int], payload: list[int]) -> list[int]:
    machine = Machine(program)
    waiting = list(payload)
    bits: list[int] = []
    # One tick past the last stop bit is enough for a queued next start,
    # and shows the stall level when the queue is empty.
    limit = 10 * len(payload) + 4
    for _ in range(limit):
        data = waiting[0] if waiting else None
        took = machine.tick(data)
        if took:
            waiting.pop(0)
        bits.append(machine.pins & 1)
    start = next((i for i, bit in enumerate(bits) if bit == 0), None)
    if start is None:
        return bits
    return bits[start:]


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
    parser = argparse.ArgumentParser(description="Check the UART model or emit a host image.")
    parser.add_argument("--assemble", type=pathlib.Path, help="print 66 hexadecimal load bytes")
    parser.add_argument("--divider", type=int, help="clocks per tick (1..65535)")
    args = parser.parse_args()
    if args.assemble is not None or args.divider is not None:
        if args.assemble is None or args.divider is None:
            parser.error("provide --assemble and --divider together")
        try:
            print(load_stream(assemble(args.assemble.read_text()), args.divider).hex(" "))
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        return 0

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
