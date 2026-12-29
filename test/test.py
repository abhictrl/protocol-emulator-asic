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


I2C_TIMEOUT_NS = 800_000.0
I2C_IDLE_OE = 0x66
I2C_DIRECTED = (
    (0x50, 0x96),
    (0x08, 0x00),
    (0x77, 0xFF),
    (0x2A, 0x55),
    (0x55, 0xAA),
    (0x13, 0x01),
    (0x6C, 0x80),
    (0x3C, 0xC3),
)


def i2c_image(scl_hz: int) -> bytes:
    from i2c import load_image

    image = load_image(scl_hz)
    assert len(image) == 66, f"I2C image length {len(image)}"
    return image


def i2c_host_bytes(address: int, payload: int) -> tuple[int, int]:
    return independent_reverse8((address << 1) | 0), independent_reverse8(payload)


def check_i2c_host_pins(dut) -> None:
    assert int(dut.uio_oe.value) & 0x81 == 0, snapshot(dut)
    assert int(dut.uio_oe.value) & 0x42 == 0x42, snapshot(dut)


def resolve_i2c_levels(dut) -> tuple[int, int]:
    from i2c_target import resolve_bus

    snap = resolve_bus(dut)
    return snap["sda"], snap["scl"]


async def wait_i2c_running(dut, timeout_clks: int = 80) -> None:
    for _ in range(timeout_clks):
        await FallingEdge(dut.clk)
        check_i2c_host_pins(dut)
        if int(dut.uio_oe.value) & 0x3C:
            if int(dut.uio_oe.value) != I2C_IDLE_OE:
                raise AssertionError("I2C running uio_oe is not 0x66; " + snapshot(dut))
            sda, scl = resolve_i2c_levels(dut)
            if sda != 1 or scl != 1:
                raise AssertionError("I2C idle bus is not pulled high; " + snapshot(dut))
            return
    raise AssertionError("I2C protocol pins were not driven; " + snapshot(dut))


async def start_i2c(
    dut,
    scl_hz: int = 100_000,
    address: int = 0x50,
    ack_address: bool = True,
    ack_data: bool = True,
    ack_delay_ns: float = 0.0,
    sda_rise_ns: float = 0.0,
    scl_rise_ns: float = 0.0,
    image: bytes | None = None,
    start_clock_first: bool = True,
):
    from i2c_checker import I2cChecker
    from i2c_target import I2cTarget, set_i2c_inputs

    if start_clock_first:
        await start_clock(dut)
    set_i2c_inputs(dut, 1, 1)
    driver = HostDriver(
        CocotbPins(dut),
        HostTiming(timeout_ns=I2C_TIMEOUT_NS, startup_clocks=STARTUP_CLOCKS),
    )
    await driver.reset_and_startup()
    set_i2c_inputs(dut, 1, 1)
    check_i2c_host_pins(dut)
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

    watcher = cocotb.start_soon(watch_load())
    await driver.load_image(i2c_image(scl_hz) if image is None else image)
    watcher.cancel()
    assert released, snapshot(dut)
    await wait_i2c_running(dut)
    target = I2cTarget(
        dut,
        address=address,
        ack_address=ack_address,
        ack_data=ack_data,
        ack_delay_ns=ack_delay_ns,
        sda_rise_ns=sda_rise_ns,
        scl_rise_ns=scl_rise_ns,
    )
    checker = I2cChecker(scl_hz)
    target.start()
    return driver, target, checker


async def stop_i2c(target) -> None:
    target.stop()


async def wait_i2c_transactions(target, count: int, timeout_ns: float = I2C_TIMEOUT_NS) -> None:
    waited = 0.0
    while waited <= timeout_ns:
        if len(target.transactions) >= count:
            return
        await FallingEdge(target.dut.clk)
        waited += CLK_NS
    raise AssertionError(f"I2C transaction {count} did not complete")


async def i2c_write(dut, driver, target, address: int, payload: int) -> int:
    raw_addr, raw_payload = i2c_host_bytes(address, payload)
    before = len(target.transactions)
    await driver.tx_byte(raw_addr)
    await driver.tx_byte(raw_payload)
    await wait_i2c_transactions(target, before + 1)
    return await driver.rx_byte()


@cocotb.test()
async def test_i2c_i01_reset_init_and_loading(dut):
    """I01: host ownership, released load pins, idle pull-ups, no START before address."""
    from i2c_target import set_i2c_inputs

    for scl_hz in (100_000, 400_000):
        driver, target, checker = await start_i2c(dut, scl_hz=scl_hz, start_clock_first=(scl_hz == 100_000))
        check_i2c_host_pins(dut)
        assert int(dut.uio_oe.value) == I2C_IDLE_OE, snapshot(dut)
        elapsed = 0.0
        while elapsed < 20_000.0:
            await FallingEdge(dut.clk)
            sda, scl = resolve_i2c_levels(dut)
            assert sda == 1 and scl == 1, snapshot(dut)
            assert len(target.transactions) == 0
            elapsed += CLK_NS
        checker.check_open_drain(target.samples)
        await stop_i2c(target)
        if scl_hz == 100_000:
            dut.rst_n.value = 0
            await ClockCycles(dut.clk, 3)
            set_i2c_inputs(dut, 1, 1)


@cocotb.test()
async def test_i2c_i02_directed_writes(dut):
    """I02: directed writes, independent host encodings, 18 clocks, status 00."""
    from i2c_checker import reconstruct_transactions

    first = True
    driver = target = checker = None
    for scl_hz in (100_000, 400_000):
        if first:
            driver, target, checker = await start_i2c(dut, scl_hz=scl_hz)
            first = False
        else:
            await stop_i2c(target)
            dut.rst_n.value = 0
            await ClockCycles(dut.clk, 3)
            driver, target, checker = await start_i2c(
                dut, scl_hz=scl_hz, start_clock_first=False
            )
        for address, payload in I2C_DIRECTED:
            target.configure(address=address, ack_address=True, ack_data=True)
            before = len(target.transactions)
            raw_addr, raw_payload = i2c_host_bytes(address, payload)
            if (address, payload) == (0x50, 0x96):
                assert (raw_addr, raw_payload) == (0x05, 0x69)
            status = await i2c_write(dut, driver, target, address, payload)
            assert (status >> 6) == 0b00, snapshot(dut)
            frames = reconstruct_transactions(target.samples)
            checker.check_write(
                target.samples,
                address=address,
                payload=payload,
                ack_address=True,
                ack_data=True,
                require_nominal=True,
                frame_index=before,
            )
            assert frames[before]["bytes"] == [(address << 1) | 0, payload]
    await stop_i2c(target)


