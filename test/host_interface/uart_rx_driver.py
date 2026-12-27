"""Independent UART 8-N-1 transmitter for Tiny Tapeout pin-level tests.

Bit timing is derived from the requested wire baud rate. Receiver divider
values and the instruction schedule are not used as the reference.
The driver changes only uio_in[2] and preserves the other host-driven bits.
"""

from __future__ import annotations

from cocotb.triggers import FallingEdge, Timer
from cocotb.simtime import get_sim_time

UART_RX_BIT = 2
UART_RX_MASK = 1 << UART_RX_BIT
PROTOCOL_OE_MASK = 0x3C
RX_VALID_BIT = 6
SYS_CLK_NS = 20.0
PS_PER_NS = 1000
PS_PER_SEC = 1_000_000_000_000


class UartRxCheckError(AssertionError):
    """Raised when UART RX pin observations disagree with the expected frame."""


def bit_period_ns(baud: float) -> float:
    if baud <= 0:
        raise ValueError("baud must be positive")
    return 1_000_000_000.0 / float(baud)


def bit_period_ps(baud: float) -> float:
    if baud <= 0:
        raise ValueError("baud must be positive")
    return PS_PER_SEC / float(baud)


def frame_time_ns(baud: float, bits: int = 10) -> float:
    return bits * bit_period_ns(baud)


def now_ps() -> int:
    return int(round(float(get_sim_time(unit="ps"))))


def edge_ps(start_ps: int, bit_index: float, baud: float) -> int:
    """Absolute edge time from the frame start, rounded to 1 ps."""
    return int(round(start_ps + float(bit_index) * bit_period_ps(baud)))


def set_uart_rx_level(dut, level: int) -> None:
    """Drive protocol pin 0 without disturbing host handshake bits."""
    current = int(dut.uio_in.value)
    if level:
        updated = current | UART_RX_MASK
    else:
        updated = current & ~UART_RX_MASK
    if updated != current:
        dut.uio_in.value = updated


def uart_rx_level(dut) -> int:
    return (int(dut.uio_in.value) >> UART_RX_BIT) & 1


def rx_valid(dut) -> int:
    return (int(dut.uio_out.value) >> RX_VALID_BIT) & 1


def protocol_oe(dut) -> int:
    return (int(dut.uio_oe.value) >> 2) & 0xF


def snapshot(dut) -> str:
    return (
        f"uo_out=0x{int(dut.uo_out.value):02x} "
        f"uio_in=0x{int(dut.uio_in.value):02x} "
        f"uio_out=0x{int(dut.uio_out.value):02x} "
        f"uio_oe=0x{int(dut.uio_oe.value):02x} "
        f"rst_n={int(dut.rst_n.value)}"
    )


def check_rx_pins(dut) -> None:
    if protocol_oe(dut) != 0:
        raise UartRxCheckError(
            "protocol output enables were not released; " + snapshot(dut)
        )
    if int(dut.uio_oe.value) & 0x81:
        raise UartRxCheckError(
            "host handshake inputs were driven; " + snapshot(dut)
        )
    if int(dut.uio_oe.value) & 0x42 != 0x42:
        raise UartRxCheckError(
            "acknowledge or rx_valid output enable missing; " + snapshot(dut)
        )


async def delay_ns(nanoseconds: float) -> None:
    delay_ps = int(round(float(nanoseconds) * PS_PER_NS))
    if delay_ps > 0:
        await Timer(delay_ps, unit="ps")


async def wait_until_ps(target_ps: int) -> None:
    delay_ps = int(target_ps) - now_ps()
    if delay_ps > 0:
        await Timer(delay_ps, unit="ps")


