# SPDX-FileCopyrightText: © 2026 Abhishek Rana
# SPDX-License-Identifier: Apache-2.0

"""Default Tiny Tapeout cocotb regression for the H3B shell.

These tests use only external pins so they remain usable for later
gate-level simulation. Runtime UART TX and receive-readback coverage is
preserved in test_legacy_runtime.py and deferred to H4 and H5.
Standalone pio_sm benches continue to check those engine behaviors.
"""

from __future__ import annotations

import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

TEST_DIR = Path(__file__).resolve().parent
ROOT = TEST_DIR.parent
sys.path.insert(0, str(TEST_DIR))
sys.path.insert(0, str(ROOT / "sw"))

from host_driver import CocotbPins, HostDriver, HostTiming  # noqa: E402
from pio_model import assemble, load_stream  # noqa: E402

CLK_NS = 20
STARTUP_CLOCKS = 12


def image_from_source(source: str, divider: int) -> bytes:
    return load_stream(assemble(source), divider)


BLINK_SOURCE = """
set pindirs, 15
set pins, 1
set pins, 2
set pins, 4
set pins, 8
jmp 1
"""

WORD31_SOURCE = "set pindirs, 15\njmp 31\n" + "jmp 0\n" * 29 + "set pins, 5\n"

PIN4_SOURCE = """
set pindirs, 31
set pins, 16
jmp 1
"""

SAMPLE_SOURCE = """
wait 1 pin 1
set pindirs, 1
set pins, 1
jmp 2
"""

DELAY_SOURCE = (
    "set pindirs, 15\n"
    "set pins, 4 [1]\n"
    "set pins, 8 [2]\n"
    "jmp 31\n" + "jmp 0\n" * 27 + "set pindirs, 0\n"
)


def snapshot(dut) -> str:
    return (
        f"uo_out=0x{int(dut.uo_out.value):02x} "
        f"uio_in=0x{int(dut.uio_in.value):02x} "
        f"uio_out=0x{int(dut.uio_out.value):02x} "
        f"uio_oe=0x{int(dut.uio_oe.value):02x} "
        f"rst_n={int(dut.rst_n.value)}"
    )


def check_host_contract(dut) -> None:
    assert int(dut.uo_out.value) == 0, snapshot(dut)
    assert int(dut.uio_out.value) & 0x40 == 0, snapshot(dut)
    assert int(dut.uio_oe.value) & 0x81 == 0, snapshot(dut)
    assert int(dut.uio_oe.value) & 0x42 == 0x42, snapshot(dut)


async def start_clock(dut) -> None:
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    await FallingEdge(dut.clk)


async def reset_and_startup(dut) -> HostDriver:
    driver = HostDriver(
        CocotbPins(dut),
        HostTiming(timeout_ns=80_000.0, startup_clocks=STARTUP_CLOCKS),
    )
    await driver.reset_and_startup()
    check_host_contract(dut)
    assert int(dut.uio_oe.value) == 0x42, snapshot(dut)
    assert int(dut.uio_out.value) & 0x02 == 0, snapshot(dut)
    return driver


async def wait_protocol_drive(dut, timeout_clks: int) -> None:
    for _ in range(timeout_clks):
        await FallingEdge(dut.clk)
        if int(dut.uio_oe.value) & 0x3C:
            return
    raise AssertionError("protocol pins were not driven; " + snapshot(dut))


async def sample_protocol_pins(dut) -> tuple[int, int]:
    """Sample driven protocol pins on the falling clock edge."""
    await FallingEdge(dut.clk)
    check_host_contract(dut)
    pins = (int(dut.uio_out.value) >> 2) & 0xF
    oe = (int(dut.uio_oe.value) >> 2) & 0xF
    return pins, oe


