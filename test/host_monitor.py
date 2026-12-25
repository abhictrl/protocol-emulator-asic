"""Passive pin monitor for the proposed host interface.

The monitor samples actual pin values. It does not trust driver method
calls. Observations are forwarded to HostScoreboard.

Cocotb simulations use event-driven observation and settled-value
sampling. Mock tests poll, and the mock fixture must expose every
handshake phase explicitly.

Missing transitions are not reconstructed. A skipped or ambiguous
sample is a monitor failure. Glitches shorter than the observation
granularity may still be missed. The monitor cannot observe internal
pull or push events.
"""

from __future__ import annotations

import asyncio

from host_driver import (
    ACK_BIT,
    IMAGE_BYTES,
    REQ_BIT,
    RX_ACK_BIT,
    RX_VALID_BIT,
    PinBackend,
    cancel_task,
    join_task,
    spawn_task,
)
from host_scoreboard import HostScoreboard, ScoreboardError


HOST_OE_MASK = (1 << ACK_BIT) | (1 << RX_VALID_BIT)
HOST_INPUT_MASK = (1 << REQ_BIT) | (1 << RX_ACK_BIT)
PROTOCOL_OE_MASK = 0x3C  # uio[5:2]


def _is_cancellation(exc: BaseException) -> bool:
    if isinstance(exc, asyncio.CancelledError):
        return True
    return type(exc).__name__ in {"CancelledError", "SimFailure"} and "cancel" in str(exc).lower()


