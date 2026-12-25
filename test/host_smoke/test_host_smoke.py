"""Cocotb smoke test for the host verification infrastructure.

This module is isolated from the default regression in test/Makefile.
The fixture is a pin handshake stub, not a replacement ASIC.
"""

from __future__ import annotations

import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import Timer

TEST_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TEST_DIR))

from host_driver import CocotbPins, HostDriver, HostTiming, IMAGE_BYTES  # noqa: E402
from host_monitor import HostMonitor  # noqa: E402
from host_scoreboard import HostScoreboard  # noqa: E402


@cocotb.test()
async def test_cocotb_concurrent_tx_rx(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await Timer(40, unit="ns")

    pins = CocotbPins(dut)
    board = HostScoreboard(seed=101)
    driver = HostDriver(pins, HostTiming(timeout_ns=50_000.0, startup_clocks=12))
    monitor = HostMonitor(pins, board, sample_ns=1.0, clk_ns=20.0)
    monitor.start()
    try:
        await driver.reset_and_startup()
        image = bytes((index * 5) & 0xFF for index in range(IMAGE_BYTES))
        board.expect_load(image)
        await driver.load_image(image)
        for _ in range(50):
            if monitor.completed_loads == IMAGE_BYTES:
                break
            await Timer(20, unit="ns")
        else:
            raise AssertionError("monitor did not observe 66 completed load handshakes")

        board.expect_tx([0xA5])
        board.expect_rx([0x3C])
        rx_value = await driver.service_tx_rx(0xA5, True)
        await Timer(40, unit="ns")
        assert rx_value == 0x3C, f"expected RX 0x3C, got 0x{rx_value:02x}"
        assert driver.mode == "run"
        assert monitor.mode == "run"
        board.check_all()
    finally:
        await monitor.stop()
