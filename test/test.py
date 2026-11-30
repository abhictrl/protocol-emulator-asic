# SPDX-FileCopyrightText: © 2026 Abhishek Rana
# SPDX-License-Identifier: Apache-2.0

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

CLKS_PER_BIT = 434
BITS_PER_FRM = 10


def assert_idle(dut, context: str) -> None:
    uo = int(dut.uo_out.value)
    assert (uo & 0x01) == 1, f"{context}: expected tx=1, got {uo & 0x01}"
    assert ((uo >> 1) & 0x01) == 0, f"{context}: expected tx_busy=0, got {(uo >> 1) & 0x01}"
    assert (uo >> 2) == 0, f"{context}: expected uo_out[7:2]=0, got {uo >> 2:#x}"
    assert int(dut.uio_out.value) == 0, f"{context}: expected uio_out=0"
    assert int(dut.uio_oe.value) == 0, f"{context}: expected uio_oe=0"


async def send_and_check(dut, byte: int, inject_noise: bool = False) -> None:
    # Drive a 1-cycle tx_start pulse on uio_in[0] at a falling edge.
    dut.ui_in.value = byte
    dut.uio_in.value = 0x01
    await FallingEdge(dut.clk)
    dut.uio_in.value = 0x00

    # Output register adds 1 clock of pipeline latency; pins remain idle here.
    assert_idle(dut, f"frame 0x{byte:02x} pipeline cycle")
    await FallingEdge(dut.clk)

    # Golden 8-N-1 frame: {stop=1, data[7:0], start=0}, LSB first.
    exp_frame = (1 << 9) | (byte << 1) | 0

    for bit_i in range(BITS_PER_FRM):
        exp_bit = (exp_frame >> bit_i) & 1
        for c in range(CLKS_PER_BIT):
            if bit_i != 0 or c != 0:
                await FallingEdge(dut.clk)

            if inject_noise:
                dut.ui_in.value = (byte ^ 0xFF ^ c) & 0xFF
                start_glitch = (
                    (bit_i == 0 and c == CLKS_PER_BIT // 4)
                    or (bit_i == 4 and c == CLKS_PER_BIT // 2)
                    or (bit_i == 9 and c == CLKS_PER_BIT // 4)
                )
                dut.uio_in.value = (0xFE if (c & 1) else 0x00) | (1 if start_glitch else 0)

            uo = int(dut.uo_out.value)
            assert (uo & 0x01) == exp_bit, (
                f"frame 0x{byte:02x} bit {bit_i} clk {c}: expected tx={exp_bit}, got {uo & 0x01}"
            )
            assert ((uo >> 1) & 0x01) == 1, (
                f"frame 0x{byte:02x} bit {bit_i} clk {c}: expected tx_busy=1"
            )
            assert (uo >> 2) == 0, f"frame 0x{byte:02x}: uo_out[7:2] non-zero"
            assert int(dut.uio_out.value) == 0
            assert int(dut.uio_oe.value) == 0

    if inject_noise:
        dut.ui_in.value = 0x00
        dut.uio_in.value = 0x00

    await FallingEdge(dut.clk)
    assert_idle(dut, f"after frame 0x{byte:02x}")


@cocotb.test()
async def test_uart_bringup(dut):
    """Verify 50 MHz Tiny Tapeout UART TX shell (works on both RTL and gate-level netlist)."""
    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)
    await FallingEdge(dut.clk)

    assert_idle(dut, "post-reset idle")

    await send_and_check(dut, 0xA5)
    await send_and_check(dut, 0x55)
    await send_and_check(dut, 0xC3, inject_noise=True)
