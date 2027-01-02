#!/usr/bin/env python3
"""Bounded randomized differential traces for the standalone pin engine.

The Python Machine remains the tick-level architectural model. This harness
schedules clocks, reset, run and load strobes, and derives committing ticks
from the programmed divider plus reset/run history. It never reads RTL state.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sw"))
from pio_model import Machine, encode, load_stream  # noqa: E402

FAMILIES = (
    "branch",
    "sched",
    "tx",
    "rx",
    "mixed",
    "stall",
    "instant",
    "delay",
    "wrap",
    "rollback",
    "constrained",
)

X_BOUNDS = (0, 1, 31)
DELAY_BOUNDS = (0, 1, 2, 7, 15, 31)
ADDR_BOUNDS = (0, 31)
PIN_OK = (0, 1, 2, 3)
PIN_BAD = (4, 5, 8, 15, 31)
PIN_BAD_SET = (4, 5, 8, 15)
SMOKE = {"seeds": 5, "programs": 5, "ticks": 128}
EXTENDED = {"seeds": 100, "programs": 10, "ticks": 256}


def raw_program(words: list[int]) -> list[int]:
    if not 1 <= len(words) <= 32:
        raise ValueError(f"program length {len(words)} outside 1..32")
    return list(words) + [0] * (32 - len(words))


def jmp(cond: int, addr: int, pin: int = 0) -> int:
    delay = pin if cond == 0b011 else 0
    return encode(0b000, delay, cond, addr & 31)


def set_x(value: int) -> int:
    return encode(0b001, 0, 0b010, value & 31)


def set_pins(mask: int, delay: int = 0) -> int:
    return encode(0b001, delay, 0b000, mask & 31)


def set_pindirs(mask: int, delay: int = 0) -> int:
    return encode(0b001, delay, 0b001, mask & 31)


def set_pin(pin: int, value: int, delay: int = 0) -> int:
    return encode(0b001, delay, 0b011, ((pin & 31) << 1) | (value & 1))


def set_pindir(pin: int, value: int, delay: int = 0) -> int:
    return encode(0b001, delay, 0b100, ((pin & 31) << 1) | (value & 1))


def out(delay: int = 0) -> int:
    return encode(0b010, delay, 0, 0)


def inn(pin: int, delay: int = 0) -> int:
    return encode(0b100, delay, 0, pin & 31)


def pull() -> int:
    return encode(0b011, 0, 0, 0)


def push() -> int:
    return encode(0b101, 0, 0, 0)


def wait(polarity: int, pin: int) -> int:
    return encode(0b110, 0, polarity & 7, pin & 31)


def reserved_nop() -> int:
    return 0xE000


def set_nop(dest: int) -> int:
    return encode(0b001, 0, dest, 0)


def case_rng(seed: int, program_index: int, salt: int = 0) -> random.Random:
    return random.Random((seed * 1_000_003) ^ (program_index * 9176) ^ (salt * 13) ^ 0xC0FFEE)


def pick(rng: random.Random, values):
    return values[rng.randrange(len(values))]


def divider_class(divider: int) -> str:
    if divider == 0:
        return "0"
    if divider == 1:
        return "1"
    if divider == 2:
        return "2"
    if divider <= 8:
        return "small"
    if divider in (14, 28, 434):
        return "protocol"
    if divider >= 1024:
        return "large"
    return "intermediate"


def classify_word(word: int) -> str:
    op = (word >> 13) & 7
    opa = (word >> 5) & 7
    opb = word & 31
    delay = (word >> 8) & 31
    if op == 0b000:
        names = {0: "jmp", 1: "jmp_x0", 2: "jmp_xdec", 3: "jmp_pin"}
        return names.get(opa, "jmp_other")
    if op == 0b001:
        names = {
            0: "set_pins",
            1: "set_pindirs",
            2: "set_x",
            3: "set_pin",
            4: "set_pindir",
        }
        return names.get(opa, "set_nop")
    if op == 0b010:
        return "out"
    if op == 0b011:
        return "pull"
    if op == 0b100:
        return "in" if opb <= 3 else "in_invalid"
    if op == 0b101:
        return "push"
    if op == 0b110:
        return "wait1" if opa & 1 else "wait0"
    return "reserved_nop"


def observe_tick(machine: Machine, data, pin_in: int, rx_read: bool, cov: Counter) -> dict:
    """Passive committed-execution observer. Does not replace Machine.tick().

    The walk matches Machine.tick(): rx_read clears occupancy before any
    instruction, hold skips execution, preview records only committed instant
    steps, and pull/push/wait outcomes are counted once on the committing path.
    """
    pc = machine.pc
    x = machine.x
    hold = machine.hold
    rx_valid = machine.rx_valid
    chain = machine.chain
    mem = machine.mem
    preview_steps = 0
    tick_steps = 0
    data_box = [data]
    retired = bool(rx_read and rx_valid)
    result = {
        "retired": retired,
        "pull_success": 0,
        "pull_stall": 0,
        "push_empty": 0,
        "push_replace": 0,
        "push_stall": 0,
    }

    def pin_bit(index: int) -> int:
        if not 0 <= index <= 3:
            return 0
        return (pin_in >> index) & 1

    preview_pull_stall = False
    attempt_steps = 0
    complete_steps = 0

    def step(preview: bool, commit: bool) -> str:
        nonlocal pc, x, hold, rx_valid, preview_steps, tick_steps
        nonlocal preview_pull_stall, attempt_steps, complete_steps
        word = mem[pc]
        kind = classify_word(word)
        op = (word >> 13) & 7
        delay = (word >> 8) & 31
        opa = (word >> 5) & 7
        opb = word & 31
        tick_only = op in (0b101, 0b110) or (op == 0b000 and opa == 0b011)
        scheduling = (
            (op == 0b001 and opa in (0b000, 0b001, 0b011, 0b100))
            or op in (0b010, 0b100)
        )
        if preview and (tick_only or scheduling):
            return "block"
        preview_stall = preview and op == 0b011 and data_box[0] is None
        tick_stall = (not preview) and (
            (op == 0b011 and data_box[0] is None)
            or (op == 0b101 and rx_valid)
            or (op == 0b110 and pin_bit(opb) != (opa & 1))
        )
        if commit and not preview_stall and not tick_stall:
            cov[f"model_exec_{kind}"] += 1
            attempt_steps += 1
            if preview:
                preview_steps += 1
            else:
                tick_steps += 1
        if op == 0b000:
            if opa == 0b001:
                taken = x == 0
                if commit:
                    cov["model_branch_taken" if taken else "model_branch_not_taken"] += 1
                pc = opb if taken else (pc + 1) & 31
            elif opa == 0b010:
                taken = x != 0
                if commit:
                    cov["model_branch_taken" if taken else "model_branch_not_taken"] += 1
                if taken:
                    x = (x - 1) & 0xFF
                    pc = opb
                else:
                    pc = (pc + 1) & 31
            elif opa == 0b011:
                taken = bool(pin_bit(delay))
                if commit:
                    cov["model_branch_taken" if taken else "model_branch_not_taken"] += 1
                pc = opb if taken else (pc + 1) & 31
            else:
                if commit:
                    cov["model_branch_taken"] += 1
                    if pc == 31 and opb == 0:
                        cov["model_instr_seq_or_jump_to_zero"] += 1
                pc = opb
            if commit and pc == 0:
                cov["model_instr_land_pc0"] += 1
            if commit:
                complete_steps += 1
            return "cont"
        if op == 0b001 and opa == 0b010:
            x = opb
            pc = (pc + 1) & 31
            if commit and pc == 0:
                cov["model_instr_seq_wrap"] += 1
            if commit:
                complete_steps += 1
            return "cont"
        if op == 0b011:
            if data_box[0] is None:
                # Preview stall is retried on the tick; count the committed stall once.
                if preview:
                    preview_pull_stall = True
                elif commit:
                    cov["model_pull_stall"] += 1
                    result["pull_stall"] += 1
                    attempt_steps += 1
                    tick_steps += 1
                    if result["pull_success"]:
                        cov["model_pull_second_blocked"] += 1
                    elif preview_pull_stall:
                        cov["model_preview_rollback"] += 1
                    else:
                        cov["model_pull_stall_tick_only"] += 1
                return "stall"
            if commit:
                cov["model_pull_success"] += 1
                result["pull_success"] += 1
                complete_steps += 1
            data_box[0] = None
            pc = (pc + 1) & 31
            if commit and pc == 0:
                cov["model_instr_seq_wrap"] += 1
            return "cont"
        if op == 0b101:
            if rx_valid:
                if commit and not preview:
                    cov["model_push_stall"] += 1
                    result["push_stall"] += 1
                    attempt_steps += 1
                    tick_steps += 1
                return "stall"
            if commit:
                cov["model_push_success"] += 1
                complete_steps += 1
                if retired:
                    cov["model_push_replace"] += 1
                    result["push_replace"] += 1
                else:
                    cov["model_push_empty"] += 1
                    result["push_empty"] += 1
            rx_valid = True
            pc = (pc + 1) & 31
            if commit and pc == 0:
                cov["model_instr_seq_wrap"] += 1
            return "cont"
        if op == 0b110:
            if pin_bit(opb) != (opa & 1):
                if commit and not preview:
                    cov["model_wait_stall"] += 1
                    attempt_steps += 1
                    tick_steps += 1
                return "stall"
            if commit:
                cov["model_wait_success"] += 1
                complete_steps += 1
            pc = (pc + 1) & 31
            if commit and pc == 0:
                cov["model_instr_seq_wrap"] += 1
            return "cont"
        if op == 0b111 or (op == 0b001 and opa > 0b100):
            pc = (pc + 1) & 31
            if commit and pc == 0:
                cov["model_instr_seq_wrap"] += 1
            if commit:
                complete_steps += 1
            return "cont"
        pc = (pc + 1) & 31
        if commit:
            cov[f"model_delay_{delay if delay in (0, 1, 31) else 'mid'}"] += 1
            complete_steps += 1
            if pc == 0:
                cov["model_instr_seq_wrap"] += 1
        hold = delay
        return "sched"

    if rx_read:
        rx_valid = False
        if retired:
            cov["model_rx_retire"] += 1
    if hold:
        cov["model_hold_tick"] += 1
        return result

    if chain == 4:
        # Preview uses the same tick stimulus as Machine.tick(). Instant
        # preview steps that return "cont" remain committed.
        for _ in range(2):
            status = step(preview=True, commit=True)
            if status != "cont":
                break
    for _ in range(2):
        status = step(preview=False, commit=True)
        if status != "cont":
            break
    if chain == 2:
        cov["model_budget_div1"] += 1
        if attempt_steps >= 2:
            cov["model_budget_div1_attempt"] += 1
        if complete_steps >= 2:
            cov["model_budget_div1_complete"] += 1
    else:
        cov["model_budget_preview"] += 1
        if attempt_steps >= 4:
            cov["model_budget_preview_attempt"] += 1
        if complete_steps >= 4:
            cov["model_budget_preview_complete"] += 1
        if preview_steps == 0:
            cov["model_budget_preview_tickonly"] += 1
    result["attempt_steps"] = attempt_steps
    result["complete_steps"] = complete_steps
    return result


class TickClock:
    """Independent committing-tick predictor from divider, reset and run."""

    def __init__(self, divider: int) -> None:
        self.div_lim = 1 if divider == 0 else divider
        self.use_prep = False
        self.run_clocks = 0

    def reset(self) -> None:
        self.use_prep = False
        self.run_clocks = 0

    def predict(self, run: bool, rst_n: bool) -> bool:
        if not rst_n:
            self.reset()
            return False
        if not run:
            self.reset()
            return False
        is_tick = self.use_prep or self.div_lim == 1
        if is_tick:
            self.use_prep = False
            self.run_clocks = 0
        else:
            div_cnt = self.run_clocks
            self.run_clocks += 1
            self.use_prep = div_cnt == (self.div_lim - 2)
        return is_tick


def family_branch(rng: random.Random) -> list[int]:
    addr = pick(rng, ADDR_BOUNDS + (rng.randrange(32),))
    words = [
        set_x(pick(rng, X_BOUNDS)),
        jmp(0b001, addr),
        jmp(0b010, rng.randrange(32)),
        jmp(0b011, rng.randrange(32), pick(rng, PIN_OK)),
        jmp(0, rng.randrange(32)),
        set_pins(rng.randrange(16), pick(rng, DELAY_BOUNDS)),
        jmp(0, 0),
    ]
    return words[: rng.randint(4, 12)]


def family_sched(rng: random.Random) -> list[int]:
    words = [set_pindirs(15)]
    for _ in range(rng.randint(3, 8)):
        choice = rng.randrange(5)
        delay = pick(rng, DELAY_BOUNDS)
        if choice == 0:
            words.append(set_pins(rng.randrange(16), delay))
        elif choice == 1:
            words.append(set_pindirs(rng.randrange(16), delay))
        elif choice == 2:
            words.append(set_pin(pick(rng, PIN_OK), rng.randrange(2), delay))
        elif choice == 3:
            words.append(set_pindir(pick(rng, PIN_OK), rng.randrange(2), delay))
        else:
            words.append(out(delay))
    words.append(jmp(0, 0))
    return words


def family_tx(rng: random.Random) -> list[int]:
    return [
        set_pindirs(1),
        pull(),
        set_x(pick(rng, (1, 7, 31))),
        out(pick(rng, DELAY_BOUNDS)),
        jmp(0b010, 3),
        pull(),
        out(0),
        jmp(0, 1),
    ]


def family_rx(rng: random.Random) -> list[int]:
    pin = pick(rng, PIN_OK)
    return [
        wait(rng.randrange(2), pin),
        set_x(pick(rng, (0, 1, 7))),
        inn(pin, pick(rng, DELAY_BOUNDS)),
        jmp(0b010, 2),
        push(),
        jmp(0, 0),
    ]


def family_mixed(rng: random.Random) -> list[int]:
    return [
        set_pindirs(rng.randrange(16)),
        pull(),
        out(pick(rng, DELAY_BOUNDS)),
        inn(pick(rng, PIN_OK), 0),
        push(),
        jmp(0, 1),
    ]


def family_stall(rng: random.Random) -> list[int]:
    return [
        pull(),
        set_x(1),
        pull(),
        wait(1, pick(rng, PIN_OK)),
        push(),
        inn(pick(rng, PIN_OK)),
        push(),
        jmp(0, 0),
    ]


def family_instant(rng: random.Random) -> list[int]:
    words = []
    for _ in range(rng.randint(6, 16)):
        kind = rng.randrange(6)
        if kind == 0:
            words.append(jmp(0, min(len(words) + 1, 31)))
        elif kind == 1:
            words.append(set_x(pick(rng, X_BOUNDS)))
        elif kind == 2:
            words.append(reserved_nop())
        elif kind == 3:
            words.append(set_nop(pick(rng, (5, 6, 7))))
        elif kind == 4:
            words.append(jmp(0b001, rng.randrange(32)))
        else:
            words.append(pull())
    words.append(set_pins(rng.randrange(16)))
    words.append(jmp(0, 0))
    return words[:32]


def family_delay(rng: random.Random) -> list[int]:
    return [
        set_pindirs(15, pick(rng, DELAY_BOUNDS)),
        set_pins(pick(rng, (0, 1, 15)), pick(rng, DELAY_BOUNDS)),
        out(31),
        inn(pick(rng, PIN_OK), 1),
        set_pin(pick(rng, PIN_OK), 1, 0),
        jmp(0, 0),
    ]


def family_wrap(rng: random.Random) -> list[int]:
    # Keep PC=31 visible for one committed sample, then wrap to 0.
    words = [0] * 32
    words[0] = set_x(0)
    words[1] = jmp(0, 31)
    words[31] = jmp(0, 0)
    words[30] = jmp(0, 31)
    for i in range(2, 30):
        words[i] = reserved_nop()
    if rng.random() < 0.5:
        words[31] = set_pins(pick(rng, (1, 7, 15)), 0)
        words[0] = jmp(0, 31)
        words[1] = wait(1, 0)
    return words


def family_rollback(rng: random.Random) -> list[int]:
    return [
        pull(),
        set_x(pick(rng, X_BOUNDS)),
        jmp(0b010, 5),
        set_pins(7),
        jmp(0, 0),
        out(0),
        jmp(0, 0),
    ]


def family_constrained(rng: random.Random) -> list[int]:
    length = rng.randint(1, 32)
    words = []
    makers = (
        lambda: jmp(rng.randrange(4), rng.randrange(32), pick(rng, PIN_OK + PIN_BAD)),
        lambda: set_x(pick(rng, X_BOUNDS + (rng.randrange(32),))),
        lambda: set_pins(rng.randrange(32), pick(rng, DELAY_BOUNDS)),
        lambda: set_pindirs(rng.randrange(32), pick(rng, DELAY_BOUNDS)),
        lambda: set_pin(pick(rng, PIN_OK + PIN_BAD_SET), rng.randrange(2), pick(rng, DELAY_BOUNDS)),
        lambda: set_pindir(pick(rng, PIN_OK + PIN_BAD_SET), rng.randrange(2), pick(rng, DELAY_BOUNDS)),
        lambda: out(pick(rng, DELAY_BOUNDS)),
        lambda: inn(pick(rng, PIN_OK + PIN_BAD), pick(rng, DELAY_BOUNDS)),
        pull,
        push,
        lambda: wait(rng.randrange(2), pick(rng, PIN_OK + PIN_BAD)),
        reserved_nop,
        lambda: set_nop(pick(rng, (5, 6, 7))),
    )
    for _ in range(length):
        words.append(makers[rng.randrange(len(makers))]())
    if rng.random() < 0.7:
        words[-1] = jmp(0, 0)
    return words


GENERATORS = {
    "branch": family_branch,
    "sched": family_sched,
    "tx": family_tx,
    "rx": family_rx,
    "mixed": family_mixed,
    "stall": family_stall,
    "instant": family_instant,
    "delay": family_delay,
    "wrap": family_wrap,
    "rollback": family_rollback,
    "constrained": family_constrained,
}


def choose_divider(rng: random.Random, smoke: bool) -> int:
    roll = rng.random()
    if roll < 0.12:
        return 0
    if roll < 0.28:
        return 1
    if roll < 0.48:
        return 2
    if roll < 0.78:
        return rng.randint(3, 8)
    if roll < 0.90:
        return pick(rng, (14, 28))
    if smoke:
        return 16
    return pick(rng, (14, 28, 32))


def pack_drive(*, rst_n: bool, run: bool, write, din_valid: bool, din: int,
               rx_read: bool, pin_in: int) -> int:
    return (
        (int(rst_n) << 25)
        | (int(run) << 24)
        | (int(write is not None) << 23)
        | ((write or 0) << 15)
        | (int(din_valid) << 14)
        | ((din & 0xFF) << 6)
        | (int(rx_read) << 5)
        | (pin_in & 15)
    )


def pack_expected(machine: Machine, ready: bool) -> int:
    return (
        (int(ready) << 51)
        | (machine.pc << 46)
        | (machine.x << 38)
        | (machine.osr << 30)
        | (machine.hold << 25)
        | ((machine.pindirs & 15) << 21)
        | ((machine.pins & 15) << 17)
        | (machine.isr << 9)
        | (machine.rx_data << 1)
        | int(machine.rx_valid)
    )


def reset_machine() -> Machine:
    machine = Machine([0] * 32, divider=1)
    return machine


class TraceWriter:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lines: list[str] = []
        self.clock = 0

    def emit(self, drive: int, expected: int, events: int) -> None:
        self.lines.append(f"{drive:07x} {expected:013x} {events:x}")
        self.clock += 1

    def write(self) -> None:
        self.path.write_text("\n".join(self.lines) + "\n")


def load_image(writer: TraceWriter, machine: Machine, program: list[int], divider: int,
               cov: Counter) -> None:
    stream = load_stream(program, divider or 1)
    if divider == 0:
        stream = b"\x00\x00" + stream[2:]
    for index, value in enumerate(stream, 1):
        load_complete = index == 66
        writer.emit(
            pack_drive(rst_n=True, run=False, write=value, din_valid=False, din=0,
                       rx_read=False, pin_in=0),
            pack_expected(machine, False),
            1 << 2 if load_complete else 0,
        )
    cov["rtl_load_complete_expected"] += 1


def stimulus_for_tick(rng: random.Random, family: str, tick_i: int, preview: bool,
                      held: dict) -> dict:
    pin_in = held.get("pin_in", rng.randrange(16))
    if rng.random() < 0.35:
        pin_in = rng.randrange(16)
    # Bias RX families toward releasing waits and sampling a changing pin.
    if family in ("rx", "mixed", "stall", "dedicated_rx") and rng.random() < 0.55:
        pin_in = rng.choice((0b0000, 0b0001, 0b0010, 0b1111, pin_in))
    data = held.get("data")
    valid = held.get("valid", False)
    pattern = held.get("pattern")
    if pattern is None and rng.random() < 0.30:
        pattern = pick(rng, (
            "preview_only",
            "tick_only",
            "preview_differs",
            "stable",
            "absent",
        ))
        held["pattern"] = pattern
        held["preview_byte"] = rng.randrange(256)
        held["tick_byte"] = rng.randrange(256)
        held["pattern_left"] = rng.randint(2, 6)
    if pattern and held.get("pattern_left", 0) > 0:
        if pattern == "preview_only":
            valid = preview
            data = held["preview_byte"]
        elif pattern == "tick_only":
            valid = not preview
            data = held["tick_byte"]
        elif pattern == "preview_differs":
            valid = True
            data = held["preview_byte"] if preview else held["tick_byte"]
        elif pattern == "absent":
            valid = False
            data = 0
        else:
            valid = True
            data = held.get("tick_byte", rng.randrange(256))
        if not preview:
            held["pattern_left"] = held.get("pattern_left", 1) - 1
            if held["pattern_left"] <= 0:
                held["pattern"] = None
    else:
        # Keep TX-oriented families supplied often enough to retire pulls,
        # while still leaving empty-pull stalls reachable.
        supply = 0.80 if family in ("tx", "mixed", "stall", "dedicated_tx") else 0.55
        if rng.random() < supply:
            valid = True
            data = rng.randrange(256) if data is None or rng.random() < 0.4 else data
        else:
            valid = False
            data = 0 if data is None else data
    rx_read = False
    if family in ("rx", "mixed", "stall", "dedicated_rx") or rng.random() < 0.2:
        rx_read = rng.random() < 0.45
    if tick_i > 0 and rng.random() < 0.08:
        rx_read = True
    held["pin_in"] = pin_in
    held["data"] = data
    held["valid"] = valid
    return {
        "pin_in": pin_in,
        "din_valid": valid,
        "din": data or 0,
        "rx_read": rx_read,
        "data_arg": data if valid else None,
    }


def run_program(writer: TraceWriter, *, seed: int, program_index: int, family: str,
                program: list[int], divider: int, tick_budget: int, cov: Counter,
                allow_reset: bool, allow_pause: bool = True,
                max_clocks: int | None = None) -> dict:
    rng = case_rng(seed, program_index, salt=2)
    machine = reset_machine()
    clock = TickClock(divider)
    start = writer.clock
    writer.emit(
        pack_drive(rst_n=False, run=False, write=None, din_valid=False, din=0,
                   rx_read=False, pin_in=0),
        pack_expected(machine, False),
        0,
    )
    writer.emit(
        pack_drive(rst_n=True, run=False, write=None, din_valid=False, din=0,
                   rx_read=False, pin_in=0),
        pack_expected(machine, False),
        0,
    )
    load_image(writer, machine, program, divider, cov)
    machine = Machine(program, divider)
    held: dict = {}
    ticks_done = 0
    pause_left = 0
    reset_done = False
    if max_clocks is None:
        max_clocks = tick_budget * max(divider, 1) * 3 + 512
    clocks_here = 0
    epoch = {
        "push": 0,
        "retire": 0,
        "discard": 0,
        "occupied": False,
    }
    cov["programs_executed"] += 1
    cov["rx_epochs"] += 1
    cov[f"family_{family}"] += 1
    cov[f"divider_{divider_class(divider)}"] += 1
    for word in program:
        cov[f"generated_{classify_word(word)}"] += 1

    while ticks_done < tick_budget and clocks_here < max_clocks:
        clocks_here += 1
        if allow_reset and not reset_done and ticks_done == max(2, tick_budget // 3) and rng.random() < 0.35:
            cov["reset_reload"] += 1
            reset_done = True
            if epoch["occupied"]:
                epoch["discard"] += 1
                cov["rx_discard_reset"] += 1
                epoch["occupied"] = False
            close_rx_epoch(epoch, cov, remain=0)
            epoch = {"push": 0, "retire": 0, "discard": 0, "occupied": False}
            cov["rx_epochs"] += 1
            if getattr(machine, "_prev_pc", 0) == 31:
                cov["model_reset_pc_clear_from_31"] += 1
            machine = reset_machine()
            clock.reset()
            for _ in range(2):
                writer.emit(
                    pack_drive(rst_n=False, run=False, write=None, din_valid=False, din=0,
                               rx_read=False, pin_in=0),
                    pack_expected(machine, False),
                    0,
                )
            writer.emit(
                pack_drive(rst_n=True, run=False, write=None, din_valid=False, din=0,
                           rx_read=False, pin_in=0),
                pack_expected(machine, False),
                0,
            )
            load_image(writer, machine, program, divider, cov)
            machine = Machine(program, divider)
            held = {}
            continue

        run = True
        if pause_left:
            run = False
            pause_left -= 1
            if pause_left == 0:
                cov["run_restart"] += 1
        elif allow_pause and ticks_done > 0 and (
            clock.use_prep or (1 if divider == 0 else divider) == 1
        ) and rng.random() < 0.08:
            # Pause on a clock that would otherwise commit, then restart.
            run = False
            pause_left = rng.randint(1, 3) - 1
            cov["run_pause"] += 1
            cov["pause_before_tick"] += 1
            if pause_left == 0:
                cov["run_restart"] += 1

        preview = (not clock.use_prep) and (1 if divider == 0 else divider) > 1 and run
        stim = stimulus_for_tick(rng, family, ticks_done, preview=preview and run, held=held)
        is_tick = clock.predict(run, True)
        ready = False
        consume = False
        accept = False
        if is_tick:
            observed = observe_tick(machine, stim["data_arg"], stim["pin_in"], stim["rx_read"], cov)
            rx_before = bool(machine.rx_valid)
            rx_data_before = machine.rx_data
            ready = machine.tick(stim["data_arg"], pin_in=stim["pin_in"], rx_read=stim["rx_read"])
            consume = ready
            accept = bool(stim["rx_read"] and rx_before)
            if ready:
                cov["model_pull_consume"] += 1
            if observed["pull_success"] != int(ready):
                raise RuntimeError(
                    f"observer pull mismatch seed={seed} program={program_index} "
                    f"tick={ticks_done} observer={observed['pull_success']} machine={int(ready)}"
                )
            if accept:
                cov["model_rx_accept"] += 1
                epoch["retire"] += 1
            retired = accept
            pushed = bool(machine.rx_valid and (not rx_before or retired))
            observer_push = observed["push_empty"] + observed["push_replace"]
            if observer_push != int(pushed):
                raise RuntimeError(
                    f"observer push mismatch seed={seed} program={program_index} "
                    f"tick={ticks_done} observer={observer_push} occupancy={int(pushed)}"
                )
            if pushed:
                epoch["push"] += 1
                cov["model_rx_push"] += 1
                if retired:
                    cov["model_rx_replace"] += 1
                    if machine.rx_data == rx_data_before:
                        cov["model_rx_replace_identical"] += 1
                else:
                    cov["model_rx_push_empty"] += 1
            epoch["occupied"] = bool(machine.rx_valid)
            ticks_done += 1
            cov["model_ticks"] += 1
            if getattr(machine, "_prev_pc", 0) == 31 and machine.pc == 0:
                cov["model_sampled_pc_wrap"] += 1
            machine._prev_pc = machine.pc
        events = (int(consume) << 0) | (int(accept) << 1) | (1 << 2)
        writer.emit(
            pack_drive(rst_n=True, run=run, write=None, din_valid=stim["din_valid"],
                       din=stim["din"], rx_read=stim["rx_read"], pin_in=stim["pin_in"]),
            pack_expected(machine, ready),
            events,
        )
    remain = 1 if epoch["occupied"] else 0
    if remain:
        cov["rx_remain_end"] += 1
    close_rx_epoch(epoch, cov, remain=remain, seed=seed, program_index=program_index)
    if ticks_done != tick_budget:
        raise RuntimeError(
            f"incomplete tick budget seed={seed} program={program_index} "
            f"family={family} divider={divider} ticks={ticks_done} budget={tick_budget}"
        )
    return {
        "seed": seed,
        "program_index": program_index,
        "family": family,
        "divider": divider,
        "ticks": ticks_done,
        "tick_budget": tick_budget,
        "allow_reset": allow_reset,
        "allow_pause": allow_pause,
        "start_clock": start + 1,
        "end_clock": writer.clock,
        "image": [f"{word:04x}" for word in program],
    }


def close_rx_epoch(epoch: dict, cov: Counter, remain: int, seed: int = -1,
                  program_index: int = -1) -> None:
    total = epoch["retire"] + epoch["discard"] + remain
    if epoch["push"] == total:
        cov["rx_epoch_conserved"] += 1
    else:
        cov["rx_epoch_mismatch"] += 1
        raise RuntimeError(
            f"RX epoch conservation mismatch seed={seed} program={program_index} "
            f"pushes={epoch['push']} retire={epoch['retire']} "
            f"discard={epoch['discard']} remain={remain}"
        )


def dedicated_cases(writer: TraceWriter, cov: Counter) -> list[dict]:
    cases = []
    programs = [
        ("delay", family_delay(random.Random(7)), 0, 8),
        ("tx", family_tx(random.Random(8)), 434, 4),
        ("wrap", family_wrap(random.Random(9)), 65535, 2),
        ("rx", family_rx(random.Random(10)), 1, 16),
    ]
    for index, (family, words, divider, ticks) in enumerate(programs):
        program = raw_program(words if len(words) <= 32 else words[:32])
        meta = run_program(
            writer,
            seed=0,
            program_index=1000 + index,
            family=f"dedicated_{family}",
            program=program,
            divider=divider,
            tick_budget=ticks,
                cov=cov,
            allow_reset=False,
            allow_pause=False,
        )
        meta["dedicated"] = True
        meta["dedicated_index"] = index
        meta["mode"] = "dedicated"
        cases.append(meta)
        cov["dedicated_cases"] += 1
    return cases


def dedicated_case(index: int) -> tuple[str, list[int], int, int]:
    programs = [
        ("delay", family_delay(random.Random(7)), 0, 8),
        ("tx", family_tx(random.Random(8)), 434, 4),
        ("wrap", family_wrap(random.Random(9)), 65535, 2),
        ("rx", family_rx(random.Random(10)), 1, 16),
    ]
    if not 0 <= index < len(programs):
        raise ValueError(f"dedicated index {index} outside 0..3")
    return programs[index]


def generate_replay(*, mode: str, seed: int | None, program_index: int | None,
                    ticks: int | None, dedicated_index: int | None, out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    writer = TraceWriter(out_dir / "trace.txt")
    cov: Counter = Counter()
    if dedicated_index is not None:
        family, words, divider, tick_budget = dedicated_case(dedicated_index)
        program = raw_program(words if len(words) <= 32 else words[:32])
        meta = run_program(
            writer,
            seed=0,
            program_index=1000 + dedicated_index,
            family=f"dedicated_{family}",
            program=program,
            divider=divider,
            tick_budget=tick_budget,
            cov=cov,
            allow_reset=False,
            allow_pause=False,
        )
        meta["dedicated"] = True
        meta["dedicated_index"] = dedicated_index
        meta["mode"] = "dedicated"
        cases = [meta]
    else:
        if seed is None or program_index is None:
            raise ValueError("replay requires --seed and --program, or --dedicated")
        smoke = mode == "smoke"
        tick_budget = ticks if ticks is not None else (SMOKE["ticks"] if smoke else EXTENDED["ticks"])
        rng = case_rng(seed, program_index)
        family = FAMILIES[(seed + program_index) % len(FAMILIES)]
        words = GENERATORS[family](rng)
        if rng.random() < 0.25:
            extra = rng.randint(0, max(0, 32 - len(words)))
            for _ in range(extra):
                words.append(reserved_nop() if rng.random() < 0.5 else jmp(0, 0))
        program = raw_program(words[:32] if words else [jmp(0, 0)])
        divider = choose_divider(rng, smoke=smoke)
        meta = run_program(
            writer,
            seed=seed,
            program_index=program_index,
            family=family,
            program=program,
            divider=divider,
            tick_budget=tick_budget,
            cov=cov,
            allow_reset=True,
        )
        meta["dedicated"] = False
        meta["mode"] = mode
        meta["smoke_dividers"] = smoke
        cases = [meta]
    writer.write()
    summary = {
        "clocks": writer.clock,
        "cases": cases,
        "coverage": dict(sorted(cov.items())),
        "trace": str(out_dir / "trace.txt"),
        "mode": mode,
    }
    (out_dir / "meta.json").write_text(json.dumps(summary, indent=2) + "\n")
    (out_dir / "coverage.json").write_text(json.dumps(summary["coverage"], indent=2) + "\n")
    return summary


def generate_suite(*, seeds: int, programs: int, ticks: int, out_dir: Path,
                   seed_only: int | None = None, program_only: int | None = None,
                   smoke: bool = False, dedicated: bool = True, mode: str = "smoke") -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    writer = TraceWriter(out_dir / "trace.txt")
    cov: Counter = Counter()
    cases = []
    seed_list = [seed_only] if seed_only is not None else list(range(1, seeds + 1))
    for seed in seed_list:
        cov["seeds"] += 1
        prog_list = [program_only] if program_only is not None else list(range(programs))
        for program_index in prog_list:
            rng = case_rng(seed, program_index)
            family = FAMILIES[(seed + program_index) % len(FAMILIES)]
            words = GENERATORS[family](rng)
            if rng.random() < 0.25:
                extra = rng.randint(0, max(0, 32 - len(words)))
                for _ in range(extra):
                    words.append(reserved_nop() if rng.random() < 0.5 else jmp(0, 0))
            program = raw_program(words[:32] if words else [jmp(0, 0)])
            divider = choose_divider(rng, smoke=smoke)
            cov["programs_generated"] += 1
            meta = run_program(
                writer,
                seed=seed,
                program_index=program_index,
                family=family,
                program=program,
                divider=divider,
                tick_budget=ticks,
                cov=cov,
                allow_reset=True,
            )
            meta["dedicated"] = False
            meta["mode"] = mode
            meta["smoke_dividers"] = smoke
            cases.append(meta)
    if dedicated and seed_only is None and program_only is None:
        cases.extend(dedicated_cases(writer, cov))
    writer.write()
    summary = {
        "clocks": writer.clock,
        "cases": cases,
        "coverage": dict(sorted(cov.items())),
        "trace": str(out_dir / "trace.txt"),
        "mode": mode,
        "smoke_dividers": smoke,
        "tick_budget": ticks,
    }
    (out_dir / "meta.json").write_text(json.dumps(summary, indent=2) + "\n")
    (out_dir / "coverage.json").write_text(json.dumps(summary["coverage"], indent=2) + "\n")
    return summary


def find_case(meta: dict, clock: int) -> dict | None:
    for case in meta["cases"]:
        if case["start_clock"] <= clock <= case["end_clock"]:
            return case
    return None


def write_failure_report(out_dir: Path, fail_path: Path) -> None:
    meta = json.loads((out_dir / "meta.json").read_text())
    text = fail_path.read_text().strip()
    report = {"raw": text}
    clock = None
    for token in text.replace(",", " ").split():
        if token.startswith("clock="):
            clock = int(token.split("=", 1)[1])
    case = find_case(meta, clock) if clock is not None else None
    if case:
        report.update(case)
        if case.get("dedicated"):
            report["replay"] = (
                f"python3 -B tb/pio_rand.py --dedicated {case['dedicated_index']} "
                f"--out obj_dir/pio_rand_replay && "
                f"make sim-rand-replay DEDICATED={case['dedicated_index']}"
            )
        else:
            mode = case.get("mode", meta.get("mode", "smoke"))
            budget = case.get("tick_budget", case["ticks"])
            report["replay"] = (
                f"python3 -B tb/pio_rand.py --mode {mode} --seed {case['seed']} "
                f"--program {case['program_index']} --ticks {budget} "
                f"--out obj_dir/pio_rand_replay && "
                f"make sim-rand-replay MODE={mode} SEED={case['seed']} "
                f"PROGRAM={case['program_index']} TICKS={budget}"
            )
    (out_dir / "reproducer.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


def self_check() -> None:
    """Focused observer and conservation checks for the accounting defects."""
    cov = Counter()
    machine = Machine(raw_program([pull(), set_x(1)]), 2)
    observe_tick(machine, None, 0, False, cov)
    if cov["model_pull_stall"] != 1 or cov.get("model_exec_pull", 0) != 0:
        raise SystemExit(f"preview pull stall counted incorrectly: {dict(cov)}")
    if machine.tick(None):
        raise SystemExit("empty pull unexpectedly consumed")

    cov = Counter()
    machine = Machine(raw_program([push(), pull()]), 1)
    machine.rx_valid = True
    machine.rx_data = 0x55
    machine.isr = 0x55
    observed = observe_tick(machine, 0x22, 0, True, cov)
    took = machine.tick(0x22, rx_read=True)
    if not took or cov["model_pull_success"] != 1 or cov["model_push_replace"] != 1:
        raise SystemExit(f"same-tick retire/replace/pull missed: {dict(cov)} observed={observed}")
    if cov["model_rx_retire"] != 1:
        raise SystemExit("retirement was not counted")

    cov = Counter()
    machine = Machine(raw_program([push()]), 1)
    machine.rx_valid = True
    machine.rx_data = 0xA5
    machine.isr = 0xA5
    observe_tick(machine, None, 0, True, cov)
    machine.tick(None, rx_read=True)
    if cov["model_push_replace"] != 1 or machine.rx_data != 0xA5:
        raise SystemExit("identical replacement was not classified")

    cov = Counter()
    machine = Machine(raw_program([jmp(0, 0)]), 1)
    machine.pc = 31
    observe_tick(machine, None, 0, False, cov)
    machine.tick(None)
    if machine.pc != 0:
        raise SystemExit("pc 31 jump to 0 failed")

    cov = Counter()
    machine = Machine(raw_program([set_pins(7), jmp(0, 0)]), 2)
    observe_tick(machine, None, 0, False, cov)
    if cov["model_exec_set_pins"] != 1:
        raise SystemExit(f"preview counted blocked set pins: {dict(cov)}")
    machine.tick(None)
    if machine.pins != 7:
        raise SystemExit("set pins 7 did not commit")

    cov = Counter()
    machine = Machine(raw_program([pull()]), 2)
    observe_tick(machine, None, 0, False, cov)
    if cov["model_preview_rollback"] != 1 or cov.get("model_pull_stall_tick_only", 0):
        raise SystemExit(f"failed preview pull not classified as rollback: {dict(cov)}")

    cov = Counter()
    machine = Machine(raw_program([wait(1, 0), pull()]), 2)
    observe_tick(machine, None, 0b0001, False, cov)
    if cov.get("model_preview_rollback", 0) or cov["model_pull_stall_tick_only"] != 1:
        raise SystemExit(f"tick-only pull stall misclassified: {dict(cov)}")

    cov = Counter()
    machine = Machine(raw_program([pull(), pull()]), 2)
    observe_tick(machine, 0x11, 0, False, cov)
    if cov.get("model_preview_rollback", 0) or cov["model_pull_second_blocked"] != 1:
        raise SystemExit(f"second pull stall misclassified: {dict(cov)}")

    cov = Counter()
    machine = Machine(raw_program([set_x(1), pull()]), 1)
    observe_tick(machine, None, 0, False, cov)
    if cov["model_budget_div1_attempt"] != 1 or cov.get("model_budget_div1_complete", 0):
        raise SystemExit(f"div1 stall budget misclassified: {dict(cov)}")

    cov = Counter()
    machine = Machine(raw_program([set_x(1), set_x(2), set_x(3), pull()]), 2)
    observe_tick(machine, None, 0, False, cov)
    if cov["model_budget_preview_attempt"] != 1 or cov.get("model_budget_preview_complete", 0):
        raise SystemExit(f"div2 stall budget misclassified: {dict(cov)}")

    try:
        close_rx_epoch({"push": 1, "retire": 0, "discard": 0}, Counter(), remain=0, seed=9, program_index=9)
    except RuntimeError:
        pass
    else:
        raise SystemExit("RX conservation mismatch was not rejected")

    writer = TraceWriter(Path("/tmp/h7_rand_self_check_trace.txt"))
    try:
        run_program(
            writer,
            seed=1,
            program_index=0,
            family="sched",
            program=raw_program([set_pins(1), jmp(0, 0)]),
            divider=1,
            tick_budget=8,
            cov=Counter(),
            allow_reset=False,
            allow_pause=False,
            max_clocks=2,
        )
    except RuntimeError as exc:
        if "incomplete tick budget" not in str(exc):
            raise
    else:
        raise SystemExit("incomplete tick budget was not rejected")

    print("self-check passed")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("smoke", "extended", "custom"), default="smoke")
    parser.add_argument("--seeds", type=int)
    parser.add_argument("--programs", type=int)
    parser.add_argument("--ticks", type=int)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--program", type=int)
    parser.add_argument("--out", type=Path, default=Path("obj_dir/pio_rand"))
    parser.add_argument("--fail", type=Path)
    parser.add_argument("--no-dedicated", action="store_true")
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--dedicated", type=int)
    args = parser.parse_args()
    if args.self_check:
        self_check()
        return 0
    if args.fail:
        write_failure_report(args.out, args.fail)
        return 0
    if args.dedicated is not None or (args.seed is not None and args.program is not None):
        mode = args.mode if args.mode in ("smoke", "extended") else "smoke"
        summary = generate_replay(
            mode=mode,
            seed=args.seed,
            program_index=args.program,
            ticks=args.ticks,
            dedicated_index=args.dedicated,
            out_dir=args.out,
        )
        print(f"generated {len(summary['cases'])} programs, {summary['clocks']} clocks")
        print(f"trace {summary['trace']}")
        return 0
    budget = SMOKE if args.mode == "smoke" else EXTENDED if args.mode == "extended" else SMOKE
    seeds = args.seeds or budget["seeds"]
    programs = args.programs or budget["programs"]
    ticks = args.ticks or budget["ticks"]
    summary = generate_suite(
        seeds=seeds,
        programs=programs,
        ticks=ticks,
        out_dir=args.out,
        seed_only=args.seed,
        program_only=args.program,
        smoke=args.mode != "extended",
        dedicated=not args.no_dedicated and args.mode in ("smoke", "extended"),
        mode=args.mode,
    )
    print(f"generated {len(summary['cases'])} programs, {summary['clocks']} clocks")
    print(f"trace {summary['trace']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
