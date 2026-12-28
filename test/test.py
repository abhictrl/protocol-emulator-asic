# SPDX-FileCopyrightText: © 2026 Abhishek Rana
# SPDX-License-Identifier: Apache-2.0

"""Default Tiny Tapeout cocotb regression for the H6 shell.

These tests use only external pins so they remain usable for later
gate-level simulation. Pre-redesign receive-readback coverage remains
preserved in test_legacy_runtime.py. Standalone pio_sm benches continue
to check engine UART and receive behaviors. SPI Mode 0 uses the
pin-level peripheral and checker in host_interface/.
"""

from __future__ import annotations

import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.simtime import get_sim_time
from cocotb.triggers import ClockCycles, FallingEdge

TEST_DIR = Path(__file__).resolve().parent
ROOT = TEST_DIR.parent
sys.path.insert(0, str(TEST_DIR))
sys.path.insert(0, str(TEST_DIR / "host_interface"))
sys.path.insert(0, str(ROOT / "sw"))

from host_driver import CocotbPins, HostDriver, HostTiming  # noqa: E402
from pio_model import ASM_PATH, assemble, load_stream  # noqa: E402
from uart_checker import check_uart_trace  # noqa: E402
from uart_rx_driver import (  # noqa: E402
    UartRxDriver,
    check_rx_pins,
    delay_ns,
    expect_no_rx_before,
    expect_no_rx_valid,
    publication_guard_ns,
    rx_timeout_ns,
    rx_valid,
    set_uart_rx_level,
    snapshot as uart_snapshot,
)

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