@cocotb.test()
async def test_i2c_i03_address_nack(dut):
    """I03: address NACK, nine clocks, unused payload consumed, then success."""
    for scl_hz in (100_000, 400_000):
        driver, target, checker = await start_i2c(
            dut, scl_hz=scl_hz, ack_address=False, start_clock_first=(scl_hz == 100_000)
        )
        status = await i2c_write(dut, driver, target, 0x50, 0x96)
        assert (status >> 6) == 0b11, snapshot(dut)
        checker.check_write(
            target.samples,
            address=0x50,
            payload=None,
            ack_address=False,
            ack_data=True,
            require_nominal=True,
        )
        target.configure(ack_address=True, ack_data=True)
        status = await i2c_write(dut, driver, target, 0x50, 0x3C)
        assert (status >> 6) == 0b00, snapshot(dut)
        checker.check_write(
            target.samples,
            address=0x50,
            payload=0x3C,
            ack_address=True,
            ack_data=True,
            require_nominal=True,
            frame_index=1,
        )
        await stop_i2c(target)
        if scl_hz == 100_000:
            dut.rst_n.value = 0
            await ClockCycles(dut.clk, 3)


@cocotb.test()
async def test_i2c_i04_data_nack(dut):
    """I04: data NACK, 18 clocks, status 10, then success."""
    for scl_hz in (100_000, 400_000):
        driver, target, checker = await start_i2c(
            dut, scl_hz=scl_hz, ack_data=False, start_clock_first=(scl_hz == 100_000)
        )
        status = await i2c_write(dut, driver, target, 0x50, 0x96)
        assert (status >> 6) == 0b10, snapshot(dut)
        checker.check_write(
            target.samples,
            address=0x50,
            payload=0x96,
            ack_address=True,
            ack_data=False,
            require_nominal=True,
        )
        target.configure(ack_data=True)
        status = await i2c_write(dut, driver, target, 0x50, 0x11)
        assert (status >> 6) == 0b00, snapshot(dut)
        await stop_i2c(target)
        if scl_hz == 100_000:
            dut.rst_n.value = 0
            await ClockCycles(dut.clk, 3)


@cocotb.test()
async def test_i2c_i05_tx_starvation(dut):
    """I05: no START without address, payload stall holds SCL low, delayed unused payload."""
    for scl_hz in (100_000, 400_000):
        driver, target, checker = await start_i2c(
            dut, scl_hz=scl_hz, start_clock_first=(scl_hz == 100_000)
        )
        elapsed = 0.0
        while elapsed < 15_000.0:
            await FallingEdge(dut.clk)
            sda, scl = resolve_i2c_levels(dut)
            assert sda == 1 and scl == 1, snapshot(dut)
            elapsed += CLK_NS
        raw_addr, raw_payload = i2c_host_bytes(0x50, 0x96)
        await driver.tx_byte(raw_addr)
        waited = 0.0
        saw_ack_low = False
        while waited <= I2C_TIMEOUT_NS:
            await FallingEdge(dut.clk)
            sda, scl = resolve_i2c_levels(dut)
            if target.phase == "data" and scl == 0:
                saw_ack_low = True
                break
            waited += CLK_NS
        assert saw_ack_low, snapshot(dut)
        for _ in range(200):
            await FallingEdge(dut.clk)
            _, scl = resolve_i2c_levels(dut)
            assert scl == 0, "SCL left LOW during payload starvation; " + snapshot(dut)
        await driver.tx_byte(raw_payload)
        await wait_i2c_transactions(target, 1)
        status = await driver.rx_byte()
        assert (status >> 6) == 0b00, snapshot(dut)
        checker.check_write(
            target.samples,
            address=0x50,
            payload=0x96,
            ack_address=True,
            ack_data=True,
            require_nominal=False,
            allow_stretched_low=True,
        )

        await stop_i2c(target)
        dut.rst_n.value = 0
        await ClockCycles(dut.clk, 3)
        driver, target, checker = await start_i2c(
            dut, scl_hz=scl_hz, ack_address=False, start_clock_first=False
        )
        await driver.tx_byte(raw_addr)
        await wait_i2c_transactions(target, 1)
        await FallingEdge(dut.clk)
        sda, scl = resolve_i2c_levels(dut)
        assert sda == 1 and scl == 1, snapshot(dut)
        for _ in range(100):
            await FallingEdge(dut.clk)
            sda, scl = resolve_i2c_levels(dut)
            assert sda == 1 and scl == 1, snapshot(dut)
        await driver.tx_byte(raw_payload)
        status = await driver.rx_byte()
        assert (status >> 6) == 0b11, snapshot(dut)
        await stop_i2c(target)
        if scl_hz == 100_000:
            dut.rst_n.value = 0
            await ClockCycles(dut.clk, 3)


