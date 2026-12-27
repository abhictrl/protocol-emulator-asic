# SPDX-FileCopyrightText: © 2026 Abhishek Rana
# SPDX-License-Identifier: Apache-2.0

"""Directed RX handshake tests for the H5 host-interface shell.

These tests use Tiny Tapeout pins, the existing host driver, monitor and
scoreboard. Internal push and retirement events are not visible here.
"""

from __future__ import annotations

import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer

ROOT = Path(__file__).resolve().parents[2]
TEST_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TEST_DIR))
sys.path.insert(0, str(ROOT / "sw"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from host_driver import (  # noqa: E402
    ACK_BIT,
    REQ_BIT,
    RX_ACK_BIT,
    RX_VALID_BIT,
    CocotbPins,
    HostDriver,
    HostTiming,
)
from host_monitor import HostMonitor  # noqa: E402
from host_scoreboard import HostScoreboard  # noqa: E402
from pio_model import assemble, load_stream  # noqa: E402

CLK_NS = 20
RX_SOURCE = """
set x, 7
loop:
in pin 0
jmp x--, loop
push
jmp 0
"""
RX_TX_SOURCE = """
set x, 7
loop:
in pin 0
jmp x--, loop
push
pull
jmp loop
"""


def rx_image(divider: int) -> bytes:
    return load_stream(assemble(RX_SOURCE), divider)


def rx_tx_image(divider: int) -> bytes:
    return load_stream(assemble(RX_TX_SOURCE), divider)


class Harness:
    def __init__(self, dut, seed: int) -> None:
        self.dut = dut
        self.pins = CocotbPins(dut)
        self.board = HostScoreboard(seed=seed)
        self.driver = HostDriver(self.pins, HostTiming(timeout_ns=400_000.0, startup_clocks=12))
        self.monitor = HostMonitor(self.pins, self.board, sample_ns=1.0, clk_ns=CLK_NS)

    async def start(self) -> None:
        cocotb.start_soon(Clock(self.dut.clk, CLK_NS, unit="ns").start())
        self.dut.ena.value = 1
        self.dut.ui_in.value = 0
        self.dut.uio_in.value = 0
        self.dut.rst_n.value = 0
        await Timer(40, unit="ns")
        self.monitor.start()
        await self.driver.reset_and_startup()

    def finalize(self) -> None:
        self.board.check_all()

    async def stop(self) -> None:
        await self.monitor.stop()

    def snapshot(self) -> str:
        return (
            f"uo_out=0x{int(self.dut.uo_out.value):02x} "
            f"uio_in=0x{int(self.dut.uio_in.value):02x} "
            f"uio_out=0x{int(self.dut.uio_out.value):02x} "
            f"uio_oe=0x{int(self.dut.uio_oe.value):02x} "
            f"rst_n={int(self.dut.rst_n.value)}"
        )


def set_pin0(dut, level: int) -> None:
    value = int(dut.uio_in.value)
    if level:
        value |= 0x04
    else:
        value &= ~0x04
    dut.uio_in.value = value


async def wait_rx_valid(dut, level: int, timeout_clks: int) -> None:
    for _ in range(timeout_clks):
        await FallingEdge(dut.clk)
        if ((int(dut.uio_out.value) >> RX_VALID_BIT) & 1) == level:
            return
    raise AssertionError(f"rx_valid did not become {level}")


@cocotb.test()
async def r01_reset_outputs(dut):
    """Reset clears RX valid and RX data."""
    harness = Harness(dut, seed=501)
    try:
        await harness.start()
        assert int(dut.uo_out.value) == 0, harness.snapshot()
        assert int(dut.uio_out.value) & (1 << RX_VALID_BIT) == 0, harness.snapshot()
        assert int(dut.uio_oe.value) == 0x42, harness.snapshot()
        harness.finalize()
    finally:
        await harness.stop()


@cocotb.test()
async def r02_rx_inactive_before_execution(dut):
    """RX remains idle during load and before the 66th handshake completes."""
    harness = Harness(dut, seed=502)
    try:
        await harness.start()
        image = rx_image(8)
        harness.board.expect_load(image[:65])
        set_pin0(dut, 1)
        for value in image[:65]:
            await harness.driver.load_byte(value)
        await ClockCycles(dut.clk, 40)
        assert int(dut.uio_out.value) & (1 << RX_VALID_BIT) == 0, harness.snapshot()
        assert int(dut.uo_out.value) == 0, harness.snapshot()
        harness.finalize()
    finally:
        await harness.stop()


@cocotb.test()
async def r03_r04_r09_payloads_and_stability(dut):
    """Preparation, delayed acknowledge, distinct and identical payloads."""
    harness = Harness(dut, seed=503)
    try:
        await harness.start()
        image = rx_image(8)
        harness.board.expect_load(image)
        set_pin0(dut, 1)
        await harness.driver.load_image(image)
        harness.board.expect_rx([0xFF, 0x00, 0x00])
        await wait_rx_valid(dut, 1, 400)
        assert int(dut.uo_out.value) == 0xFF, harness.snapshot()
        set_pin0(dut, 0)
        await ClockCycles(dut.clk, 5)
        assert int(dut.uio_out.value) & (1 << RX_VALID_BIT), harness.snapshot()
        assert int(dut.uo_out.value) == 0xFF, harness.snapshot()
        first = await harness.driver.rx_byte()
        assert first == 0xFF

        second = await harness.driver.rx_byte()
        assert second == 0x00
        third = await harness.driver.rx_byte()
        assert third == 0x00
        await ClockCycles(dut.clk, 8)
        harness.finalize()
    finally:
        await harness.stop()


@cocotb.test()
async def r05_divider_434_valid_withdrawal(dut):
    """Valid withdrawal at divider 434 does not wait for an instruction tick."""
    harness = Harness(dut, seed=505)
    try:
        await harness.start()
        image = rx_image(434)
        harness.board.expect_load(image)
        set_pin0(dut, 1)
        await harness.driver.load_image(image)
        harness.board.expect_rx([0xFF])
        await wait_rx_valid(dut, 1, 20000)
        assert int(dut.uo_out.value) == 0xFF, harness.snapshot()
        dut.uio_in.value = int(dut.uio_in.value) | (1 << RX_ACK_BIT)
        clocks = 0
        while int(dut.uio_out.value) & (1 << RX_VALID_BIT):
            await FallingEdge(dut.clk)
            clocks += 1
            if clocks > 12:
                raise AssertionError("rx_valid waited for a divider-434 tick; " + harness.snapshot())
        dut.uio_in.value = int(dut.uio_in.value) & ~(1 << RX_ACK_BIT)
        await ClockCycles(dut.clk, 8)
        harness.finalize()
    finally:
        await harness.stop()


@cocotb.test()
async def r06_r07_held_ack_and_blocked_push(dut):
    """Held-high acknowledge preserves the unread byte and blocks overwrite."""
    harness = Harness(dut, seed=506)
    try:
        await harness.start()
        image = rx_image(4)
        harness.board.expect_load(image)
        set_pin0(dut, 1)
        await harness.driver.load_image(image)
        await wait_rx_valid(dut, 1, 200)
        assert int(dut.uo_out.value) == 0xFF, harness.snapshot()
        dut.uio_in.value = int(dut.uio_in.value) | (1 << RX_ACK_BIT)
        await wait_rx_valid(dut, 0, 20)
        await ClockCycles(dut.clk, 40)
        assert int(dut.uio_out.value) & (1 << RX_VALID_BIT) == 0, harness.snapshot()
        assert int(dut.uo_out.value) == 0xFF, harness.snapshot()
        dut.uio_in.value = int(dut.uio_in.value) & ~(1 << RX_ACK_BIT)
        harness.board.expect_rx([0xFF, 0xFF])
        second = await harness.driver.rx_byte()
        assert second == 0xFF
        await ClockCycles(dut.clk, 8)
        harness.finalize()
    finally:
        await harness.stop()


@cocotb.test()
async def r10_reset_during_rx_valid(dut):
    """Reset abort while RX valid is high clears the handshake outputs."""
    harness = Harness(dut, seed=510)
    try:
        await harness.start()
        image = rx_image(4)
        harness.board.expect_load(image)
        set_pin0(dut, 1)
        await harness.driver.load_image(image)
        await wait_rx_valid(dut, 1, 200)
        dut.rst_n.value = 0
        await Timer(60, unit="ns")
        assert int(dut.uio_out.value) & (1 << RX_VALID_BIT) == 0, harness.snapshot()
        assert int(dut.uo_out.value) == 0, harness.snapshot()
        await harness.driver.reset_and_startup()
        harness.finalize()
    finally:
        await harness.stop()


@cocotb.test()
async def r11_tx_rx_independence(dut):
    """TX accept proceeds while RX is blocked, and RX completes during TX."""
    harness = Harness(dut, seed=511)
    try:
        await harness.start()
        image = rx_tx_image(2)
        harness.board.expect_load(image)
        set_pin0(dut, 1)
        await harness.driver.load_image(image)
        await wait_rx_valid(dut, 1, 200)
        harness.board.expect_tx([0xD4])
        harness.board.expect_rx([0xFF, 0xFF])
        dut.ui_in.value = 0xD4
        harness.driver.uio.set_host_bits(1 << REQ_BIT, 1 << REQ_BIT)
        for _ in range(40):
            await FallingEdge(dut.clk)
            if int(dut.uio_out.value) & (1 << ACK_BIT):
                break
        else:
            raise AssertionError("TX was not accepted while RX blocked; " + harness.snapshot())
        assert int(dut.uio_out.value) & (1 << RX_VALID_BIT), harness.snapshot()
        payload = await harness.driver.rx_byte()
        assert payload == 0xFF
        assert int(dut.uio_out.value) & (1 << ACK_BIT), harness.snapshot()
        # Completing RX releases the stalled push path, so a second byte
        # may be presented while the TX request is still outstanding.
        second = await harness.driver.rx_byte()
        assert second == 0xFF
        assert int(dut.uio_out.value) & (1 << ACK_BIT), harness.snapshot()
        harness.driver.uio.set_host_bits(1 << REQ_BIT, 0)
        for _ in range(40):
            await FallingEdge(dut.clk)
            if (int(dut.uio_out.value) & (1 << ACK_BIT)) == 0:
                break
        else:
            raise AssertionError("TX acknowledge did not fall; " + harness.snapshot())
        await ClockCycles(dut.clk, 8)
        harness.finalize()
    finally:
        await harness.stop()