class HostMonitor:
    """Observe settled pin values and report transactions to a scoreboard."""

    def __init__(
        self,
        pins: PinBackend,
        scoreboard: HostScoreboard,
        sample_ns: float = 1.0,
        clk_ns: float = 20.0,
    ) -> None:
        self.pins = pins
        self.scoreboard = scoreboard
        self.sample_ns = sample_ns
        self.clk_ns = clk_ns
        self.mode = "load"
        self.completed_loads = 0
        self._task = None
        self._running = False
        self._in_reset = False
        self._startup_qualify = False
        self._tx_payload = None
        self._rx_payload = None
        self._rx_data_changed_ns = 0.0
        self._last_uo = None
        self.errors: list[str] = []
        self.failure: BaseException | None = None

    def start(self) -> None:
        self._running = True
        self.failure = None
        self._task = spawn_task(self.pins, self._run())

    def raise_if_failed(self) -> None:
        if self.failure is not None:
            raise self.failure
        if self.errors:
            raise ScoreboardError(self.scoreboard.diagnostics(self.errors[-1]))

    async def stop(self) -> None:
        """Stop the background task and propagate genuine monitor failures."""
        self._running = False
        task = self._task
        self._task = None
        if task is None:
            self.raise_if_failed()
            return

        if getattr(task, "done", lambda: False)():
            try:
                await join_task(task)
            except BaseException as exc:
                if not _is_cancellation(exc):
                    self.failure = self.failure or exc
            self.raise_if_failed()
            return

        cancel_task(task)
        try:
            await join_task(task)
        except BaseException as exc:
            if not _is_cancellation(exc):
                self.failure = self.failure or exc
        self.raise_if_failed()

    def _fail(self, message: str) -> None:
        self.errors.append(message)
        error = ScoreboardError(self.scoreboard.diagnostics(message))
        self.failure = error
        raise error

    def _request_channel(self) -> str:
        return "load" if self.completed_loads < IMAGE_BYTES else "tx"

    def _check_handshake_outputs_idle(self, uio_out: int, uio_oe: int, uo_out: int, context: str) -> None:
        if (uio_oe & HOST_OE_MASK) != HOST_OE_MASK:
            self._fail(
                f"{context}: incorrect output enable: uio_oe=0x{uio_oe:02x}, "
                "expected ASIC drive on uio[1] and uio[6]"
            )
        if uio_oe & HOST_INPUT_MASK:
            self._fail(
                f"{context}: host input pins driven, uio_oe=0x{uio_oe:02x}"
            )
        if (uio_out & HOST_OE_MASK) != 0:
            self._fail(
                f"{context}: unsolicited acknowledge or rx_valid, uio_out=0x{uio_out:02x}"
            )
        if uo_out != 0:
            self._fail(f"{context}: uo_out=0x{uo_out:02x}, expected 0x00")
        if uio_oe & PROTOCOL_OE_MASK:
            self._fail(f"{context}: protocol pins not released, uio_oe=0x{uio_oe:02x}")

    def sample(self) -> None:
        rst_n = self.pins.read("rst_n")
        ui_in = self.pins.read("ui_in")
        uo_out = self.pins.read("uo_out")
        uio_in = self.pins.read("uio_in")
        uio_out = self.pins.read("uio_out")
        uio_oe = self.pins.read("uio_oe")
        now = self.pins.time_ns()

        if rst_n == 0:
            if not self._in_reset:
                self.scoreboard.begin_epoch()
                self.mode = "load"
                self.completed_loads = 0
                self._tx_payload = None
                self._rx_payload = None
                self._in_reset = True
                self._startup_qualify = True
            self._check_handshake_outputs_idle(uio_out, uio_oe, uo_out, "reset")
            return

        if self._in_reset:
            self._in_reset = False
            self._startup_qualify = True

        if (uio_oe & HOST_OE_MASK) != HOST_OE_MASK:
            self._fail(
                f"incorrect output enable: uio_oe=0x{uio_oe:02x}, "
                "expected ASIC drive on uio[1] and uio[6]"
            )
        if uio_oe & HOST_INPUT_MASK:
            self._fail(
                f"incorrect output enable: host inputs uio[0]/uio[7] driven, "
                f"uio_oe=0x{uio_oe:02x}"
            )

        req = (uio_in >> REQ_BIT) & 1
        ack = (uio_out >> ACK_BIT) & 1
        rx_valid = (uio_out >> RX_VALID_BIT) & 1
        rx_ack = (uio_in >> RX_ACK_BIT) & 1

        if self._startup_qualify:
            if ack or rx_valid:
                self._fail("phantom acknowledge or rx_valid during startup qualification")
            if req == 0 and rx_ack == 0:
                self._startup_qualify = False
            else:
                return

        if self._last_uo is None or uo_out != self._last_uo:
            self._rx_data_changed_ns = now
            self._last_uo = uo_out

        channel = self._request_channel()

        if req and self._tx_payload is None:
            self._tx_payload = ui_in
        if req and self._tx_payload is not None and ui_in != self._tx_payload:
            self._fail(
                f"unstable TX/load data while request high: "
                f"held 0x{self._tx_payload:02x} now 0x{ui_in:02x}"
            )

        payload = self._tx_payload if self._tx_payload is not None else ui_in
        try:
            self.scoreboard.observe_pins(
                channel, bool(req), bool(ack), payload if (req and ack) else None
            )
        except ScoreboardError as exc:
            self.failure = exc
            self.errors.append(str(exc))
            raise
        if not req and not ack:
            self._tx_payload = None
        if channel == "load":
            self.completed_loads = self.scoreboard.channels["load"].completions
            if self.completed_loads >= IMAGE_BYTES:
                self.mode = "run"

        if rx_valid and self._rx_payload is None:
            if (now - self._rx_data_changed_ns) < self.clk_ns:
                self._fail(
                    "rx_valid rose before RX data was stable for one ASIC clock"
                )
            self._rx_payload = uo_out
        if rx_valid and self._rx_payload is not None and uo_out != self._rx_payload:
            self._fail(
                f"unstable RX data while rx_valid high: "
                f"held 0x{self._rx_payload:02x} now 0x{uo_out:02x}"
            )
        if (not rx_valid) and rx_ack and self._rx_payload is not None and uo_out != self._rx_payload:
            self._fail("unstable RX data before RX handshake completed")
        rx_payload = self._rx_payload if self._rx_payload is not None else uo_out
        try:
            self.scoreboard.observe_pins(
                "rx", bool(rx_valid), bool(rx_ack), rx_payload if (rx_valid and rx_ack) else None
            )
        except ScoreboardError as exc:
            self.failure = exc
            self.errors.append(str(exc))
            raise
        if (not rx_valid) and (not rx_ack):
            self._rx_payload = None

    async def _run(self) -> None:
        try:
            if self.pins.scheduler == "cocotb":
                await self._run_cocotb()
            else:
                await self._run_poll()
        except BaseException as exc:
            if not _is_cancellation(exc):
                self.failure = exc
            raise

    async def _run_poll(self) -> None:
        while self._running:
            self.sample()
            await self.pins.delay_ns(self.sample_ns)

    async def _run_cocotb(self) -> None:
        from cocotb.triggers import First, ReadOnly

        dut = self.pins.dut
        await ReadOnly()
        self.sample()
        while self._running:
            await First(
                dut.ui_in.value_change,
                dut.uo_out.value_change,
                dut.uio_in.value_change,
                dut.uio_out.value_change,
                dut.uio_oe.value_change,
                dut.rst_n.value_change,
            )
            await ReadOnly()
            self.sample()