@cocotb.test()
async def test_i2c_i06_rx_backpressure(dut):
    """I06: unread data-NACK status stays stable while a later write completes."""
    first_run = True
    for scl_hz in (100_000, 400_000):
        driver, target, checker = await start_i2c(
            dut,
            scl_hz=scl_hz,
            ack_data=False,
            start_clock_first=first_run,
        )
        first_run = False
        raw_addr, raw_payload = i2c_host_bytes(0x50, 0x96)
        await driver.tx_byte(raw_addr)
        await driver.tx_byte(raw_payload)
        await wait_i2c_transactions(target, 1)
        timeout = 0.0
        while timeout <= I2C_TIMEOUT_NS and ((int(dut.uio_out.value) >> 6) & 1) == 0:
            await FallingEdge(dut.clk)
            timeout += CLK_NS
        first = int(dut.uo_out.value)
        assert (first >> 6) == 0b10, snapshot(dut)
        assert ((int(dut.uio_out.value) >> 6) & 1) == 1, snapshot(dut)

        target.configure(ack_data=True)
        raw_addr2, raw_payload2 = i2c_host_bytes(0x50, 0x3C)
        tx_task = cocotb.start_soon(driver.tx_byte(raw_addr2))
        await tx_task
        await driver.tx_byte(raw_payload2)
        waited = 0.0
        while waited <= I2C_TIMEOUT_NS and len(target.transactions) < 2:
            await FallingEdge(dut.clk)
            assert int(dut.uo_out.value) == first, snapshot(dut)
            assert ((int(dut.uio_out.value) >> 6) & 1) == 1, snapshot(dut)
            waited += CLK_NS
        assert len(target.transactions) >= 2, snapshot(dut)
        checker.check_write(
            target.samples,
            address=0x50,
            payload=0x96,
            ack_address=True,
            ack_data=False,
            require_nominal=True,
            frame_index=0,
        )
        checker.check_write(
            target.samples,
            address=0x50,
            payload=0x3C,
            ack_address=True,
            ack_data=True,
            require_nominal=True,
            frame_index=1,
        )
        await FallingEdge(dut.clk)
        for _ in range(200):
            await FallingEdge(dut.clk)
            assert int(dut.uo_out.value) == first, snapshot(dut)
            assert ((int(dut.uio_out.value) >> 6) & 1) == 1, snapshot(dut)
            sda, scl = resolve_i2c_levels(dut)
            assert sda == 1 and scl == 1, snapshot(dut)
        status1 = await driver.rx_byte()
        assert status1 == first
        assert (status1 >> 6) == 0b10, snapshot(dut)
        status2 = await driver.rx_byte()
        assert (status2 >> 6) == 0b00, snapshot(dut)
        await stop_i2c(target)
        if scl_hz == 100_000:
            dut.rst_n.value = 0
            await ClockCycles(dut.clk, 3)


@cocotb.test()
async def test_i2c_i07_consecutive_transactions(dut):
    """I07: mixed outcomes and wrap without reload; queue next address promptly."""
    for scl_hz in (100_000, 400_000):
        driver, target, checker = await start_i2c(
            dut, scl_hz=scl_hz, start_clock_first=(scl_hz == 100_000)
        )
        sequence = (
            (True, True, 0x11, 0b00),
            (False, True, 0x22, 0b11),
            (True, False, 0x33, 0b10),
            (True, True, 0x44, 0b00),
        )
        for index, (ack_address, ack_data, payload, code) in enumerate(sequence):
            target.configure(ack_address=ack_address, ack_data=ack_data)
            status = await i2c_write(dut, driver, target, 0x50, payload)
            assert (status >> 6) == code, snapshot(dut)
            checker.check_write(
                target.samples,
                address=0x50,
                payload=payload if ack_address else None,
                ack_address=ack_address,
                ack_data=ack_data,
                require_nominal=True,
                frame_index=index,
            )
        await stop_i2c(target)
        if scl_hz == 100_000:
            dut.rst_n.value = 0
            await ClockCycles(dut.clk, 3)


@cocotb.test()
async def test_i2c_i08_reset_recovery(dut):
    """I08: reset during transfer releases pins; reload completes a write."""
    driver, target, checker = await start_i2c(dut, scl_hz=100_000)
    raw_addr, raw_payload = i2c_host_bytes(0x50, 0x96)
    tx_task = cocotb.start_soon(driver.tx_byte(raw_addr))
    waited = 0.0
    saw_start = False
    while waited <= I2C_TIMEOUT_NS:
        await FallingEdge(dut.clk)
        sda, scl = resolve_i2c_levels(dut)
        if sda == 0 and scl == 1:
            saw_start = True
            break
        waited += CLK_NS
    assert saw_start, snapshot(dut)
    await ClockCycles(dut.clk, 20)
    dut.rst_n.value = 0
    tx_task.cancel()
    await ClockCycles(dut.clk, 3)
    assert int(dut.uio_oe.value) == 0x42, snapshot(dut)
    await stop_i2c(target)
    driver, target, checker = await start_i2c(dut, scl_hz=100_000, start_clock_first=False)
    status = await i2c_write(dut, driver, target, 0x50, 0x96)
    assert (status >> 6) == 0b00, snapshot(dut)
    checker.check_write(
        target.samples,
        address=0x50,
        payload=0x96,
        ack_address=True,
        ack_data=True,
        require_nominal=True,
    )
    await stop_i2c(target)


