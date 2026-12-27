# SPDX-FileCopyrightText: © 2026 Abhishek Rana
# SPDX-License-Identifier: Apache-2.0

"""Deferred shell tests for runtime RX handshake.

These tests preserve the pre-H3B UART transmit and receive-readback
intent. UART transmit is now covered by the default H5 regression.
These tests still use the pre-redesign pin-input protocol and are not
part of the H5 four-phase RX regression. Current RX handshake coverage
lives in test/test.py and test/host_interface/test_rx.py.

Standalone engine coverage remains in tb/pio_sm_tb.sv and
tb/pio_trace_tb.sv.
"""

import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sw"))
from pio_model import ASM_PATH, assemble, load_stream  # noqa: E402

CLKS_PER_BIT = 434
BITS_PER_FRM = 10


async def write_byte(dut, value: int) -> None:
    dut.ui_in.value = value
    dut.uio_in.value = 0x01
    await FallingEdge(dut.clk)
    dut.uio_in.value = 0x00
    await FallingEdge(dut.clk)


async def load_program(dut, source, divider) -> None:
    for value in load_stream(assemble(source), divider):
        await write_byte(dut, value)


async def check_frame(dut, byte: int) -> None:
    exp_frame = (1 << 9) | (byte << 1) | 0
    for bit_i in range(BITS_PER_FRM):
        exp_bit = (exp_frame >> bit_i) & 1
        for c in range(CLKS_PER_BIT):
            if bit_i != 0 or c != 0:
                await FallingEdge(dut.clk)
            tx = int(dut.uo_out.value) & 1
            assert tx == exp_bit, (
                f"frame 0x{byte:02x} bit {bit_i} clk {c}: expected {exp_bit}, got {tx}"
            )
            assert int(dut.uio_oe.value) == 0x04
            assert (int(dut.uio_out.value) >> 2) & 1 == exp_bit
            assert int(dut.uio_oe.value) & 0x83 == 0
            assert int(dut.uio_out.value) & 0x83 == 0


async def send(dut, byte: int) -> None:
    dut.ui_in.value = byte
    dut.uio_in.value = 0x03
    for _ in range(6 * CLKS_PER_BIT):
        await FallingEdge(dut.clk)
        if int(dut.uo_out.value) & 1 == 0:
            break
    else:
        raise AssertionError(f"start bit missing for 0x{byte:02x}")
    dut.uio_in.value = 0x02
    await check_frame(dut, byte)


async def reset(dut):
    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)

    assert int(dut.uo_out.value) & 1 == 1


@cocotb.test()
async def test_uart_program(dut):
    """Load the UART program through the host port and check one frame."""
    await reset(dut)
    await load_program(dut, ASM_PATH.read_text(), CLKS_PER_BIT)
    await send(dut, 0xA5)
    await FallingEdge(dut.clk)
    assert int(dut.uo_out.value) & 1 == 1


@cocotb.test()
async def test_pin_input_and_readback(dut):
    """Sample a protocol pin, push the byte, and require a host read strobe."""
    await reset(dut)
    source = "set x, 7\nloop:\nin pin 1\njmp x--, loop\npush\njmp 4\n"
    await load_program(dut, source, 5)
    dut.uio_in.value = 0x08
    await ClockCycles(dut.clk, 4)
    dut.uio_in.value = 0x0A
    for _ in range(200):
        await FallingEdge(dut.clk)
        if int(dut.uo_out.value) == 0xFF:
            break
    else:
        raise AssertionError("push did not present the received byte")
    assert int(dut.uio_oe.value) & 0x83 == 0
    dut.uio_in.value = 0x8A
    await ClockCycles(dut.clk, 12)
    dut.uio_in.value = 0x0A
    await FallingEdge(dut.clk)
    assert int(dut.uo_out.value) == 0x01