async def check_delay_waveform(dut, divider: int) -> None:
    """Check the ordered DELAY_SOURCE waveform through external pins only.

    The host driver returns at an arbitrary offset after the final
    handshake, so the checker aligns to the observable pins=4 transition.
    At divider 5, set pins, 4 [1] lasts 10 clocks and set pins, 8 [2]
    lasts 15 clocks. Word 31 then releases the protocol enables, and
    the program wraps to word 0.
    """
    hold4 = 2 * divider
    hold8 = 3 * divider
    prev_pins = None
    prev_oe = 0
    aligned = False

    for _ in range(12 * divider):
        pins, oe = await sample_protocol_pins(dut)
        if oe == 0xF and pins == 0x8 and prev_pins != 0x4:
            raise AssertionError(
                "delay waveform order error: pins=8 appeared before pins=4; "
                + snapshot(dut)
            )
        if (
            prev_oe == 0xF
            and prev_pins is not None
            and prev_pins != 0x4
            and oe == 0xF
            and pins == 0x4
        ):
            aligned = True
            break
        prev_pins = pins
        prev_oe = oe
    if not aligned:
        raise AssertionError(
            "did not observe the pins=4 transition after protocol drive; "
            + snapshot(dut)
        )

    for cycle in range(hold4):
        if cycle:
            pins, oe = await sample_protocol_pins(dut)
        if oe != 0xF or pins != 0x4:
            raise AssertionError(
                f"set pins, 4 [1] hold ended early at clock {cycle}: "
                f"pins=0x{pins:x} oe=0x{oe:x}; " + snapshot(dut)
            )

    pins, oe = await sample_protocol_pins(dut)
    if oe != 0xF or pins != 0x8:
        raise AssertionError(
            "set pins, 4 [1] hold was not followed by pins=8; "
            f"pins=0x{pins:x} oe=0x{oe:x}; " + snapshot(dut)
        )
    for cycle in range(1, hold8):
        pins, oe = await sample_protocol_pins(dut)
        if oe != 0xF or pins != 0x8:
            raise AssertionError(
                f"set pins, 8 [2] hold ended early at clock {cycle}: "
                f"pins=0x{pins:x} oe=0x{oe:x}; " + snapshot(dut)
            )

    pins, oe = await sample_protocol_pins(dut)
    if oe != 0:
        raise AssertionError(
            "word 31 did not release protocol output enables; "
            f"pins=0x{pins:x} oe=0x{oe:x}; " + snapshot(dut)
        )

    for _ in range(4 * divider):
        pins, oe = await sample_protocol_pins(dut)
        if oe == 0xF:
            return
        if oe != 0:
            raise AssertionError(
                "protocol enables changed unexpectedly before wrap to word 0; "
                f"pins=0x{pins:x} oe=0x{oe:x}; " + snapshot(dut)
            )
    raise AssertionError(
        "execution did not wrap to word 0 and re-drive protocol pins; "
        + snapshot(dut)
    )


@cocotb.test()
async def test_reset_and_host_ownership(dut):
    """Reset drives uio_oe=8'h42 and keeps handshake inputs undriven."""
    await start_clock(dut)
    check_host_contract(dut)
    assert int(dut.uio_oe.value) == 0x42, snapshot(dut)
    assert int(dut.uio_out.value) & 0x42 == 0, snapshot(dut)
    await reset_and_startup(dut)
    assert int(dut.uio_oe.value) & 0x3C == 0, snapshot(dut)


@cocotb.test()
async def test_load_execute_reset_reload(dut):
    """Four-phase load, observable protocol execution, reset, and reload."""
    await start_clock(dut)
    driver = await reset_and_startup(dut)
    image = image_from_source(BLINK_SOURCE, 2)
    await driver.load_image(image)
    await wait_protocol_drive(dut, 40)
    assert int(dut.uio_oe.value) & 0x3C == 0x3C, snapshot(dut)
    seen = set()
    for _ in range(80):
        await FallingEdge(dut.clk)
        check_host_contract(dut)
        pins = (int(dut.uio_out.value) >> 2) & 0xF
        if pins in (0x1, 0x2, 0x4, 0x8):
            seen.add(pins)
        if seen == {0x1, 0x2, 0x4, 0x8}:
            break
    else:
        raise AssertionError(f"blink pattern incomplete: {sorted(seen)}; " + snapshot(dut))

    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    assert int(dut.uio_oe.value) == 0x42, snapshot(dut)
    driver = await reset_and_startup(dut)
    await ClockCycles(dut.clk, 8)
    assert int(dut.uio_oe.value) & 0x3C == 0, snapshot(dut)
    await driver.load_image(image)
    await wait_protocol_drive(dut, 40)
    check_host_contract(dut)