@cocotb.test()
async def test_i2c_i09_nonideal_bus(dut):
    """I09: independent rise delays and delayed ACK at both frequencies."""
    cases = (
        (100_000, 0.0, 0.0, 0.0),
        (100_000, 1000.0, 1000.0, 0.0),
        (100_000, 0.0, 1000.0, 0.0),
        (100_000, 1000.0, 0.0, 0.0),
        (100_000, 0.0, 0.0, 800.0),
        (400_000, 0.0, 0.0, 0.0),
        (400_000, 300.0, 300.0, 0.0),
        (400_000, 0.0, 300.0, 0.0),
        (400_000, 300.0, 0.0, 0.0),
        (400_000, 0.0, 0.0, 200.0),
    )
    first = True
    target = None
    for scl_hz, sda_rise, scl_rise, ack_delay in cases:
        if not first:
            await stop_i2c(target)
            dut.rst_n.value = 0
            await ClockCycles(dut.clk, 3)
        driver, target, checker = await start_i2c(
            dut,
            scl_hz=scl_hz,
            ack_delay_ns=ack_delay,
            sda_rise_ns=sda_rise,
            scl_rise_ns=scl_rise,
            start_clock_first=first,
        )
        first = False
        status = await i2c_write(dut, driver, target, 0x50, 0x96)
        assert (status >> 6) == 0b00, snapshot(dut)
        measured = checker.check_write(
            target.samples,
            address=0x50,
            payload=0x96,
            ack_address=True,
            ack_data=True,
            require_nominal=(sda_rise == 0.0 and scl_rise == 0.0 and ack_delay == 0.0),
        )
        target.configure(ack_address=False)
        status = await i2c_write(dut, driver, target, 0x50, 0x96)
        assert (status >> 6) == 0b11, snapshot(dut)
        checker.check_write(
            target.samples,
            address=0x50,
            payload=None,
            ack_address=False,
            ack_data=True,
            require_nominal=False,
            frame_index=1,
        )
        target.configure(ack_address=True, ack_data=False)
        status = await i2c_write(dut, driver, target, 0x50, 0x96)
        assert (status >> 6) == 0b10, snapshot(dut)
        checker.check_write(
            target.samples,
            address=0x50,
            payload=0x96,
            ack_address=True,
            ack_data=False,
            require_nominal=False,
            frame_index=2,
        )
        target.configure(ack_data=True)
        status = await i2c_write(dut, driver, target, 0x50, 0x3C)
        assert (status >> 6) == 0b00, snapshot(dut)
        from i2c_checker import reconstruct_transactions
        frames = reconstruct_transactions(target.samples)
        checker.check_write(
            target.samples,
            address=0x50,
            payload=0x96,
            ack_address=True,
            ack_data=True,
            require_nominal=False,
            next_start_ns=float(frames[1]["start_ns"]),
        )
        assert measured["transfer_count"] == 18
    await stop_i2c(target)


@cocotb.test()
async def test_i2c_short_ack_mutation(dut):
    """Integrated negative test: shortened final ACK delay is rejected."""
    from i2c_checker import I2cCheckError, reconstruct_transactions

    for scl_hz, old_delay in ((100_000, 22), (400_000, 7)):
        image = bytearray(i2c_image(scl_hz))
        offset = 2 + 2 * 15
        word = image[offset] | (image[offset + 1] << 8)
        word = (word & ~0x1F00) | (old_delay << 8)
        image[offset] = word & 0xFF
        image[offset + 1] = (word >> 8) & 0xFF
        driver, target, checker = await start_i2c(
            dut,
            scl_hz=scl_hz,
            image=bytes(image),
            start_clock_first=(scl_hz == 100_000),
        )
        status = await i2c_write(dut, driver, target, 0x50, 0x96)
        assert (status >> 6) == 0b00, snapshot(dut)
        frames = reconstruct_transactions(target.samples)
        measured = checker.measure_frame(frames[0], target.samples)
        data_ack = measured["clocks"][17]
        rejected = False
        message = ""
        try:
            checker.check_timing(measured, expect_clocks=18, require_nominal=True)
        except I2cCheckError as exc:
            rejected = True
            message = str(exc)
        assert rejected, "shortened final ACK was accepted"
        expected_short_high = 4800.0 if scl_hz == 100_000 else 900.0
        assert data_ack["role"] == "data_ack"
        assert abs(float(data_ack["high_ns"]) - expected_short_high) <= 20.0, data_ack
        assert "ACK HIGH" in message or "period" in message, message
        await stop_i2c(target)
        if scl_hz == 100_000:
            dut.rst_n.value = 0
            await ClockCycles(dut.clk, 3)


@cocotb.test()
async def test_i2c_starvation_short_low_mutation(dut):
    """Negative test: a 1200 ns LOW at 400 kHz is rejected during starvation."""
    from i2c_checker import I2cCheckError

    driver, target, checker = await start_i2c(dut, scl_hz=400_000)
    raw_addr, raw_payload = i2c_host_bytes(0x50, 0x96)
    await driver.tx_byte(raw_addr)
    waited = 0.0
    while waited <= I2C_TIMEOUT_NS:
        await FallingEdge(dut.clk)
        _, scl = resolve_i2c_levels(dut)
        if target.phase == "data" and scl == 0:
            break
        waited += CLK_NS
    for _ in range(80):
        await FallingEdge(dut.clk)
        _, scl = resolve_i2c_levels(dut)
        assert scl == 0, snapshot(dut)
    await driver.tx_byte(raw_payload)
    await wait_i2c_transactions(target, 1)
    status = await driver.rx_byte()
    assert (status >> 6) == 0b00, snapshot(dut)
    measured = checker.check_write(
        target.samples,
        address=0x50,
        payload=0x96,
        ack_address=True,
        ack_data=True,
        require_nominal=False,
        allow_stretched_low=True,
    )
    mutated = dict(measured)
    mutated["clocks"] = [dict(clock) for clock in measured["clocks"]]
    mutated["clocks"][9]["low_ns"] = 1200.0
    rejected = False
    message = ""
    try:
        checker.check_timing(
            mutated,
            expect_clocks=18,
            require_nominal=False,
            allow_stretched_low=True,
        )
    except I2cCheckError as exc:
        rejected = True
        message = str(exc)
    assert rejected, "1200 ns LOW during starvation was accepted"
    assert "LOW 1200" in message, message
    await stop_i2c(target)


PS2_TIMEOUT_NS = 40_000_000.0
PS2_BACKPRESSURE_NS = 40_000_000.0
PS2_DIRECTED = (0x00, 0xFF, 0x01, 0x80, 0x55, 0xAA, 0x96, 0x69, 0x1C, 0xF0, 0xE0)


def ps2_image() -> bytes:
    from ps2 import load_image

    image = load_image()
    assert len(image) == 66, f"PS/2 image length {len(image)}"
    return image


def check_ps2_host_pins(dut) -> None:
    assert int(dut.uio_oe.value) & 0x81 == 0, snapshot(dut)
    assert int(dut.uio_oe.value) & 0x42 == 0x42, snapshot(dut)


