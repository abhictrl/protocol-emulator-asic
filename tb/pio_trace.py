"""Emit one drive/expected pair per clock for pio_trace_tb.sv."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sw"))
from pio_model import Machine, assemble, load_stream  # noqa: E402


def emit(machine, *, reset=False, write=None, run=False, data=None, ready=False,
         pin_in=0, rx_read=False):
    drive = (
        (int(not reset) << 25) | (int(run) << 24) | (int(write is not None) << 23)
        | ((write or 0) << 15) | (int(data is not None) << 14) | ((data or 0) << 6)
        | (int(rx_read) << 5) | (pin_in & 31)
    )
    expected = (
        (int(ready) << 53) | (machine.pc << 48) | (machine.x << 40)
        | (machine.osr << 32) | (machine.hold << 27)
        | (machine.pindirs << 22) | (machine.pins << 17)
        | (machine.isr << 9) | (machine.rx_data << 1) | int(machine.rx_valid)
    )
    print(f"{drive:07x} {expected:014x}")


def trace(program, divider, inputs, pin_in=0):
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


def trace_rx(divider=5):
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
            pin = 0b00010  # release the start wait
        if 4 <= tick_i < 12:
            pin = 0b00010 if tick_i % 2 == 0 else 0
        rx_read = tick_i == 20
        for _ in range(divider - 1):
            emit(machine, run=True, pin_in=pin, rx_read=rx_read)
        ready = machine.tick(None, pin_in=pin, rx_read=rx_read)
        emit(machine, run=True, ready=ready, pin_in=pin, rx_read=rx_read)


def main():
    # First pull speculates past set x; a stall must undo it. A second pull
    # in the same tick cannot consume the same byte again.
    pulls = assemble("pull\nset x, 7\npull\nout\njmp 0")
    # A stall at the second instruction must retain the first set x.
    branch = assemble("set x, 2\npull\njmp x--, 4\nset pins, 7\nout\njmp 0")
    cutoff = assemble("set x, 1\njmp 2\nset x, 3\njmp 4\nset pins, 30\njmp 0")
    delay = assemble("set pindirs, 16 [2]\npull\nout [31]\nset pins, 2\njmp 0")
    wrap = assemble("jmp 31\n" + "jmp 0\n" * 30 + "set pins, 23")
    pinsel = assemble("set pin 2, 1\nset pindir 3, 1\njmp pin 1, 0\nset pins, 1")
    for divider in (0, 1, 2, 5):
        for program in (pulls, branch, cutoff, delay, wrap, pinsel):
            trace(program, divider, [None, 0x81, 0x32, None, 0x45, 0xfe] * 8)
    trace_rx()


if __name__ == "__main__":
    main()
