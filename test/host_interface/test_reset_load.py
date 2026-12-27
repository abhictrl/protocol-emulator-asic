"""Directed reset, program-load and TX tests for the H5 host-interface shell.

These tests target docs/HOST_INTERFACE_SPEC.md through the Tiny Tapeout
pins. They do not replace the default regression.

Properties that cannot be proved from external pins alone are marked in
the test docstrings.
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
from pio_model import ASM_PATH, assemble, load_stream  # noqa: E402
from uart_checker import check_uart_trace  # noqa: E402

CLK_NS = 20
UART_DIV = 434


def uart_image(divider: int = UART_DIV, last_byte: int | None = None) -> bytes:
    image = bytearray(load_stream(assemble(ASM_PATH.read_text()), divider))
    if last_byte is not None:
        image[-1] = last_byte & 0xFF
    return bytes(image)


def word31_source() -> str:
    return "set pindirs, 15\njmp 31\n" + "jmp 0\n" * 29 + "set pins, 5\n"


def word31_image(divider: int = 2) -> bytes:
    words = assemble(word31_source())
    if len(words) != 32 or words[31] != 0x2005:
        raise AssertionError(f"word 31 image is wrong: len={len(words)} w31=0x{words[31]:04x}")
    return load_stream(words, divider)


def isolate_source() -> str:
    return "set pindirs, 15\nset pins, 15\njmp 1\n"


def isolate_image(divider: int = 2) -> bytes:
    return load_stream(assemble(isolate_source()), divider)


def raw_mask_image(divider: int = 2) -> bytes:
    words = [0] * 32
    words[0] = 0x203F  # raw set pindirs, 31
    words[1] = 0x201F  # raw set pins, 31
    words[2] = 0x0001  # jmp 1
    return load_stream(words, divider)


def blink_image(divider: int = 2) -> bytes:
    source = "set pindirs, 15\nset pins, 1\nset pins, 2\nset pins, 4\nset pins, 8\njmp 1\n"
    return load_stream(assemble(source), divider)


class Harness:
    def __init__(self, dut, seed: int) -> None:
        self.dut = dut
        self.pins = CocotbPins(dut)
        self.board = HostScoreboard(seed=seed)
        self.driver = HostDriver(self.pins, HostTiming(timeout_ns=80_000.0, startup_clocks=12))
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


async def wait_pin2_drive(dut, timeout_clks: int) -> int:
    for cycle in range(timeout_clks):
        await FallingEdge(dut.clk)
        if int(dut.uio_oe.value) & 0x04:
            return cycle
    raise AssertionError(
        f"protocol pin 0 was not driven within {timeout_clks} clocks; "
        f"uio_oe=0x{int(dut.uio_oe.value):02x}"
    )


async def collect_uart_frame(dut, byte: int, divider: int) -> None:
    samples: list[tuple[int, int]] = []
    for _ in range(12 * divider):
        await FallingEdge(dut.clk)
        level = (int(dut.uio_out.value) >> 2) & 1
        oe = 1 if (int(dut.uio_oe.value) & 0x04) else 0
        samples.append((level, oe))
        if any(sample[0] == 0 and sample[1] == 1 for sample in samples):
            start = next(i for i, sample in enumerate(samples) if sample[0] == 0 and sample[1] == 1)
            if len(samples) - start >= 10 * divider:
                check_uart_trace(samples, byte, divider)
                return
    raise AssertionError(f"UART frame 0x{byte:02x} did not complete on uio[2]")


@cocotb.test()
async def d01_reset_and_startup(dut):
    """Known reset outputs. External pins cannot prove internal reset fill count."""
    harness = Harness(dut, seed=201)
    try:
        await harness.start()
        assert int(dut.uo_out.value) == 0, harness.snapshot()
        assert int(dut.uio_oe.value) & 0x42 == 0x42, harness.snapshot()
        assert int(dut.uio_oe.value) & 0xBD == 0, harness.snapshot()
        assert int(dut.uio_out.value) & 0x42 == 0, harness.snapshot()
        assert int(dut.uio_out.value) & (1 << RX_VALID_BIT) == 0, harness.snapshot()
        harness.finalize()
    finally:
        await harness.stop()


@cocotb.test()
async def d02_reset_during_partial_loading(dut):
    """Partial load, reset, complete reload, then observable pin-0 drive."""
    harness = Harness(dut, seed=202)
    try:
        await harness.start()
        image = uart_image(UART_DIV)
        harness.board.expect_load(image[:10])
        for value in image[:10]:
            await harness.driver.load_byte(value)
        harness.finalize()
        dut.rst_n.value = 0
        await Timer(60, unit="ns")
        await harness.driver.reset_and_startup()
        harness.board.expect_load(image)
        await harness.driver.load_image(image)
        await wait_pin2_drive(dut, 4 * UART_DIV)
        assert int(dut.uio_out.value) & (1 << RX_VALID_BIT) == 0
        harness.finalize()
    finally:
        await harness.stop()


@cocotb.test()
async def d05_controls_held_across_reset(dut):
    """Held request and rx_ack must not create a phantom acknowledge."""
    harness = Harness(dut, seed=205)
    try:
        await harness.start()
        for req, rx_ack in ((1, 0), (0, 1), (1, 1)):
            dut.rst_n.value = 0
            dut.uio_in.value = (req << REQ_BIT) | (rx_ack << RX_ACK_BIT)
            await Timer(80, unit="ns")
            dut.rst_n.value = 1
            await ClockCycles(dut.clk, 8)
            assert int(dut.uio_out.value) & (1 << ACK_BIT) == 0, harness.snapshot()
            assert int(dut.uio_out.value) & (1 << RX_VALID_BIT) == 0, harness.snapshot()
            dut.uio_in.value = 0
            await ClockCycles(dut.clk, 12)
        image = uart_image(2)
        harness.board.expect_load(image)
        await harness.driver.load_image(image)
        await wait_pin2_drive(dut, 40)
        harness.finalize()
    finally:
        await harness.stop()


@cocotb.test()
async def d06_incomplete_program(dut):
    """65 completed load bytes must not start observable execution."""
    harness = Harness(dut, seed=206)
    try:
        await harness.start()
        image = uart_image(2)
        harness.board.expect_load(image[:65])
        for value in image[:65]:
            await harness.driver.load_byte(value)
        await ClockCycles(dut.clk, 40)
        assert int(dut.uio_oe.value) & 0x3C == 0, harness.snapshot()
        assert int(dut.uio_out.value) & (1 << RX_VALID_BIT) == 0, harness.snapshot()
        harness.finalize()
    finally:
        await harness.stop()


@cocotb.test()
async def d07_complete_program(dut):
    """66-byte load starts observable execution. Divider 1, 2 and 434."""
    harness = Harness(dut, seed=207)
    try:
        await harness.start()
        for divider, budget in ((1, 20), (2, 30), (434, 4 * 434)):
            if divider != 1:
                harness.finalize()
                dut.rst_n.value = 0
                await Timer(60, unit="ns")
                await harness.driver.reset_and_startup()
            image = uart_image(divider)
            harness.board.expect_load(image)
            await harness.driver.load_image(image)
            first = await wait_pin2_drive(dut, budget)
            # First tick cannot be proved identical to the internal enable edge.
            # The bound only checks that execution became visible.
            assert first < budget
            assert int(dut.uio_out.value) & (1 << RX_VALID_BIT) == 0
            harness.finalize()
    finally:
        await harness.stop()


@cocotb.test()
async def d08_held_final_request(dut):
    """Hold the 66th request for 100 clocks after storage ack. No premature run."""
    harness = Harness(dut, seed=208)
    try:
        await harness.start()
        image = uart_image(2)
        harness.board.expect_load(image)
        for value in image[:-1]:
            await harness.driver.load_byte(value)
        hold_task = cocotb.start_soon(
            harness.driver.load_byte(image[-1], extra_hold_ns=100 * CLK_NS)
        )
        for _ in range(200):
            await FallingEdge(dut.clk)
            if int(dut.uio_out.value) & (1 << ACK_BIT):
                break
        else:
            raise AssertionError("final storage acknowledge missing; " + harness.snapshot())
        await ClockCycles(dut.clk, 100)
        assert int(dut.uio_oe.value) & 0x3C == 0, (
            "protocol pins driven while final request still held; " + harness.snapshot()
        )
        await hold_task
        if int(dut.uio_out.value) & (1 << ACK_BIT):
            raise AssertionError(
                "final acknowledgement did not deassert within the driver timeout; "
                + harness.snapshot()
            )
        await wait_pin2_drive(dut, 40)
        harness.finalize()
    finally:
        await harness.stop()


@cocotb.test()
async def d09_first_tx_transaction(dut):
    """Distinctive unused byte 66 must not become TX data. One UART frame on uio[2]."""
    harness = Harness(dut, seed=209)
    try:
        await harness.start()
        image = uart_image(UART_DIV, last_byte=0xA5)
        harness.board.expect_load(image)
        await harness.driver.load_image(image)
        await wait_pin2_drive(dut, 4 * UART_DIV)
        idle_high = True
        for _ in range(3 * UART_DIV):
            await FallingEdge(dut.clk)
            if ((int(dut.uio_out.value) >> 2) & 1) == 0:
                idle_high = False
                break
        assert idle_high, "unsolicited UART start bit before first TX payload"
        harness.board.expect_tx([0x3C])
        tx_task = cocotb.start_soon(harness.driver.tx_byte(0x3C))
        await collect_uart_frame(dut, 0x3C, UART_DIV)
        await tx_task
        harness.finalize()
    finally:
        await harness.stop()


@cocotb.test()
async def d10_final_instruction_memory_word(dut):
    """Execute word 31 and observe pins=5, proving both instruction bytes loaded."""
    harness = Harness(dut, seed=210)
    try:
        await harness.start()
        image = word31_image(2)
        harness.board.expect_load(image)
        await harness.driver.load_image(image)
        for _ in range(80):
            await FallingEdge(dut.clk)
            pins = (int(dut.uio_out.value) >> 2) & 0xF
            oe = (int(dut.uio_oe.value) >> 2) & 0xF
            if oe == 0xF and pins == 0x5:
                break
        else:
            raise AssertionError(
                "word 31 did not produce pins=5 with all protocol pins driven; "
                + harness.snapshot()
            )
        assert int(dut.uio_out.value) & (1 << RX_VALID_BIT) == 0
        harness.finalize()
    finally:
        await harness.stop()


@cocotb.test()
async def d11_handshake_isolation(dut):
    """Driving protocol pins 0-3 must leave handshake pins isolated."""
    harness = Harness(dut, seed=211)
    try:
        await harness.start()
        image = isolate_image(2)
        harness.board.expect_load(image)
        await harness.driver.load_image(image)
        await wait_pin2_drive(dut, 40)
        await ClockCycles(dut.clk, 8)
        assert int(dut.uio_oe.value) & 0x3C == 0x3C, harness.snapshot()
        assert (int(dut.uio_out.value) >> 2) & 0xF == 0xF, harness.snapshot()
        assert int(dut.uio_oe.value) & (1 << RX_VALID_BIT), harness.snapshot()
        assert int(dut.uio_out.value) & (1 << RX_VALID_BIT) == 0, harness.snapshot()
        assert int(dut.uio_oe.value) & 0x81 == 0, harness.snapshot()
        harness.finalize()
    finally:
        await harness.stop()


@cocotb.test()
async def d13_raw_oversized_masks(dut):
    """Raw set pins/pindirs immediates above 15 apply only the lower four bits."""
    harness = Harness(dut, seed=213)
    try:
        await harness.start()
        image = raw_mask_image(2)
        harness.board.expect_load(image)
        await harness.driver.load_image(image)
        await wait_pin2_drive(dut, 40)
        await ClockCycles(dut.clk, 8)
        assert int(dut.uio_oe.value) & 0x3C == 0x3C, harness.snapshot()
        assert (int(dut.uio_out.value) >> 2) & 0xF == 0xF, harness.snapshot()
        harness.finalize()
    finally:
        await harness.stop()


@cocotb.test()
async def d12_post_load_tx_accept_no_reload(dut):
    """After execution starts, a request is a TX accept and does not reload."""
    harness = Harness(dut, seed=212)
    try:
        await harness.start()
        image = blink_image(2)
        harness.board.expect_load(image)
        await harness.driver.load_image(image)
        await wait_pin2_drive(dut, 40)
        harness.board.expect_tx([0xFF])
        await harness.driver.tx_byte(0xFF)
        assert int(dut.uio_oe.value) & 0x3C == 0x3C, harness.snapshot()
        assert int(dut.uio_out.value) & (1 << RX_VALID_BIT) == 0, harness.snapshot()
        assert int(dut.uo_out.value) == 0, harness.snapshot()
        harness.finalize()
    finally:
        await harness.stop()