async def start_ps2(
    dut,
    image: bytes | None = None,
    phase_ns: float = 0.0,
    start_clock_first: bool = True,
    timeout_ns: float = PS2_TIMEOUT_NS,
):
    from ps2_checker import Ps2Checker
    from ps2_device import Ps2Device, set_ps2_inputs

    if start_clock_first:
        await start_clock(dut)
    set_ps2_inputs(dut, 1, 1)
    driver = HostDriver(
        CocotbPins(dut),
        HostTiming(timeout_ns=timeout_ns, startup_clocks=STARTUP_CLOCKS),
    )
    await driver.reset_and_startup()
    set_ps2_inputs(dut, 1, 1)
    check_ps2_host_pins(dut)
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

    watcher = cocotb.start_soon(watch_load())
    loaded = ps2_image() if image is None else image
    assert len(loaded) == 66
    await driver.load_image(loaded)
    watcher.cancel()
    assert released, snapshot(dut)
    assert driver.completed_loads == 66
    device = Ps2Device(dut, phase_ns=phase_ns)
    checker = Ps2Checker(dut)
    device.start()
    checker.start()
    return driver, device, checker


async def stop_ps2(device, checker) -> None:
    checker.raise_if_failed()
    device.stop()
    checker.stop()


async def wait_ps2_publications(checker, count: int, timeout_ns: float = PS2_TIMEOUT_NS) -> None:
    waited = 0.0
    while waited <= timeout_ns:
        checker.raise_if_failed()
        if len(checker.publications) >= count:
            return
        await FallingEdge(checker.dut.clk)
        waited += CLK_NS
    raise AssertionError(
        f"PS/2 publications {checker.publications} did not reach {count}; " + snapshot(checker.dut)
    )


async def wait_ps2_frames(device, count: int, timeout_ns: float = PS2_TIMEOUT_NS) -> None:
    waited = 0.0
    while waited <= timeout_ns:
        if device.completed >= count:
            return
        await FallingEdge(device.dut.clk)
        waited += CLK_NS
    raise AssertionError(f"PS/2 device completed {device.completed} frames, expected {count}")


async def retire_ps2(driver, checker, expected: int) -> int:
    value = await driver.rx_byte()
    checker.raise_if_failed()
    assert value == expected, f"retired 0x{value:02x}, expected 0x{expected:02x}"
    return value


def check_malformed_stop_data_release(samples, hold_ns: float) -> None:
    """LOW stop DATA must remain LOW through the final CLK rise, then release."""
    rises = 0
    prev_clk = 1
    prev_data = 1
    data_release_ns: float | None = None
    stop_rise_ns: float | None = None
    stop_data = 1
    for sample in samples:
        clk = int(sample["clk"])
        data = int(sample["data"])
        stamp = float(sample["time_ns"])
        if prev_clk == 0 and clk == 1:
            rises += 1
            if rises % 11 == 0:
                stop_rise_ns = stamp
                stop_data = data
                data_release_ns = None
        if (
            stop_rise_ns is not None
            and data_release_ns is None
            and prev_data == 0
            and data == 1
            and stamp + 1e-9 >= stop_rise_ns
        ):
            data_release_ns = stamp
        prev_clk = clk
        prev_data = data
    assert stop_rise_ns is not None, "malformed-stop frame had no final CLK rise"
    assert stop_data == 0, "LOW stop bit was released at the final CLK rise"
    assert data_release_ns is not None, "LOW stop DATA did not release after the final CLK rise"
    delay = data_release_ns - stop_rise_ns
    assert delay + 1e-9 >= hold_ns - 40.0, (
        f"LOW stop DATA released after {delay} ns, configured hold {hold_ns} ns"
    )
    cocotb.log.info(
        "malformed-stop DATA hold: rise=%.3f ns release=%.3f ns delay=%.3f ns configured=%.3f ns",
        stop_rise_ns,
        data_release_ns,
        delay,
        hold_ns,
    )


async def collect_ps2_bytes(driver, checker, count: int, timeout_ns: float = PS2_TIMEOUT_NS) -> list[int]:
    got: list[int] = []
    waited = 0.0
    while len(got) < count:
        checker.raise_if_failed()
        if int(checker.dut.uio_out.value) & 0x40:
            got.append(await driver.rx_byte())
            checker.raise_if_failed()
            continue
        if waited > max(timeout_ns, count * 3_000_000.0):
            raise AssertionError(
                f"retired {got} of {count} PS/2 bytes; " + snapshot(checker.dut)
            )
        await FallingEdge(checker.dut.clk)
        waited += CLK_NS
    return got


@cocotb.test()
async def test_ps2_p01_reset_load_idle(dut):
    """P01: load the canonical image, idle released lines, no spurious RX."""
    from ps2_device import set_ps2_inputs

    driver, device, checker = await start_ps2(dut)
    assert driver.completed_loads == 66
    for _ in range(200):
        await FallingEdge(dut.clk)
        checker.raise_if_failed()
        assert int(dut.uio_oe.value) == 0x42, snapshot(dut)
        assert int(dut.uio_oe.value) & 0x3C == 0, snapshot(dut)
    checker.check_no_publication()
    assert int(dut.uo_out.value) == 0, snapshot(dut)
    set_ps2_inputs(dut, 1, 1)
    await stop_ps2(device, checker)