class UartRxDriver:
    """Generate UART frames on uio[2] from an independent baud reference."""

    def __init__(self, dut, baud: float, baud_offset: float = 0.0) -> None:
        self.dut = dut
        self.nominal_baud = float(baud)
        self.baud_offset = float(baud_offset)
        self.baud = self.nominal_baud * (1.0 + self.baud_offset)
        self.bit_ns = bit_period_ns(self.baud)
        self.last_start_ns = 0.0

    def idle(self) -> None:
        set_uart_rx_level(self.dut, 1)

    async def send_frame(
        self,
        payload: int,
        stop: int = 1,
        phase_ns: float = 0.0,
        idle_after: bool = True,
    ) -> float:
        if phase_ns:
            await delay_ns(phase_ns)
        start_ps = now_ps()
        start_ns = start_ps / PS_PER_NS
        self.last_start_ns = start_ns
        bits = [0] + [((payload >> index) & 1) for index in range(8)] + [1 if stop else 0]
        for index, level in enumerate(bits):
            set_uart_rx_level(self.dut, level)
            await wait_until_ps(edge_ps(start_ps, index + 1, self.baud))
        if idle_after:
            set_uart_rx_level(self.dut, 1)
        return start_ns

    async def send_back_to_back(self, payloads: list[int]) -> list[float]:
        """Transmit frames with one stop bit and no extra idle gap."""
        start_ps = now_ps()
        starts: list[float] = []
        bit_index = 0
        for payload in payloads:
            starts.append(edge_ps(start_ps, bit_index, self.baud) / PS_PER_NS)
            bits = [0] + [((payload >> index) & 1) for index in range(8)] + [1]
            for level in bits:
                set_uart_rx_level(self.dut, level)
                bit_index += 1
                await wait_until_ps(edge_ps(start_ps, bit_index, self.baud))
        set_uart_rx_level(self.dut, 1)
        self.last_start_ns = starts[0] if starts else start_ps / PS_PER_NS
        return starts

    async def send_frames(
        self,
        payloads: list[int],
        gap_bits: float = 0.0,
        phase_ns: float = 0.0,
    ) -> list[float]:
        starts: list[float] = []
        if phase_ns:
            await delay_ns(phase_ns)
        for index, payload in enumerate(payloads):
            last = index == len(payloads) - 1
            start = await self.send_frame(
                payload,
                idle_after=last or gap_bits > 0,
            )
            starts.append(start)
            if not last and gap_bits:
                await delay_ns(gap_bits * self.bit_ns)
        return starts

    async def false_start(self, low_bits: float = 0.25, phase_ns: float = 0.0) -> float:
        if phase_ns:
            await delay_ns(phase_ns)
        start_ps = now_ps()
        set_uart_rx_level(self.dut, 0)
        await wait_until_ps(edge_ps(start_ps, low_bits, self.baud))
        set_uart_rx_level(self.dut, 1)
        return start_ps / PS_PER_NS

    async def hold_low(self, duration_ns: float) -> None:
        set_uart_rx_level(self.dut, 0)
        await delay_ns(duration_ns)
        set_uart_rx_level(self.dut, 1)


async def wait_rx_valid(dut, level: int, timeout_ns: float) -> None:
    waited = 0.0
    poll_ns = 20.0
    while waited <= timeout_ns:
        await FallingEdge(dut.clk)
        check_rx_pins(dut)
        if rx_valid(dut) == level:
            return
        waited += poll_ns
    raise UartRxCheckError(
        f"rx_valid did not become {level} within {timeout_ns} ns; " + snapshot(dut)
    )


async def expect_no_rx_valid(dut, duration_ns: float, context: str) -> None:
    elapsed = 0.0
    while elapsed < duration_ns:
        await FallingEdge(dut.clk)
        check_rx_pins(dut)
        if rx_valid(dut):
            raise UartRxCheckError(
                f"{context}: unexpected rx_valid with uo_out=0x{int(dut.uo_out.value):02x}; "
                + snapshot(dut)
            )
        elapsed += SYS_CLK_NS


async def expect_no_rx_before(dut, start_ns: float, earliest_ns: float, context: str) -> None:
    while float(get_sim_time(unit="ns")) < earliest_ns:
        await FallingEdge(dut.clk)
        check_rx_pins(dut)
        if rx_valid(dut):
            raise UartRxCheckError(
                f"{context}: rx_valid rose at {get_sim_time(unit='ns')} ns, "
                f"before stop-bit validation window {earliest_ns} ns "
                f"(start {start_ns} ns); " + snapshot(dut)
            )


def publication_guard_ns(baud: float) -> float:
    """Conservative earliest publication time after the observed start edge.

    The stop bit begins at wire bit 9.0. Nominal stop-bit validation occurs
    near 9.5. 9.25 is an early-publication guard for the currently tested
    ±2% transmitter baud offsets. It is not the actual sampling instant.
    """
    return 9.25 * bit_period_ns(baud)


def rx_timeout_ns(baud: float, frames: int = 2) -> float:
    return max(250_000.0, (frames + 2) * frame_time_ns(baud) + 80_000.0)