ISOLATE_SOURCE = """
set pindirs, 15
set pins, 15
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

UART_DIV_FAST = 8
HOLD_PULL_SOURCE = "set pindirs, 1\nset pins, 1 [20]\npull\njmp 2\n"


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


async def collect_uart_frame(dut, byte: int, divider: int) -> None:
    samples: list[tuple[int, int]] = []
    for _ in range(14 * divider):
        await FallingEdge(dut.clk)
        check_host_contract(dut)
        level = (int(dut.uio_out.value) >> 2) & 1
        oe = 1 if (int(dut.uio_oe.value) & 0x04) else 0
        samples.append((level, oe))
        if any(sample[0] == 0 and sample[1] == 1 for sample in samples):
            start = next(i for i, sample in enumerate(samples) if sample[0] == 0 and sample[1] == 1)
            if len(samples) - start >= 10 * divider:
                check_uart_trace(samples, byte, divider)
                return
    raise AssertionError(f"UART frame 0x{byte:02x} did not complete on uio[2]; " + snapshot(dut))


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
async def test_handshake_isolation_and_sampling(dut):
    """Protocol drive cannot overwrite handshake pins; pin 1 sampling still works."""
    await start_clock(dut)
    driver = await reset_and_startup(dut)
    await driver.load_image(image_from_source(ISOLATE_SOURCE, 2))
    await wait_protocol_drive(dut, 40)
    await ClockCycles(dut.clk, 8)
    assert int(dut.uio_oe.value) & 0x3C == 0x3C, snapshot(dut)
    assert (int(dut.uio_out.value) >> 2) & 0xF == 0xF, snapshot(dut)
    assert int(dut.uio_out.value) & 0x40 == 0, snapshot(dut)
    assert int(dut.uio_oe.value) & 0x40 == 0x40, snapshot(dut)
    assert int(dut.uio_oe.value) & 0x81 == 0, snapshot(dut)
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
async def test_post_load_tx_accept_no_reload(dut):
    """A post-load request is a TX accept and does not reload the program."""
    await start_clock(dut)
    driver = await reset_and_startup(dut)
    await driver.load_image(image_from_source(BLINK_SOURCE, 2))
    await wait_protocol_drive(dut, 40)
    await driver.tx_byte(0xFF)
    assert int(dut.uio_oe.value) & 0x3C == 0x3C, snapshot(dut)
    check_host_contract(dut)


@cocotb.test()
async def test_uart_frames_and_backpressure(dut):
    """Pin-only UART frames, identical payloads, held request and backpressure."""
    await start_clock(dut)
    driver = await reset_and_startup(dut)
    await driver.load_image(load_stream(assemble(ASM_PATH.read_text()), UART_DIV_FAST))
    await wait_protocol_drive(dut, 8 * UART_DIV_FAST)
    idle_high = True
    for _ in range(3 * UART_DIV_FAST):
        await FallingEdge(dut.clk)
        if ((int(dut.uio_out.value) >> 2) & 1) == 0:
            idle_high = False
            break
    assert idle_high, "unsolicited UART start bit before first TX payload"
    for payload in (0xA5, 0xA5, 0x3C):
        tx_task = cocotb.start_soon(driver.tx_byte(payload))
        await collect_uart_frame(dut, payload, UART_DIV_FAST)
        await tx_task
        for _ in range(2 * UART_DIV_FAST):
            await FallingEdge(dut.clk)
            assert ((int(dut.uio_out.value) >> 2) & 1) == 1, snapshot(dut)

    dut.ui_in.value = 0x96
    dut.uio_in.value = int(dut.uio_in.value) | 0x01
    for _ in range(40):
        await FallingEdge(dut.clk)
        if int(dut.uio_out.value) & 0x02:
            break
    else:
        raise AssertionError("held TX request was not acknowledged; " + snapshot(dut))
    await collect_uart_frame(dut, 0x96, UART_DIV_FAST)
    for _ in range(2 * UART_DIV_FAST):
        await FallingEdge(dut.clk)
        assert int(dut.uio_out.value) & 0x02, snapshot(dut)
        assert ((int(dut.uio_out.value) >> 2) & 1) == 1, snapshot(dut)
    dut.uio_in.value = int(dut.uio_in.value) & ~0x01
    for _ in range(40):
        await FallingEdge(dut.clk)
        if (int(dut.uio_out.value) & 0x02) == 0:
            break
    else:
        raise AssertionError("TX acknowledge did not fall; " + snapshot(dut))

    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    driver = await reset_and_startup(dut)
    await driver.load_image(image_from_source(HOLD_PULL_SOURCE, 4))
    await wait_protocol_drive(dut, 40)
    await driver.tx_byte(0x11)
    dut.ui_in.value = 0x22
    dut.uio_in.value = int(dut.uio_in.value) | 0x01
    await ClockCycles(dut.clk, 6)
    assert int(dut.uio_out.value) & 0x02 == 0, snapshot(dut)
    for _ in range(120):
        await FallingEdge(dut.clk)
        if int(dut.uio_out.value) & 0x02:
            break
    else:
        raise AssertionError("pending TX request was not accepted after consume; " + snapshot(dut))
    dut.uio_in.value = int(dut.uio_in.value) & ~0x01


@cocotb.test()
async def test_uart_divider_434_and_reset_recovery(dut):
    """Divider 434 frame timing, then reset during transmission and reload."""
    await start_clock(dut)
    driver = await reset_and_startup(dut)
    image = load_stream(assemble(ASM_PATH.read_text()), 434)
    image = bytearray(image)
    image[-1] = 0xA5
    await driver.load_image(bytes(image))
    await wait_protocol_drive(dut, 4 * 434)
    tx_task = cocotb.start_soon(driver.tx_byte(0x5A))
    await collect_uart_frame(dut, 0x5A, 434)
    await tx_task

    tx_task = cocotb.start_soon(driver.tx_byte(0x96))
    for _ in range(6 * 434):
        await FallingEdge(dut.clk)
        if ((int(dut.uio_out.value) >> 2) & 1) == 0:
            break
    else:
        raise AssertionError("start bit missing before mid-frame reset; " + snapshot(dut))
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    tx_task.cancel()
    driver = await reset_and_startup(dut)
    await driver.load_image(load_stream(assemble(ASM_PATH.read_text()), 434))
    await wait_protocol_drive(dut, 4 * 434)
    tx_task = cocotb.start_soon(driver.tx_byte(0x3C))
    await collect_uart_frame(dut, 0x3C, 434)
    await tx_task
    check_host_contract(dut)


@cocotb.test()
async def test_rx_handshake_readback(dut):
    """External RX handshake presents sampled data and completes four-phase."""
    await start_clock(dut)
    driver = await reset_and_startup(dut)
    source = "set x, 7\nloop:\nin pin 0\njmp x--, loop\npush\njmp 0\n"
    dut.uio_in.value = int(dut.uio_in.value) | 0x04
    await driver.load_image(image_from_source(source, 8))
    for _ in range(400):
        await FallingEdge(dut.clk)
        if int(dut.uio_out.value) & 0x40:
            break
    else:
        raise AssertionError("rx_valid missing for first payload; " + snapshot(dut))
    dut.uio_in.value = int(dut.uio_in.value) & ~0x04
    payload = await driver.rx_byte()
    assert payload == 0xFF, snapshot(dut)
    assert int(dut.uio_out.value) & 0x40 == 0, snapshot(dut)
    payload = await driver.rx_byte()
    assert payload == 0x00, snapshot(dut)


UART_RX_ASM = ROOT / "sw" / "uart_rx.asm"
UART_RX_DIVIDERS = {115200: 14, 57600: 28, 9600: 168}
UART_RX_BYTES = (0x00, 0xFF, 0x55, 0xAA, 0x01, 0x80, 0x96, 0x37)


def uart_rx_image(divider: int) -> bytes:
    image = load_stream(assemble(UART_RX_ASM.read_text()), divider)
    assert len(image) == 66, f"UART RX image length {len(image)}"
    return image


async def start_uart_rx(
    dut,
    baud: int = 115200,
    baud_offset: float = 0.0,
    start_clock_first: bool = True,
):
    if start_clock_first:
        await start_clock(dut)
    set_uart_rx_level(dut, 1)
    timeout_ns = rx_timeout_ns(baud * (1.0 + baud_offset), frames=6)
    driver = HostDriver(
        CocotbPins(dut),
        HostTiming(timeout_ns=timeout_ns, startup_clocks=STARTUP_CLOCKS),
    )
    await driver.reset_and_startup()
    set_uart_rx_level(dut, 1)
    check_host_contract(dut)
    check_rx_pins(dut)
    divider = UART_RX_DIVIDERS[baud]
    await driver.load_image(uart_rx_image(divider))
    # Arming needs wait 1 then wait 0. Divider 168 first ticks are far
    # later than the 16-clock pause that is enough at divider 14.
    await ClockCycles(dut.clk, max(16, 8 * divider))
    set_uart_rx_level(dut, 1)
    check_rx_pins(dut)
    uart = UartRxDriver(dut, baud, baud_offset=baud_offset)
    uart.idle()
    return driver, uart


async def reload_uart_rx(dut, baud: int = 115200, baud_offset: float = 0.0):
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    return await start_uart_rx(
        dut, baud, baud_offset=baud_offset, start_clock_first=False
    )


async def receive_uart_byte(dut, driver, uart, payload: int, phase_ns: float = 0.0) -> int:
    send_task = cocotb.start_soon(uart.send_frame(payload, phase_ns=phase_ns))
    start_ns = None
    timeout_ns = rx_timeout_ns(uart.baud, frames=2)
    waited = 0.0
    while waited <= timeout_ns:
        await FallingEdge(dut.clk)
        check_rx_pins(dut)
        if ((int(dut.uio_in.value) >> 2) & 1) == 0:
            start_ns = float(get_sim_time(unit="ns"))
            break
        waited += CLK_NS
    if start_ns is None:
        send_task.cancel()
        raise AssertionError(
            f"UART start bit missing for 0x{payload:02x}; " + uart_snapshot(dut)
        )
    await expect_no_rx_before(
        dut,
        start_ns,
        start_ns + publication_guard_ns(uart.baud),
        f"payload 0x{payload:02x}",
    )
    got = await driver.rx_byte()
    await send_task
    check_rx_pins(dut)
    assert got == payload, (
        f"UART RX expected 0x{payload:02x}, got 0x{got:02x}; " + uart_snapshot(dut)
    )
    return got


@cocotb.test()
async def test_uart_rx_u01_idle(dut):
    """U01: idle-high RX produces no unsolicited publication."""
    driver, uart = await start_uart_rx(dut, 115200)
    uart.idle()
    await expect_no_rx_valid(dut, 3 * 10 * uart.bit_ns, "U01 idle")
    check_rx_pins(dut)
    assert driver.mode == "run"


@cocotb.test()
async def test_uart_rx_u02_valid_frames(dut):
    """U02: representative valid frames publish exact payloads once."""
    driver, uart = await start_uart_rx(dut, 115200)
    for payload in UART_RX_BYTES:
        await receive_uart_byte(dut, driver, uart, payload)
        await expect_no_rx_valid(dut, 2 * uart.bit_ns, f"U02 extra publication 0x{payload:02x}")


@cocotb.test()
async def test_uart_rx_u03_false_start(dut):
    """U03: a short low pulse is rejected and the next valid frame is received."""
    driver, uart = await start_uart_rx(dut, 115200)
    monitor = cocotb.start_soon(
        expect_no_rx_valid(dut, 4 * uart.bit_ns, "U03 false start")
    )
    await uart.false_start(low_bits=0.25)
    await monitor
    await receive_uart_byte(dut, driver, uart, 0x5A)


@cocotb.test()
async def test_uart_rx_u04_framing_error(dut):
    """U04: a low stop bit is discarded and a later valid frame recovers."""
    driver, uart = await start_uart_rx(dut, 115200)
    monitor = cocotb.start_soon(
        expect_no_rx_valid(dut, 12 * uart.bit_ns, "U04 framing error")
    )
    await uart.send_frame(0xA5, stop=0)
    uart.idle()
    await monitor
    await receive_uart_byte(dut, driver, uart, 0x3C)


@cocotb.test()
async def test_uart_rx_u05_extended_low(dut):
    """U05: a long low interval publishes nothing and recovery still works."""
    driver, uart = await start_uart_rx(dut, 115200)
    duration_ns = 25 * uart.bit_ns
    monitor = cocotb.start_soon(
        expect_no_rx_valid(dut, duration_ns + 2 * uart.bit_ns, "U05 extended low")
    )
    await uart.hold_low(duration_ns)
    await delay_ns(2 * uart.bit_ns)
    await monitor
    await receive_uart_byte(dut, driver, uart, 0x81)


@cocotb.test()
async def test_uart_rx_u06_back_to_back(dut):
    """U06: consecutive frames are received while RX is serviced concurrently."""
    driver, uart = await start_uart_rx(dut, 115200)
    payloads = [0x12, 0x34, 0x56, 0x78, 0x9A]
    received: list[int] = []

    async def reader() -> None:
        for expected in payloads:
            value = await driver.rx_byte()
            received.append(value)
            assert value == expected, (
                f"U06 expected 0x{expected:02x}, got 0x{value:02x}; "
                + uart_snapshot(dut)
            )

    reader_task = cocotb.start_soon(reader())
    await uart.send_back_to_back(payloads)
    await reader_task
    assert received == payloads, f"U06 received {received}"
    await expect_no_rx_valid(dut, 3 * uart.bit_ns, "U06 duplicate publication")
    check_rx_pins(dut)


@cocotb.test()
async def test_uart_rx_u07_asynchronous_sampling(dut):
    """U07: 115200 reception tolerates phase offsets and +/-2% baud error."""
    payloads = (0x96, 0x37)
    phases = (0.0, 9.0, 137.0)
    offsets = (-0.02, 0.0, 0.02)
    first = True
    for offset in offsets:
        for phase in phases:
            if first:
                driver, uart = await start_uart_rx(dut, 115200, baud_offset=offset)
                first = False
            else:
                driver, uart = await reload_uart_rx(dut, 115200, baud_offset=offset)
            for payload in payloads:
                await receive_uart_byte(dut, driver, uart, payload, phase_ns=phase)


@cocotb.test()
async def test_uart_rx_u08_multiple_baud_rates(dut):
    """U08: identical instructions receive 9600, 57600 and 115200 frames."""
    for index, baud in enumerate((9600, 57600, 115200)):
        if index == 0:
            driver, uart = await start_uart_rx(dut, baud)
        else:
            driver, uart = await reload_uart_rx(dut, baud)
        for payload in (0x00, 0xFF, 0x96):
            await receive_uart_byte(dut, driver, uart, payload)
        check_rx_pins(dut)


@cocotb.test()
async def test_uart_rx_u09_backpressure(dut):
    """U09: an unread byte stays stable and the next byte publishes after retirement."""
    driver, uart = await start_uart_rx(dut, 115200)
    send_first = cocotb.start_soon(uart.send_frame(0x11))
    timeout_ns = rx_timeout_ns(uart.baud, frames=2)
    waited = 0.0
    while waited <= timeout_ns:
        await FallingEdge(dut.clk)
        check_rx_pins(dut)
        if rx_valid(dut):
            break
        waited += CLK_NS
    else:
        raise AssertionError("U09 first rx_valid missing; " + uart_snapshot(dut))
    await send_first
    assert int(dut.uo_out.value) == 0x11, uart_snapshot(dut)
    send_second = cocotb.start_soon(uart.send_frame(0x22))
    elapsed = 0.0
    hold_ns = 11 * uart.bit_ns
    while elapsed < hold_ns:
        await FallingEdge(dut.clk)
        check_rx_pins(dut)
        assert rx_valid(dut) == 1, "U09 first byte withdrawn while unread; " + uart_snapshot(dut)
        assert int(dut.uo_out.value) == 0x11, (
            "U09 second frame overwrote the unread byte; " + uart_snapshot(dut)
        )
        elapsed += CLK_NS
    await send_second
    first = await driver.rx_byte()
    assert first == 0x11, uart_snapshot(dut)
    second = await driver.rx_byte()
    assert second == 0x22, uart_snapshot(dut)
    await expect_no_rx_valid(dut, 3 * uart.bit_ns, "U09 duplicate publication")
    check_rx_pins(dut)


@cocotb.test()
async def test_uart_rx_u10_reset_during_reception(dut):
    """U10: reset mid-frame publishes nothing; reload restores reception."""
    driver, uart = await start_uart_rx(dut, 115200)
    send_task = cocotb.start_soon(uart.send_frame(0xC3))
    waited = 0.0
    start_seen = False
    while waited <= rx_timeout_ns(uart.baud):
        await FallingEdge(dut.clk)
        if ((int(dut.uio_in.value) >> 2) & 1) == 0:
            start_seen = True
            break
        waited += CLK_NS
    assert start_seen, "U10 start bit missing before reset; " + uart_snapshot(dut)
    await delay_ns(4 * uart.bit_ns)
    assert rx_valid(dut) == 0, "U10 published a partial frame; " + uart_snapshot(dut)
    dut.rst_n.value = 0
    send_task.cancel()
    await ClockCycles(dut.clk, 3)
    assert int(dut.uio_out.value) & 0x40 == 0, uart_snapshot(dut)
    assert int(dut.uo_out.value) == 0, uart_snapshot(dut)
    driver, uart = await start_uart_rx(dut, 115200, start_clock_first=False)
    await expect_no_rx_valid(dut, 2 * uart.bit_ns, "U10 publication after reset")
    await receive_uart_byte(dut, driver, uart, 0x3C)
    check_rx_pins(dut)


SPI_PAIRS = (
    (0x00, 0xFF),
    (0xFF, 0x00),
    (0x55, 0xAA),
    (0x96, 0x37),
    (0x01, 0x80),
    (0x80, 0x01),
    (0xC3, 0x69),
)
SPI_TIMEOUT_NS = 400_000.0


def independent_reverse8(value: int) -> int:
    return int(f"{value:08b}"[::-1], 2)


def spi_image(sclk_hz: int, mode: int = 0) -> bytes:
    from spi import load_image

    image = load_image(mode, sclk_hz)
    assert len(image) == 66, f"SPI image length {len(image)}"
    return image


def check_spi_host_pins(dut) -> None:
    check_host_contract(dut)
    assert int(dut.uio_oe.value) & 0x81 == 0, snapshot(dut)
    assert int(dut.uio_oe.value) & 0x42 == 0x42, snapshot(dut)


async def wait_spi_running(dut, timeout_clks: int = 80, cpol: int = 0) -> None:
    idle_sclk_cs = 0b0100 | ((cpol & 1) << 1)
    for _ in range(timeout_clks):
        await FallingEdge(dut.clk)
        check_spi_host_pins(dut)
        oe = int(dut.uio_oe.value)
        if oe & 0x3C:
            if oe != 0x5E:
                raise AssertionError("SPI running uio_oe is not 0x5E; " + snapshot(dut))
            pins = (int(dut.uio_out.value) >> 2) & 0xF
            if (pins & 0b0110) != idle_sclk_cs:
                raise AssertionError(
                    f"SPI idle pins are not CS# high and SCLK=CPOL {cpol}; "
                    + snapshot(dut)
                )
            return
        if ((int(dut.uio_out.value) >> 4) & 1) == 0 and (oe & 0x10):
            raise AssertionError("CS# asserted during startup; " + snapshot(dut))
    raise AssertionError("SPI protocol pins were not driven; " + snapshot(dut))


async def start_spi(
    dut,
    sclk_hz: int = 2_500_000,
    delay_ns: float = 0.0,
    start_clock_first: bool = True,
    mode: int = 0,
):
    from spi import mode_info
    from spi_checker import SpiMode0Checker
    from spi_peripheral import SpiPeripheral, set_miso_level

    cpol = int(mode_info(mode)["cpol"])
    if start_clock_first:
        await start_clock(dut)
    set_miso_level(dut, 0)
    driver = HostDriver(
        CocotbPins(dut),
        HostTiming(timeout_ns=SPI_TIMEOUT_NS, startup_clocks=STARTUP_CLOCKS),
    )
    await driver.reset_and_startup()
    set_miso_level(dut, 0)
    check_spi_host_pins(dut)
    assert int(dut.uio_oe.value) == 0x42, snapshot(dut)
    assert int(dut.uio_oe.value) & 0x3C == 0, snapshot(dut)

    released = True

    async def watch_load() -> None:
        nonlocal released
        while driver.mode == "load":
            await FallingEdge(dut.clk)
            if int(dut.uio_oe.value) & 0x3C:
                released = False
                raise AssertionError("protocol pins driven during load; " + snapshot(dut))
            if ((int(dut.uio_oe.value) >> 4) & 1) and ((int(dut.uio_out.value) >> 4) & 1) == 0:
                raise AssertionError("CS# asserted during load; " + snapshot(dut))

    watcher = cocotb.start_soon(watch_load())
    await driver.load_image(spi_image(sclk_hz, mode=mode))
    watcher.cancel()
    assert released, snapshot(dut)
    await wait_spi_running(dut, cpol=cpol)
    peripheral = SpiPeripheral(dut, mode=mode, delay_ns=delay_ns)
    checker = SpiMode0Checker(dut, sclk_hz=sclk_hz, mode=mode)
    peripheral.start()
    checker.start()
    return driver, peripheral, checker


async def stop_spi(peripheral, checker) -> None:
    peripheral.stop()
    checker.stop()


async def spi_transfer(dut, driver, peripheral, checker, logical_tx: int, logical_rx: int):
    from spi import reverse8

    peripheral.set_response(logical_rx)
    before = len(checker.transactions)
    tx_task = cocotb.start_soon(driver.tx_byte(reverse8(logical_tx)))
    await checker.wait_transactions(before + 1, SPI_TIMEOUT_NS)
    await tx_task
    checker.expect_logical_mosi(before, logical_tx)
    raw_rx = await driver.rx_byte()
    logical_seen = independent_reverse8(raw_rx)
    assert logical_seen == logical_rx, (
        f"SPI RX logical 0x{logical_seen:02x}, expected 0x{logical_rx:02x}; "
        + snapshot(dut)
    )
    assert checker.transactions[before].logical_miso == logical_rx, (
        f"wire MISO 0x{checker.transactions[before].logical_miso:02x}, "
        f"expected 0x{logical_rx:02x}; " + snapshot(dut)
    )
    return raw_rx


@cocotb.test()
async def test_spi_s01_s02_init_and_starvation(dut):
    """S01/S02: released load pins, idle Mode 0 enables, no clock without TX."""
    driver, peripheral, checker = await start_spi(dut)
    idle_ns = 4_000.0
    elapsed = 0.0
    while elapsed < idle_ns:
        await FallingEdge(dut.clk)
        check_spi_host_pins(dut)
        assert int(dut.uio_oe.value) == 0x5E, snapshot(dut)
        pins = (int(dut.uio_out.value) >> 2) & 0xF
        assert (pins & 0b0100), "CS# low during TX starvation; " + snapshot(dut)
        assert ((pins >> 1) & 1) == 0, "SCLK high during TX starvation; " + snapshot(dut)
        assert rx_valid(dut) == 0, snapshot(dut)
        elapsed += CLK_NS
    assert checker.transactions == []
    assert not checker.saw_cs_assert
    await stop_spi(peripheral, checker)
    assert driver.mode == "run"


@cocotb.test()
async def test_spi_s03_s10_directed_mode0(dut):
    """S03-S10: directed Mode 0 payloads, timing, duplex and bit boundaries."""
    driver, peripheral, checker = await start_spi(dut)
    for logical_tx, logical_rx in SPI_PAIRS:
        await spi_transfer(dut, driver, peripheral, checker, logical_tx, logical_rx)
        await FallingEdge(dut.clk)
        pins = (int(dut.uio_out.value) >> 2) & 0xF
        assert (pins & 0b0100), snapshot(dut)
        assert ((pins >> 1) & 1) == 0, snapshot(dut)
    assert len(checker.transactions) == len(SPI_PAIRS)
    await stop_spi(peripheral, checker)


@cocotb.test()
async def test_spi_s11_peripheral_delay(dut):
    """S11: Mode 0 transfers tolerate directed MISO response delays."""
    first = True
    driver = peripheral = checker = None
    for delay_ns in (0.0, 20.0, 60.0, 100.0):
        if first:
            driver, peripheral, checker = await start_spi(dut, delay_ns=delay_ns)
            first = False
        else:
            await stop_spi(peripheral, checker)
            dut.rst_n.value = 0
            await ClockCycles(dut.clk, 3)
            driver, peripheral, checker = await start_spi(
                dut, delay_ns=delay_ns, start_clock_first=False
            )
        await spi_transfer(dut, driver, peripheral, checker, 0xC3, 0x69)
        await spi_transfer(dut, driver, peripheral, checker, 0x96, 0x37)
    await stop_spi(peripheral, checker)


@cocotb.test()
async def test_spi_s12_s13_consecutive_and_backpressure(dut):
    """S12/S13: consecutive bytes, unread RX, and a blocked later push."""
    from spi import reverse8

    driver, peripheral, checker = await start_spi(dut)
    payloads = [0x12, 0x34, 0x56, 0x78]
    responses = [0xA1, 0xB2, 0xC3, 0xD4]
    received: list[int] = []

    async def reader() -> None:
        for expected in responses:
            raw = await driver.rx_byte()
            got = independent_reverse8(raw)
            received.append(got)
            assert got == expected, snapshot(dut)

    reader_task = cocotb.start_soon(reader())
    for logical_tx, logical_rx in zip(payloads, responses):
        peripheral.queue_response(logical_rx)
        await driver.tx_byte(reverse8(logical_tx))
    await checker.wait_transactions(len(payloads), SPI_TIMEOUT_NS)
    await reader_task
    assert received == responses
    for index, logical_tx in enumerate(payloads):
        checker.expect_logical_mosi(index, logical_tx)
        assert checker.transactions[index].logical_miso == responses[index]
    await stop_spi(peripheral, checker)

    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    driver, peripheral, checker = await start_spi(dut, start_clock_first=False)
    peripheral.set_response(0x11)
    await driver.tx_byte(reverse8(0xA5))
    await checker.wait_transactions(1, SPI_TIMEOUT_NS)
    timeout = 0.0
    while timeout <= SPI_TIMEOUT_NS and rx_valid(dut) == 0:
        await FallingEdge(dut.clk)
        timeout += CLK_NS
    assert rx_valid(dut) == 1, snapshot(dut)
    first_raw = int(dut.uo_out.value)
    assert independent_reverse8(first_raw) == 0x11, snapshot(dut)

    peripheral.set_response(0x22)
    await driver.tx_byte(reverse8(0x3C))
    await checker.wait_transactions(2, SPI_TIMEOUT_NS)
    checker.expect_logical_mosi(1, 0x3C)
    assert checker.transactions[1].logical_miso == 0x22
    hold = 0.0
    while hold < 2_000.0:
        await FallingEdge(dut.clk)
        assert rx_valid(dut) == 1, snapshot(dut)
        assert int(dut.uo_out.value) == first_raw, snapshot(dut)
        pins = (int(dut.uio_out.value) >> 2) & 0xF
        assert (pins & 0b0100), "CS# remained low after the second byte; " + snapshot(dut)
        hold += CLK_NS

    peripheral.set_response(0x33)
    third = cocotb.start_soon(driver.tx_byte(reverse8(0x5A)))
    blocked = 0.0
    while blocked < 3_000.0:
        await FallingEdge(dut.clk)
        assert len(checker.transactions) == 2, "third transaction started while push blocked"
        pins = (int(dut.uio_out.value) >> 2) & 0xF
        assert (pins & 0b0100), snapshot(dut)
        assert ((pins >> 1) & 1) == 0, snapshot(dut)
        blocked += CLK_NS
    first = await driver.rx_byte()
    assert first == first_raw, snapshot(dut)
    second = await driver.rx_byte()
    assert independent_reverse8(second) == 0x22, snapshot(dut)
    await checker.wait_transactions(3, SPI_TIMEOUT_NS)
    await third
    third_raw = await driver.rx_byte()
    assert independent_reverse8(third_raw) == 0x33, snapshot(dut)
    checker.expect_logical_mosi(2, 0x5A)
    await stop_spi(peripheral, checker)


@cocotb.test()
async def test_spi_s14_reset_during_transfer(dut):
    """S14: reset aborts an active transfer and reload restores Mode 0."""
    from spi import reverse8

    driver, peripheral, checker = await start_spi(dut)
    peripheral.set_response(0x5A)
    tx_task = cocotb.start_soon(driver.tx_byte(reverse8(0xC3)))
    waited = 0.0
    saw_cs = False
    while waited <= SPI_TIMEOUT_NS:
        await FallingEdge(dut.clk)
        pins = (int(dut.uio_out.value) >> 2) & 0xF
        oe = (int(dut.uio_oe.value) >> 2) & 0xF
        if oe == 0b0111 and (pins & 0b0100) == 0:
            saw_cs = True
            break
        waited += CLK_NS
    assert saw_cs, "CS# did not assert before mid-transfer reset; " + snapshot(dut)
    await ClockCycles(dut.clk, 8)
    assert rx_valid(dut) == 0, "partial SPI byte published before reset; " + snapshot(dut)
    dut.rst_n.value = 0
    tx_task.cancel()
    await ClockCycles(dut.clk, 3)
    assert int(dut.uio_oe.value) == 0x42, snapshot(dut)
    assert int(dut.uio_oe.value) & 0x3C == 0, snapshot(dut)
    assert rx_valid(dut) == 0, snapshot(dut)
    assert int(dut.uo_out.value) == 0, snapshot(dut)
    await stop_spi(peripheral, checker)
    driver, peripheral, checker = await start_spi(dut, start_clock_first=False)
    await spi_transfer(dut, driver, peripheral, checker, 0x3C, 0x81)
    await stop_spi(peripheral, checker)


@cocotb.test()
async def test_spi_s15_frequency_variation(dut):
    """S15: the same Mode 0 program operates at 2.5 MHz and 1.25 MHz."""
    driver, peripheral, checker = await start_spi(dut, 2_500_000)
    await spi_transfer(dut, driver, peripheral, checker, 0x96, 0x37)
    await spi_transfer(dut, driver, peripheral, checker, 0x01, 0x80)
    await stop_spi(peripheral, checker)

    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    driver, peripheral, checker = await start_spi(dut, 1_250_000, start_clock_first=False)
    await spi_transfer(dut, driver, peripheral, checker, 0x96, 0x37)
    await spi_transfer(dut, driver, peripheral, checker, 0x80, 0x01)
    await spi_transfer(dut, driver, peripheral, checker, 0xC3, 0x69)
    await stop_spi(peripheral, checker)


async def reload_spi(dut, peripheral, checker, mode: int, sclk_hz: int = 2_500_000, delay_ns: float = 0.0):
    await stop_spi(peripheral, checker)
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    return await start_spi(
        dut,
        sclk_hz=sclk_hz,
        delay_ns=delay_ns,
        start_clock_first=False,
        mode=mode,
    )


@cocotb.test()
async def test_spi_modes_1_3_directed(dut):
    """Modes 1-3 directed payloads, polarity, duplex and both frequencies."""
    first = True
    driver = peripheral = checker = None
    for mode in (1, 2, 3):
        for sclk_hz in (2_500_000, 1_250_000):
            if first:
                driver, peripheral, checker = await start_spi(dut, sclk_hz=sclk_hz, mode=mode)
                first = False
            else:
                driver, peripheral, checker = await reload_spi(
                    dut, peripheral, checker, mode=mode, sclk_hz=sclk_hz
                )
            payloads = SPI_PAIRS if sclk_hz == 2_500_000 else ((0x96, 0x37), (0xC3, 0x69), (0x01, 0x80))
            for logical_tx, logical_rx in payloads:
                await spi_transfer(dut, driver, peripheral, checker, logical_tx, logical_rx)
            cpol = mode >> 1
            pins = (int(dut.uio_out.value) >> 2) & 0xF
            assert (pins & 0b0100), snapshot(dut)
            assert ((pins >> 1) & 1) == cpol, snapshot(dut)
    await stop_spi(peripheral, checker)


@cocotb.test()
async def test_spi_modes_1_3_delay_backpressure_reset(dut):
    """Modes 1-3 delays, consecutive bytes, backpressure and mid-transfer reset."""
    from spi import mode_info, reverse8

    driver, peripheral, checker = await start_spi(dut, delay_ns=20.0, mode=1)
    await spi_transfer(dut, driver, peripheral, checker, 0xC3, 0x69)
    driver, peripheral, checker = await reload_spi(dut, peripheral, checker, mode=3, delay_ns=100.0)
    await spi_transfer(dut, driver, peripheral, checker, 0x96, 0x37)

    driver, peripheral, checker = await reload_spi(dut, peripheral, checker, mode=2)
    peripheral.set_response(0x11)
    await driver.tx_byte(reverse8(0xA5))
    await checker.wait_transactions(1, SPI_TIMEOUT_NS)
    timeout = 0.0
    while timeout <= SPI_TIMEOUT_NS and rx_valid(dut) == 0:
        await FallingEdge(dut.clk)
        timeout += CLK_NS
    first_raw = int(dut.uo_out.value)
    peripheral.set_response(0x22)
    await driver.tx_byte(reverse8(0x3C))
    await checker.wait_transactions(2, SPI_TIMEOUT_NS)
    assert int(dut.uo_out.value) == first_raw, snapshot(dut)
    first = await driver.rx_byte()
    second = await driver.rx_byte()
    assert independent_reverse8(first) == 0x11, snapshot(dut)
    assert independent_reverse8(second) == 0x22, snapshot(dut)

    driver, peripheral, checker = await reload_spi(dut, peripheral, checker, mode=1)
    peripheral.set_response(0x5A)
    tx_task = cocotb.start_soon(driver.tx_byte(reverse8(0xC3)))
    waited = 0.0
    saw_cs = False
    while waited <= SPI_TIMEOUT_NS:
        await FallingEdge(dut.clk)
        pins = (int(dut.uio_out.value) >> 2) & 0xF
        oe = (int(dut.uio_oe.value) >> 2) & 0xF
        if oe == 0b0111 and (pins & 0b0100) == 0:
            saw_cs = True
            break
        waited += CLK_NS
    assert saw_cs, snapshot(dut)
    await ClockCycles(dut.clk, 8)
    dut.rst_n.value = 0
    tx_task.cancel()
    await ClockCycles(dut.clk, 3)
    assert int(dut.uio_oe.value) == 0x42, snapshot(dut)
    await stop_spi(peripheral, checker)
    driver, peripheral, checker = await start_spi(dut, start_clock_first=False, mode=1)
    await spi_transfer(dut, driver, peripheral, checker, 0x3C, 0x81)
    assert int(mode_info(1)["cpha"]) == 1
    await stop_spi(peripheral, checker)