@cocotb.test()
async def test_ps2_p02_p03_valid_reception(dut):
    """P02/P03: representative payloads and legal clock timing."""
    from ps2_checker import reconstruct_frames
    from ps2_device import Ps2Frame, odd_parity_bit

    cases = (
        {"high_ns": 30_000.0, "low_ns": 30_000.0, "setup_ns": 5_000.0, "phase_ns": 0.0},
        {"high_ns": 50_000.0, "low_ns": 50_000.0, "setup_ns": 25_000.0, "phase_ns": 7.0},
        {"high_ns": 30_000.0, "low_ns": 50_000.0, "setup_ns": 8_000.0, "phase_ns": 3.5},
        {"high_ns": 50_000.0, "low_ns": 30_000.0, "setup_ns": 20_000.0, "phase_ns": 11.0},
    )
    first = True
    for case in cases:
        driver, device, checker = await start_ps2(
            dut,
            phase_ns=case["phase_ns"],
            start_clock_first=first,
        )
        first = False
        for payload in PS2_DIRECTED:
            device.offer(
                Ps2Frame(
                    payload,
                    high_ns=case["high_ns"],
                    low_ns=case["low_ns"],
                    setup_ns=case["setup_ns"],
                )
            )
        retired = await collect_ps2_bytes(driver, checker, len(PS2_DIRECTED))
        assert retired == list(PS2_DIRECTED)
        await wait_ps2_frames(device, len(PS2_DIRECTED), timeout_ns=PS2_TIMEOUT_NS)
        frames = reconstruct_frames(checker.samples)
        valid = [frame for frame in frames if frame["valid"]]
        assert [int(frame["payload"]) for frame in valid] == list(PS2_DIRECTED)
        for frame in valid:
            assert int(frame["parity"]) == odd_parity_bit(int(frame["payload"]))
            checker.check_device_timing(frame)
        checker.check_publications(list(PS2_DIRECTED))
        await stop_ps2(device, checker)
        dut.rst_n.value = 0
        await ClockCycles(dut.clk, 3)


@cocotb.test()
async def test_ps2_p04_p08_reject_and_recover(dut):
    """P04-P08: malformed frames publish nothing and recover without reload."""
    from ps2_device import Ps2Frame, odd_parity_bit

    driver, device, checker = await start_ps2(dut)
    sequence = (
        (Ps2Frame(0xA5, start=1), None),
        (Ps2Frame(0x11), 0x11),
        (Ps2Frame(0x00, parity=1 - odd_parity_bit(0x00)), None),
        (Ps2Frame(0x22), 0x22),
        (Ps2Frame(0x01, parity=1 - odd_parity_bit(0x01)), None),
        (Ps2Frame(0x33), 0x33),
        (Ps2Frame(0x3C, stop=0, data_after_rise_ns=5_000.0), None),
        (Ps2Frame(0x44), 0x44),
        (Ps2Frame(0x5A, start=1, stop=0), None),
        (Ps2Frame(0x55), 0x55),
    )
    expected: list[int] = []
    offered = 0
    for frame, recover in sequence:
        device.offer(frame)
        offered += 1
        await wait_ps2_frames(device, offered)
        if recover is None:
            if frame.stop == 0:
                waited = 0.0
                while waited <= frame.data_after_rise_ns + 1_000.0:
                    await FallingEdge(dut.clk)
                    waited += CLK_NS
                check_malformed_stop_data_release(checker.samples, frame.data_after_rise_ns)
            for _ in range(400):
                await FallingEdge(dut.clk)
                checker.raise_if_failed()
                assert checker.publications == expected, checker.publications
                assert int(dut.uio_out.value) & 0x40 == 0, snapshot(dut)
                assert int(dut.uio_oe.value) == 0x42, snapshot(dut)
        else:
            expected.append(recover)
            await wait_ps2_publications(checker, len(expected))
            await retire_ps2(driver, checker, recover)
            checker.check_publications(expected)
    checker.check_publications(expected)
    await stop_ps2(device, checker)


@cocotb.test()
async def test_ps2_p09_consecutive_mixed(dut):
    """P09: mixed valid and invalid frames with deterministic randomized timing."""
    import random

    from ps2_device import Ps2Frame, odd_parity_bit

    rng = random.Random(20261228)
    driver, device, checker = await start_ps2(dut, phase_ns=5.0)
    expected: list[int] = []
    frames = []
    for index, payload in enumerate((0x10, 0x21, 0x32, 0x43, 0x54, 0x65, 0x76, 0x87)):
        high = rng.uniform(30_000.0, 50_000.0)
        low = rng.uniform(30_000.0, 50_000.0)
        setup = rng.uniform(5_000.0, min(25_000.0, high - 5_000.0))
        if index % 3 == 0:
            frames.append(Ps2Frame(payload, start=1, high_ns=high, low_ns=low, setup_ns=setup))
        elif index % 3 == 1:
            frames.append(
                Ps2Frame(
                    payload,
                    parity=1 - odd_parity_bit(payload),
                    high_ns=high,
                    low_ns=low,
                    setup_ns=setup,
                )
            )
        else:
            frames.append(Ps2Frame(payload, high_ns=high, low_ns=low, setup_ns=setup))
            expected.append(payload)
    frames.append(Ps2Frame(0x96, stop=0, high_ns=30_000.0, low_ns=30_000.0, setup_ns=5_000.0))
    frames.append(Ps2Frame(0x69, high_ns=30_000.0, low_ns=30_000.0, setup_ns=5_000.0))
    expected.append(0x69)
    for frame in frames:
        device.offer(frame)
    retired = await collect_ps2_bytes(driver, checker, len(expected))
    assert retired == expected
    await wait_ps2_frames(device, len(frames), timeout_ns=PS2_TIMEOUT_NS)
    checker.check_publications(expected)
    await stop_ps2(device, checker)


