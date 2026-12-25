"""Host driver for the proposed four-phase Tiny Tapeout interface.

This driver targets the future pin contract in docs/HOST_INTERFACE_SPEC.md.
The current RTL does not implement that contract. Existing cocotb tests do
not import this module.

The driver generates stimulus only. Handshake observation belongs to
host_monitor.py. ASIC-driven pins are read from uio_out/uio_oe, matching
test/tb.v, which does not loop uio_out back to uio_in.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol


UI_DATA = "ui_in"
UO_DATA = "uo_out"
UIO_IN = "uio_in"
UIO_OUT = "uio_out"
UIO_OE = "uio_oe"
RST_N = "rst_n"
ENA = "ena"

REQ_BIT = 0
ACK_BIT = 1
RX_VALID_BIT = 6
RX_ACK_BIT = 7

HOST_DRIVE_MASK = (1 << REQ_BIT) | (1 << RX_ACK_BIT)
ASIC_DRIVE_MASK = (1 << ACK_BIT) | (1 << RX_VALID_BIT)

IMAGE_BYTES = 66
SIM_STARTUP_CLOCKS = 12
CLK_NS = 20.0


class HostTimeout(TimeoutError):
    """Handshake wait exceeded the simulation timeout."""


class PinBackend(Protocol):
    scheduler: str

    async def delay_ns(self, nanoseconds: float) -> None: ...
    def time_ns(self) -> float: ...
    def read(self, name: str) -> int: ...
    def write(self, name: str, value: int) -> None: ...


@dataclass
class HostTiming:
    """Simulation timing knobs. These are not board-level requirements."""

    clk_ns: float = CLK_NS
    gpio_offset_ns: float = 3.0
    request_setup_ns: float = 7.0
    poll_ns: float = 5.0
    request_hold_ns: float = 11.0
    ack_hold_ns: float = 9.0
    timeout_ns: float = 20_000.0
    startup_clocks: int = SIM_STARTUP_CLOCKS


class MockPins:
    """Synthetic pin bank for helper unit tests. Not an ASIC model."""

    scheduler = "asyncio"

    def __init__(self) -> None:
        self._time_ns = 0.0
        self._values = {
            UI_DATA: 0,
            UO_DATA: 0,
            UIO_IN: 0,
            UIO_OUT: 0,
            UIO_OE: ASIC_DRIVE_MASK,
            RST_N: 1,
            ENA: 1,
        }

    async def delay_ns(self, nanoseconds: float) -> None:
        self._time_ns += float(nanoseconds)
        await asyncio.sleep(0)

    def time_ns(self) -> float:
        return self._time_ns

    def read(self, name: str) -> int:
        return int(self._values[name])

    def write(self, name: str, value: int) -> None:
        if name in (RST_N, ENA):
            self._values[name] = int(value) & 1
        else:
            self._values[name] = int(value) & 0xFF


class CocotbPins:
    """cocotb DUT adapter. Imported only when a simulator is present."""

    scheduler = "cocotb"

    def __init__(self, dut) -> None:
        self.dut = dut

    async def delay_ns(self, nanoseconds: float) -> None:
        from cocotb.triggers import Timer

        await Timer(float(nanoseconds), unit="ns")

    def time_ns(self) -> float:
        from cocotb.simtime import get_sim_time

        return float(get_sim_time(unit="ns"))

    def read(self, name: str) -> int:
        handle = getattr(self.dut, name)
        return int(handle.value)

    def write(self, name: str, value: int) -> None:
        getattr(self.dut, name).value = int(value)


def spawn_task(pins: PinBackend, coro):
    if pins.scheduler == "cocotb":
        import cocotb

        return cocotb.start_soon(coro)
    return asyncio.get_running_loop().create_task(coro)


async def join_task(task) -> None:
    await task


def cancel_task(task) -> None:
    if task is None:
        return
    task.cancel()


class UioOwner:
    """Centralized ownership of host-driven uio_in bits.

    Updates are synchronous read-modify-write operations. Under cooperative
    scheduling that is atomic, so concurrent TX and RX preserve each other's
    host bits without asyncio.Lock.
    """

    def __init__(self, pins: PinBackend) -> None:
        self.pins = pins
        self._host_bits = 0

    def snapshot(self) -> dict[str, int]:
        return {
            UI_DATA: self.pins.read(UI_DATA),
            UO_DATA: self.pins.read(UO_DATA),
            UIO_IN: self.pins.read(UIO_IN),
            UIO_OUT: self.pins.read(UIO_OUT),
            UIO_OE: self.pins.read(UIO_OE),
            RST_N: self.pins.read(RST_N),
        }

    def set_host_bits(self, mask: int, value: int) -> None:
        self._host_bits = (self._host_bits & ~mask) | (value & mask)
        current = self.pins.read(UIO_IN)
        merged = (current & ~HOST_DRIVE_MASK) | (self._host_bits & HOST_DRIVE_MASK)
        self.pins.write(UIO_IN, merged)

    def drive_idle(self) -> None:
        self.set_host_bits(HOST_DRIVE_MASK, 0)

    def sample_asic_bit(self, bit: int) -> int:
        oe = self.pins.read(UIO_OE)
        if ((oe >> bit) & 1) == 0:
            raise RuntimeError(
                f"uio[{bit}] is not ASIC-driven; uio_oe=0x{oe:02x} "
                f"uio_out=0x{self.pins.read(UIO_OUT):02x}"
            )
        return (self.pins.read(UIO_OUT) >> bit) & 1


class HostDriver:
    """Four-phase host transactions for the proposed interface."""

    def __init__(self, pins: PinBackend, timing: HostTiming | None = None) -> None:
        self.pins = pins
        self.timing = timing or HostTiming()
        self.uio = UioOwner(pins)
        self.mode = "load"
        self.completed_loads = 0

    async def _nudge(self) -> None:
        offset = self.timing.gpio_offset_ns
        if offset:
            await self.pins.delay_ns(offset)

    def _diag(self, action: str) -> str:
        snap = self.uio.snapshot()
        return (
            f"{action} timeout after {self.timing.timeout_ns} ns; "
            f"mode={self.mode} loads={self.completed_loads} "
            f"ui_in=0x{snap[UI_DATA]:02x} uo_out=0x{snap[UO_DATA]:02x} "
            f"uio_in=0x{snap[UIO_IN]:02x} uio_out=0x{snap[UIO_OUT]:02x} "
            f"uio_oe=0x{snap[UIO_OE]:02x} rst_n={snap[RST_N]}"
        )

    async def _wait_asic_bit(self, bit: int, level: int, action: str) -> None:
        waited = 0.0
        while waited <= self.timing.timeout_ns:
            if self.uio.sample_asic_bit(bit) == level:
                return
            await self.pins.delay_ns(self.timing.poll_ns)
            waited += self.timing.poll_ns
        raise HostTimeout(self._diag(action))

    async def reset_and_startup(self) -> None:
        """Assert reset, release it, then apply the conservative simulation wait."""
        self.pins.write(ENA, 1)
        self.pins.write(UI_DATA, 0)
        self.uio.drive_idle()
        self.pins.write(RST_N, 0)
        await self._nudge()
        await self.pins.delay_ns(5 * self.timing.clk_ns)
        self.pins.write(RST_N, 1)
        await self._nudge()
        self.uio.drive_idle()
        wait_ns = self.timing.startup_clocks * self.timing.clk_ns
        await self.pins.delay_ns(wait_ns)
        self.mode = "load"
        self.completed_loads = 0

    async def _host_request_handshake(self, payload: int, extra_hold_ns: float = 0.0) -> None:
        payload &= 0xFF
        self.pins.write(UI_DATA, payload)
        await self.pins.delay_ns(self.timing.request_setup_ns)
        await self._nudge()
        self.uio.set_host_bits(1 << REQ_BIT, 1 << REQ_BIT)
        await self._wait_asic_bit(ACK_BIT, 1, f"storage accept 0x{payload:02x}")
        await self.pins.delay_ns(self.timing.request_hold_ns)
        if extra_hold_ns:
            await self.pins.delay_ns(extra_hold_ns)
        await self._nudge()
        self.uio.set_host_bits(1 << REQ_BIT, 0)
        await self._wait_asic_bit(ACK_BIT, 0, f"return-to-idle 0x{payload:02x}")
        await self.pins.delay_ns(self.timing.ack_hold_ns)

    def _note_completed_load(self) -> None:
        self.completed_loads += 1
        if self.completed_loads == IMAGE_BYTES:
            self.mode = "run"
        elif self.completed_loads > IMAGE_BYTES:
            raise RuntimeError("completed load count exceeded 66")

    async def load_byte(self, payload: int, extra_hold_ns: float = 0.0) -> None:
        if self.mode != "load" or self.completed_loads >= IMAGE_BYTES:
            raise RuntimeError("load_byte rejected: 66 load handshakes already completed")
        await self._host_request_handshake(payload, extra_hold_ns=extra_hold_ns)
        self._note_completed_load()

    async def load_image(self, image: bytes) -> None:
        if len(image) != IMAGE_BYTES:
            raise ValueError(f"expected {IMAGE_BYTES} load bytes, got {len(image)}")
        if self.completed_loads != 0 or self.mode != "load":
            raise RuntimeError(
                "load_image rejected after a partial individual load; "
                "reset before loading a complete image"
            )
        for value in image:
            await self.load_byte(value)

    async def tx_byte(self, payload: int) -> None:
        if self.mode != "run":
            raise RuntimeError("tx_byte called before the 66-byte load completed")
        await self._host_request_handshake(payload)

    async def rx_byte(self) -> int:
        await self._wait_asic_bit(RX_VALID_BIT, 1, "rx_valid")
        payload = self.pins.read(UO_DATA) & 0xFF
        await self._nudge()
        self.uio.set_host_bits(1 << RX_ACK_BIT, 1 << RX_ACK_BIT)
        await self._wait_asic_bit(RX_VALID_BIT, 0, f"rx_valid drop for 0x{payload:02x}")
        await self.pins.delay_ns(self.timing.ack_hold_ns)
        await self._nudge()
        self.uio.set_host_bits(1 << RX_ACK_BIT, 0)
        return payload

    async def service_tx_rx(self, tx_payload: int | None, rx_needed: bool) -> int | None:
        """Service TX and RX concurrently using the active scheduler."""
        rx_value = None
        tasks = []

        async def tx_job() -> None:
            if tx_payload is not None:
                await self.tx_byte(tx_payload)

        async def rx_job() -> None:
            nonlocal rx_value
            if rx_needed:
                rx_value = await self.rx_byte()

        if tx_payload is not None:
            tasks.append(spawn_task(self.pins, tx_job()))
        if rx_needed:
            tasks.append(spawn_task(self.pins, rx_job()))

        first_exc = None
        try:
            for task in tasks:
                await join_task(task)
        except BaseException as exc:
            first_exc = exc
            for task in tasks:
                cancel_task(task)
            for task in tasks:
                try:
                    await join_task(task)
                except BaseException:
                    pass
            raise first_exc
        return rx_value