@cocotb.test()
async def test_incomplete_program(dut):
    """65 stored bytes cannot start observable execution."""
    await start_clock(dut)
    driver = await reset_and_startup(dut)
    image = image_from_source(BLINK_SOURCE, 2)
    for value in image[:65]:
        await driver.load_byte(value)
    await ClockCycles(dut.clk, 40)
    assert int(dut.uio_oe.value) & 0x3C == 0, snapshot(dut)
    check_host_contract(dut)


@cocotb.test()
async def test_word31_and_delays(dut):
    """Instruction-memory boundary and programmed holds on protocol pins."""
    await start_clock(dut)
    driver = await reset_and_startup(dut)
    await driver.load_image(image_from_source(WORD31_SOURCE, 2))
    for _ in range(80):
        await FallingEdge(dut.clk)
        pins = (int(dut.uio_out.value) >> 2) & 0xF
        oe = (int(dut.uio_oe.value) >> 2) & 0xF
        if oe == 0xF and pins == 0x5:
            break
    else:
        raise AssertionError("word 31 did not produce pins=5; " + snapshot(dut))
    check_host_contract(dut)

    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    driver = await reset_and_startup(dut)
    divider = 5
    await driver.load_image(image_from_source(DELAY_SOURCE, divider))
    await check_delay_waveform(dut, divider)


@cocotb.test()
async def test_pin4_isolation_and_sampling(dut):
    """Internal pin 4 cannot overwrite uio[6]; pin 1 sampling still works."""
    await start_clock(dut)
    driver = await reset_and_startup(dut)
    await driver.load_image(image_from_source(PIN4_SOURCE, 2))
    await wait_protocol_drive(dut, 40)
    await ClockCycles(dut.clk, 8)
    assert int(dut.uio_oe.value) & 0x3C == 0x3C, snapshot(dut)
    assert int(dut.uio_out.value) & 0x40 == 0, snapshot(dut)
    assert int(dut.uio_oe.value) & 0x40 == 0x40, snapshot(dut)
    check_host_contract(dut)

    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    driver = await reset_and_startup(dut)
    await driver.load_image(image_from_source(SAMPLE_SOURCE, 2))
    await ClockCycles(dut.clk, 16)
    assert int(dut.uio_oe.value) & 0x04 == 0, snapshot(dut)
    dut.uio_in.value = int(dut.uio_in.value) | 0x08
    await wait_protocol_drive(dut, 40)
    assert int(dut.uio_oe.value) & 0x04, snapshot(dut)
    assert int(dut.uio_out.value) & 0x04, snapshot(dut)
    check_host_contract(dut)


@cocotb.test()
async def test_post_load_request_ignored(dut):
    """A request after execution starts is not acknowledged as TX or reload."""
    await start_clock(dut)
    driver = await reset_and_startup(dut)
    await driver.load_image(image_from_source(BLINK_SOURCE, 2))
    await wait_protocol_drive(dut, 40)
    dut.ui_in.value = 0xFF
    dut.uio_in.value = int(dut.uio_in.value) | 0x01
    await ClockCycles(dut.clk, 12)
    assert int(dut.uio_out.value) & 0x02 == 0, snapshot(dut)
    assert int(dut.uio_oe.value) & 0x3C == 0x3C, snapshot(dut)
    check_host_contract(dut)
    dut.uio_in.value = int(dut.uio_in.value) & ~0x01
