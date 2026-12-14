"""Emit one drive/expected pair per clock for pio_trace_tb.sv."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sw"))
from pio_model import Machine, assemble, load_stream  # noqa: E402


def emit(machine, *, reset=False, write=None, run=False, data=None, ready=False):
    drive = (
        (int(not reset) << 19) | (int(run) << 18) | (int(write is not None) << 17)
        | ((write or 0) << 9) | (int(data is not None) << 8) | (data or 0)
    )
    expected = (
        (int(ready) << 36) | (machine.pc << 31) | (machine.x << 23)
        | (machine.osr << 15) | (machine.hold << 10)
        | (machine.pindirs << 5) | machine.pins
    )
    print(f"{drive:05x} {expected:010x}")


def trace(program, divider, inputs):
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
                emit(machine, run=True, data=0xaa)
            emit(machine)
        # A valid preview byte can disappear; a new one can arrive at the tick.
        for _ in range(divider - 1):
            emit(machine, run=True, data=0x55 if data is None else None)
        ready = machine.tick(data)
        emit(machine, run=True, data=data, ready=ready)


def main():
    # First pull speculates past set x; a stall must undo it. A second pull
    # in the same tick cannot consume the same byte again.
    pulls = assemble("pull\nset x, 7\npull\nout\njmp 0")
    # A stall at the second instruction must retain the first set x.
    branch = assemble("set x, 2\npull\njmp x--, 4\nset pins, 7\nout\njmp 0")
    cutoff = assemble("set x, 1\njmp 2\nset x, 3\njmp 4\nset pins, 30\njmp 0")
    delay = assemble("set pindirs, 16 [2]\npull\nout [31]\nset pins, 2\njmp 0")
    wrap = assemble("jmp 31\n" + "jmp 0\n" * 30 + "set pins, 23")
    for divider in (0, 1, 2, 5):
        for program in (pulls, branch, cutoff, delay, wrap):
            trace(program, divider, [None, 0x81, 0x32, None, 0x45, 0xfe] * 8)


if __name__ == "__main__":
    main()