@cocotb.test()
async def test_ps2_p10_p16_backpressure(dut):
    """P10/P16: unread RX, blocked PUSH, prolonged ACK, ordered retirement."""
    from ps2_checker import MIN_INHIBIT_NS
    from ps2_device import Ps2Frame

    driver, device, checker = await start_ps2(dut, timeout_ns=PS2_BACKPRESSURE_NS)
    payloads = (0x11, 0x22, 0x33, 0x44)
    for payload in payloads:
        device.offer(Ps2Frame(payload, high_ns=30_000.0, low_ns=30_000.0, setup_ns=5_000.0))
    await wait_ps2_publications(checker, 1, timeout_ns=PS2_BACKPRESSURE_NS)
    first = int(dut.uo_out.value)
    assert first == 0x11, snapshot(dut)
    assert checker.publications == [0x11]
    waited = 0.0
    while waited <= PS2_BACKPRESSURE_NS and len(checker.oe_rises) < 2:
        await FallingEdge(dut.clk)
        checker.raise_if_failed()
        assert int(dut.uio_out.value) & 0x40, snapshot(dut)
        assert int(dut.uo_out.value) == 0x11, snapshot(dut)
        waited += CLK_NS
    assert len(checker.oe_rises) >= 2, snapshot(dut)
    second_inhibit = checker.oe_rises[1]
    hold_until = second_inhibit + MIN_INHIBIT_NS + 2_500_000.0
    while float(get_sim_time(unit="ns")) < hold_until:
        await FallingEdge(dut.clk)
        checker.raise_if_failed()
        assert int(dut.uio_out.value) & 0x40, snapshot(dut)
        assert int(dut.uo_out.value) == 0x11, snapshot(dut)
        assert checker.publications == [0x11]
        assert int(dut.uio_oe.value) == 0x4A, snapshot(dut)
        assert ((int(dut.uio_out.value) >> 3) & 1) == 0, snapshot(dut)
    assert device.completed >= 2
    assert len(device.started) == 2
    oe_now = float(get_sim_time(unit="ns")) - second_inhibit
    assert oe_now + 20.0 >= MIN_INHIBIT_NS + 2_500_000.0
    # Acknowledgment HIGH withdraws rx_valid, but it is not full retirement.
    # The unread engine byte must not be replaced while rx_ack remains HIGH.
    driver.uio.set_host_bits(1 << 7, 1 << 7)
    waited = 0.0
    while waited <= PS2_BACKPRESSURE_NS and int(dut.uio_out.value) & 0x40:
        await FallingEdge(dut.clk)
        waited += CLK_NS
    assert int(dut.uio_out.value) & 0x40 == 0, snapshot(dut)
    for _ in range(200):
        await FallingEdge(dut.clk)
        checker.raise_if_failed()
        assert checker.publications == [0x11]
        assert int(dut.uo_out.value) == 0x11, snapshot(dut)
        assert int(dut.uio_oe.value) == 0x4A, snapshot(dut)
        assert int(dut.uio_out.value) & 0x40 == 0, snapshot(dut)
    driver.uio.set_host_bits(1 << 7, 0)
    await wait_ps2_publications(checker, 2, timeout_ns=PS2_BACKPRESSURE_NS)
    assert checker.publications[:2] == [0x11, 0x22]
    assert int(dut.uo_out.value) == 0x22, snapshot(dut)
    retired = [0x11]
    for payload in payloads[1:]:
        await retire_ps2(driver, checker, payload)
        retired.append(payload)
    await wait_ps2_frames(device, 4, timeout_ns=PS2_BACKPRESSURE_NS)
    checker.check_publications(list(payloads))
    assert retired == list(payloads)
    ack_high = [float(sample["time_ns"]) for sample in checker.samples if int(sample["rx_ack"])]
    rx_valid_falls = []
    prev_valid = 0
    for sample in checker.samples:
        valid = int(sample["rx_valid"])
        if prev_valid and not valid:
            rx_valid_falls.append(float(sample["time_ns"]))
        prev_valid = valid
    pub_times = []
    prev_valid = 0
    for sample in checker.samples:
        valid = int(sample["rx_valid"])
        if valid and not prev_valid:
            pub_times.append((float(sample["time_ns"]), int(sample["uo_out"])))
        prev_valid = valid
    cocotb.log.info(
        "PS/2 backpressure trace: pubs=%s pub_times=%s oe_rises=%s oe_falls=%s started=%s valid_withdrawals=%s ack_high_first=%s rx_valid_falls=%s",
        checker.publications,
        pub_times,
        checker.oe_rises,
        checker.oe_falls,
        device.started,
        checker.valid_withdrawals,
        ack_high[0] if ack_high else None,
        rx_valid_falls,
    )
    await stop_ps2(device, checker)


@cocotb.test()
async def test_ps2_p11_reset_recovery(dut):
    """P11: reset during reception, inhibition and blocked PUSH, then reload."""
    from ps2_device import Ps2Frame, set_ps2_inputs

    async def reload_and_receive(payload: int) -> None:
        driver, device, checker = await start_ps2(dut, start_clock_first=False)
        device.offer(Ps2Frame(payload, high_ns=40_000.0, low_ns=40_000.0))
        await wait_ps2_publications(checker, 1)
        await retire_ps2(driver, checker, payload)
        await stop_ps2(device, checker)

    driver, device, checker = await start_ps2(dut)
    device.offer(Ps2Frame(0x5A, high_ns=40_000.0, low_ns=40_000.0))
    waited = 0.0
    while waited <= PS2_TIMEOUT_NS and len(checker.clk_falls) < 3:
        await FallingEdge(dut.clk)
        waited += CLK_NS
    assert len(checker.clk_falls) >= 3, snapshot(dut)
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 4)
    assert int(dut.uio_oe.value) == 0x42, snapshot(dut)
    assert int(dut.uio_oe.value) & 0x3C == 0, snapshot(dut)
    assert int(dut.uio_out.value) & 0x40 == 0, snapshot(dut)
    device.stop()
    checker.stop()
    set_ps2_inputs(dut, 1, 1)
    await reload_and_receive(0x96)

    driver, device, checker = await start_ps2(dut, start_clock_first=False)
    device.offer(Ps2Frame(0x81, high_ns=40_000.0, low_ns=40_000.0))
    waited = 0.0
    while waited <= PS2_TIMEOUT_NS and not checker.oe_rises:
        await FallingEdge(dut.clk)
        waited += CLK_NS
    assert checker.oe_rises, snapshot(dut)
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 4)
    assert int(dut.uio_oe.value) == 0x42, snapshot(dut)
    assert int(dut.uio_out.value) & 0x40 == 0, snapshot(dut)
    device.stop()
    checker.stop()
    await reload_and_receive(0x69)

    driver, device, checker = await start_ps2(dut, start_clock_first=False)
    device.offer(Ps2Frame(0x11, high_ns=30_000.0, low_ns=30_000.0, setup_ns=5_000.0))
    device.offer(Ps2Frame(0x22, high_ns=30_000.0, low_ns=30_000.0, setup_ns=5_000.0))
    await wait_ps2_publications(checker, 1)
    waited = 0.0
    while waited <= PS2_TIMEOUT_NS and len(checker.oe_rises) < 2:
        await FallingEdge(dut.clk)
        assert int(dut.uo_out.value) == 0x11, snapshot(dut)
        waited += CLK_NS
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 4)
    assert int(dut.uio_oe.value) == 0x42, snapshot(dut)
    assert int(dut.uio_out.value) & 0x40 == 0, snapshot(dut)
    assert int(dut.uo_out.value) == 0, snapshot(dut)
    device.stop()
    checker.stop()
    await reload_and_receive(0xC3)


