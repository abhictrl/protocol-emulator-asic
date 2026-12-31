"""Emit one drive/expected pair per clock for pio_trace_tb.sv."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sw"))
from pio_model import Machine, assemble, encode, load_stream  # noqa: E402


def raw_program(words):
    padded = list(words) + [0] * (32 - len(words))
    if len(padded) != 32:
        raise ValueError("raw program exceeds 32 words")
    return padded


def emit(machine, *, reset=False, write=None, run=False, data=None, ready=False,
         pin_in=0, rx_read=False):
    drive = (
        (int(not reset) << 25) | (int(run) << 24) | (int(write is not None) << 23)
        | ((write or 0) << 15) | (int(data is not None) << 14) | ((data or 0) << 6)
        | (int(rx_read) << 5) | (pin_in & 15)
    )
    expected = (
        (int(ready) << 51) | (machine.pc << 46) | (machine.x << 38)
        | (machine.osr << 30) | (machine.hold << 25)
        | ((machine.pindirs & 15) << 21) | ((machine.pins & 15) << 17)
        | (machine.isr << 9) | (machine.rx_data << 1) | int(machine.rx_valid)
    )
    print(f"{drive:07x} {expected:013x}")


def load_and_run(program, divider, inputs, pin_in=0):
    machine = Machine(program, divider)
    emit(machine, reset=True)
    stream = load_stream(program, divider or 1)
    if divider == 0:  # inject the invalid divider to test the RTL fallback
        stream = b"\x00\x00" + stream[2:]
    for value in stream:
        emit(machine, write=value)
    emit(machine, write=0xff)  # ignored after byte 66

    for i, data in enumerate(inputs):
        if i == 1:  # interrupt a preview; restarting needs a full divider
            for _ in range(divider - 1):
                emit(machine, run=True, data=0xaa, pin_in=pin_in)
            emit(machine)
        # A valid preview byte can disappear; a new one can arrive at the tick.
        for _ in range(divider - 1):
            emit(machine, run=True, data=0x55 if data is None else None, pin_in=pin_in)
        ready = machine.tick(data, pin_in=pin_in)
        emit(machine, run=True, data=data, ready=ready, pin_in=pin_in)


def trace(program, divider, inputs, pin_in=0):
    load_and_run(program, divider, inputs, pin_in=pin_in)


def trace_rx(divider=5, pin_high=0b0010):
    program = assemble("""
        wait 0 pin 1
        set x, 7
    loop:
        in pin 1
        jmp x--, loop
        push
        jmp 0
    """)
    machine = Machine(program, divider)
    emit(machine, reset=True)
    for value in load_stream(program, divider):
        emit(machine, write=value)

    pin = 0
    for tick_i in range(24):
        if tick_i == 2:
            pin = pin_high  # release the start wait
        if 4 <= tick_i < 12:
            pin = pin_high if tick_i % 2 == 0 else 0
        rx_read = tick_i == 20
        for _ in range(max(divider, 1) - 1):
            emit(machine, run=True, pin_in=pin, rx_read=rx_read)
        ready = machine.tick(None, pin_in=pin, rx_read=rx_read)
        emit(machine, run=True, ready=ready, pin_in=pin, rx_read=rx_read)


def h6_programs():
    legal = assemble("""
        set pindirs, 15
        set pins, 1
        set pin 1, 1
        set pin 2, 1
        set pin 3, 1
        set pins, 0
        out
        jmp 0
    """)
    # Raw encodings that the assembler rejects. Each invalid write still
    # carries a delay so a lost hold is visible in the committed trace.
    invalid = raw_program([
        encode(0b001, 0, 0b001, 15),          # set pindirs, 15
        encode(0b001, 0, 0b000, 0b0100),      # set pins, 4 so pin 0 is low
        encode(0b001, 2, 0b011, (4 << 1) | 1),  # set pin 4, 1 [2]
        encode(0b001, 0, 0b001, 0),           # set pindirs, 0 so dir 0 is low
        encode(0b001, 1, 0b100, (7 << 1) | 1),  # set pindir 7, 1 [1]
        encode(0b001, 0, 0b001, 15),          # restore pindirs, 15
        encode(0b001, 0, 0b000, 31),          # raw set pins, 31 -> 15
        encode(0b001, 0, 0b001, 16),          # raw set pindirs, 16 -> 0
        encode(0b100, 1, 0, 4),               # in pin 4 [1]
        encode(0b100, 0, 0, 31),              # in pin 31
        encode(0b000, 8, 0b011, 20),          # jmp pin 8, 20
        encode(0b000, 31, 0b011, 21),         # jmp pin 31, 21
        encode(0b110, 0, 0, 5),               # wait 0 pin 5
        encode(0b001, 0, 0b010, 31),          # set x, 31
        encode(0b000, 0, 0, 0),               # jmp 0
    ])
    wait1 = raw_program([
        encode(0b110, 0, 1, 9),               # wait 1 pin 9
        encode(0b001, 0, 0b000, 1),
        encode(0b000, 0, 0, 2),
    ])
    return legal, invalid, wait1


def main():
    # First pull speculates past set x; a stall must undo it. A second pull
    # in the same tick cannot consume the same byte again.
    pulls = assemble("pull\nset x, 7\npull\nout\njmp 0")
    # A stall at the second instruction must retain the first set x.
    branch = assemble("set x, 2\npull\njmp x--, 4\nset pins, 7\nout\njmp 0")
    cutoff = assemble("set x, 1\njmp 2\nset x, 3\njmp 4\nset pins, 14\njmp 0")
    delay = assemble("set pindirs, 8 [2]\npull\nout [31]\nset pins, 2\njmp 0")
    wrap = assemble("jmp 31\n" + "jmp 0\n" * 30 + "set pins, 7")
    pinsel = assemble("set pin 2, 1\nset pindir 3, 1\njmp pin 1, 0\nset pins, 1")
    legal, invalid, wait1 = h6_programs()
    # Instant NOPs must be previewable: reserved opcode 111 and SET dest 101/110/111.
    instant_nops = [
        raw_program([
            word0,
            encode(0b001, 0, 0b010, 1),  # set x, 1
            encode(0b001, 0, 0b000, 10),  # set pins, 10
            encode(0b000, 0, 0, 0),  # jmp 0
        ])
        for word0 in (0xE000, 0x20A0, 0x20C0, 0x20E0)
    ]
    for divider in (0, 1, 2, 5):
        for program in (pulls, branch, cutoff, delay, wrap, pinsel, legal):
            pin = 0b1111 if program is pinsel else 0
            trace(program, divider, [None, 0x81, 0x32, None, 0x45, 0xfe] * 8, pin_in=pin)
        load_and_run(invalid, divider, [None] * 16, pin_in=0b1111)
        load_and_run(wait1, divider, [None] * 8, pin_in=0b1111)
        for program in instant_nops:
            load_and_run(program, divider, [None] * 8)
    for divider in (1, 2, 5):
        trace_rx(divider, pin_high=0b1111)


if __name__ == "__main__":
    main()
