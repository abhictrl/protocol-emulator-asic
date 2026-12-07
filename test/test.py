# SPDX-FileCopyrightText: © 2026 Abhishek Rana
# SPDX-License-Identifier: Apache-2.0

import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sw"))
from pio_model import ASM_PATH, assemble  # noqa: E402

CLKS_PER_BIT = 434
BITS_PER_FRM = 10


def load_stream() -> list[int]:
    words = assemble(ASM_PATH.read_text())
    stream = [0xB2, 0x01]
    for word in words:
        stream.append(word & 0xFF)
        stream.append((word >> 8) & 0xFF)
    return stream


async def write_byte(dut, value: int) -> None:
    dut.ui_in.value = value
    dut.uio_in.value = 0x01
    await FallingEdge(dut.clk)
    dut.uio_in.value = 0x00
    await FallingEdge(dut.clk)


async def load_program(dut) -> None:
    for value in load_stream():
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
            assert int(dut.uio_oe.value) == 0
            assert int(dut.uio_out.value) == 0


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


@cocotb.test()
async def test_uart_program(dut):
    """Load the UART program through the host port and check one frame."""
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
    await load_program(dut)
    await send(dut, 0xA5)
    await FallingEdge(dut.clk)
    assert int(dut.uo_out.value) & 1 == 1