@cocotb.test()
async def test_ps2_p12_phase_and_timing(dut):
    """P12: divider phases, minimum setup and minimum CLK LOW."""
    from ps2_device import Ps2Frame

    phases = (0.0, 1.0, 3.5, 7.0, 11.0, 19.0)
    first = True
    for phase in phases:
        driver, device, checker = await start_ps2(
            dut,
            phase_ns=phase,
            start_clock_first=first,
        )
        first = False
        high_ns = 40_000.0 if phase == 7.0 else 30_000.0
        low_ns = 35_000.0 if phase == 7.0 else 30_000.0
        setup_ns = 12_000.0 if phase == 7.0 else 5_000.0
        device.offer(Ps2Frame(0x96, high_ns=high_ns, low_ns=low_ns, setup_ns=setup_ns))
        retired = await collect_ps2_bytes(driver, checker, 1)
        assert retired == [0x96]
        await wait_ps2_frames(device, 1)
        frames = checker.frames()
        assert frames and frames[0]["valid"]
        checker.check_device_timing(frames[0])
        await stop_ps2(device, checker)
        dut.rst_n.value = 0
        await ClockCycles(dut.clk, 3)


@cocotb.test()
async def test_ps2_p13_p15_inhibition_and_restart(dut):
    """P13-P15: open-drain inhibition, 160 us OE, 50 us restart."""
    from ps2_device import Ps2Frame

    driver, device, checker = await start_ps2(dut)
    device.offer(Ps2Frame(0x12, high_ns=35_000.0, low_ns=35_000.0, setup_ns=5_000.0))
    device.offer(Ps2Frame(0x34, high_ns=35_000.0, low_ns=35_000.0, setup_ns=5_000.0))
    retired = await collect_ps2_bytes(driver, checker, 2)
    assert retired == [0x12, 0x34]
    duration = checker.check_nominal_inhibition()
    assert duration + 20.0 >= 160_000.0
    assert len(device.started) >= 2
    release = checker.oe_falls[0]
    rise = next(stamp for stamp in checker.clk_rises if stamp + 1e-9 >= release)
    start_data = float(device.started[1]["start_data_ns"])
    start_fall = float(device.started[1]["start_fall_ns"])
    checker.check_restart(rise, start_data, start_fall)
    saw_device_release = False
    saw_asic_hold = False
    saw_false_rise = False
    for sample in checker.samples:
        stamp = float(sample["time_ns"])
        if stamp < checker.oe_rises[0] or stamp >= release:
            continue
        if int(sample["clk_oe"]) and int(sample["clk"]) == 0:
            saw_asic_hold = True
        if int(sample["clk"]) == 1:
            saw_false_rise = True
    for sample in device.samples:
        stamp = float(sample["time_ns"])
        if (
            checker.oe_rises[0] <= stamp <= release
            and int(sample["device_clk"]) == 1
            and int(sample["clk"]) == 0
        ):
            saw_device_release = True
    assert saw_asic_hold
    assert not saw_false_rise, "resolved CLK rose while ASIC inhibition was active"
    assert saw_device_release, "device did not release CLK while ASIC held the line LOW"
    await stop_ps2(device, checker)


@cocotb.test()
async def test_ps2_stop_mutation(dut):
    """Negative test: bypassed stop validation publishes a malformed frame."""
    from ps2_checker import Ps2CheckError
    from ps2_device import Ps2Frame

    image = bytearray(ps2_image())
    offset = 2 + 2 * 21
    image[offset] = 23
    image[offset + 1] = 0x00
    driver, device, checker = await start_ps2(dut, image=bytes(image))
    device.offer(Ps2Frame(0x3C, stop=0, high_ns=40_000.0, low_ns=40_000.0))
    waited = 0.0
    published = False
    while waited <= PS2_TIMEOUT_NS:
        checker.raise_if_failed()
        if checker.publications:
            published = True
            break
        await FallingEdge(dut.clk)
        waited += CLK_NS
    assert published, "bypassed stop validation did not publish"
    rejected = False
    message = ""
    try:
        frames = checker.frames()
        expected = [int(frame["payload"]) for frame in frames if frame["valid"]]
        checker.check_publications(expected)
    except Ps2CheckError as exc:
        rejected = True
        message = str(exc)
    assert rejected, "checker accepted a malformed-stop publication"
    assert "RX publications" in message, message
    await stop_ps2(device, checker)


@cocotb.test()
async def test_ps2_inhibit_mutation(dut):
    """Negative test: shortened CLK inhibition is caught by the OE checker."""
    from ps2_checker import Ps2CheckError
    from ps2_device import Ps2Frame

    image = bytearray(ps2_image())
    offset = 2 + 2 * 23
    word = image[offset] | (image[offset + 1] << 8)
    word = (word & ~0x1F00) | (0 << 8)
    image[offset] = word & 0xFF
    image[offset + 1] = (word >> 8) & 0xFF
    driver, device, checker = await start_ps2(dut, image=bytes(image))
    device.offer(Ps2Frame(0x81, high_ns=40_000.0, low_ns=40_000.0))
    await wait_ps2_publications(checker, 1)
    rejected = False
    message = ""
    try:
        checker.check_nominal_inhibition()
    except Ps2CheckError as exc:
        rejected = True
        message = str(exc)
    assert rejected, "shortened inhibition was accepted"
    assert "CLK OE duration" in message, message
    await retire_ps2(driver, checker, 0x81)
    await stop_ps2(device, checker)
