"""Standalone unit tests for the future host driver, monitor, and scoreboard.

These tests use synthetic pin sequences and a pin-level handshake stub.
They do not instantiate the ASIC RTL and they are not part of the default
cocotb regression.
"""

from __future__ import annotations

import asyncio
import unittest

from host_driver import (
    ACK_BIT,
    ASIC_DRIVE_MASK,
    HOST_DRIVE_MASK,
    IMAGE_BYTES,
    REQ_BIT,
    RX_ACK_BIT,
    RX_VALID_BIT,
    HostDriver,
    HostTimeout,
    HostTiming,
    MockPins,
    UioOwner,
)
from host_monitor import HostMonitor
from host_scoreboard import (
    PHASE_ACK,
    PHASE_IDLE,
    PHASE_REQUEST,
    HostScoreboard,
    ScoreboardError,
    compare_byte_sequences,
)


def run(coro):
    return asyncio.run(coro)


class HandshakeStub:
    """Pin-level four-phase completer for driver tests.

    This is not a behavioral ASIC. It stores accepted request payloads,
    optionally applies backpressure, and can present RX bytes.
    """

    def __init__(self, pins: MockPins, backpressure_polls: int = 0) -> None:
        self.pins = pins
        self.backpressure_polls = backpressure_polls
        self.accepted: list[int] = []
        self.rx_queue: list[int] = []
        self._rx_armed_ns: float | None = None
        self._task: asyncio.Task | None = None
        pins.write("uio_oe", ASIC_DRIVE_MASK)
        pins.write("uio_out", 0)

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def queue_rx(self, payload: int) -> None:
        self.rx_queue.append(payload & 0xFF)

    async def _run(self) -> None:
        pending_backpressure = 0
        captured = False
        while True:
            if self.pins.read("rst_n") == 0:
                self.pins.write("uio_out", 0)
                self.pins.write("uio_oe", ASIC_DRIVE_MASK)
                captured = False
                pending_backpressure = 0
                self._rx_armed_ns = None
                await asyncio.sleep(0)
                await self.pins.delay_ns(1.0)
                continue

            req = (self.pins.read("uio_in") >> REQ_BIT) & 1
            ack = (self.pins.read("uio_out") >> ACK_BIT) & 1
            rx_ack = (self.pins.read("uio_in") >> RX_ACK_BIT) & 1
            rx_valid = (self.pins.read("uio_out") >> RX_VALID_BIT) & 1
            out = self.pins.read("uio_out")

            if req and not ack and not captured:
                if pending_backpressure < self.backpressure_polls:
                    pending_backpressure += 1
                else:
                    # Hold the request-only phase long enough for the poller
                    # to observe it before acknowledge rises.
                    await self.pins.delay_ns(3.0)
                    if ((self.pins.read("uio_in") >> REQ_BIT) & 1) == 0:
                        continue
                    self.accepted.append(self.pins.read("ui_in") & 0xFF)
                    self.pins.write("uio_out", self.pins.read("uio_out") | (1 << ACK_BIT))
                    captured = True
                    pending_backpressure = 0
            elif (not req) and ack:
                # Hold the return phase so request withdrawal is visible
                # before acknowledge falls.
                await self.pins.delay_ns(3.0)
                if (self.pins.read("uio_in") >> REQ_BIT) & 1:
                    continue
                self.pins.write("uio_out", self.pins.read("uio_out") & ~(1 << ACK_BIT))
                captured = False
            elif not req:
                captured = False
                pending_backpressure = 0

            out = self.pins.read("uio_out")
            now = self.pins.time_ns()
            if self.rx_queue and not rx_valid and self._rx_armed_ns is None and not rx_ack:
                self.pins.write("uo_out", self.rx_queue[0])
                self._rx_armed_ns = now
            elif (
                self._rx_armed_ns is not None
                and not rx_valid
                and (now - self._rx_armed_ns) >= 20.0
            ):
                self.pins.write("uio_out", out | (1 << RX_VALID_BIT))
            elif rx_valid and rx_ack:
                await self.pins.delay_ns(3.0)
                self.pins.write("uio_out", self.pins.read("uio_out") & ~(1 << RX_VALID_BIT))
                if self.rx_queue:
                    self.rx_queue.pop(0)
                self._rx_armed_ns = None
            await asyncio.sleep(0)
            await self.pins.delay_ns(1.0)


async def start_monitored(pins, board, timing=None):
    driver = HostDriver(pins, timing or HostTiming(timeout_ns=4000.0, startup_clocks=2))
    monitor = HostMonitor(pins, board, sample_ns=1.0, clk_ns=20.0)
    stub = HandshakeStub(pins)
    stub.start()
    monitor.start()
    return driver, monitor, stub


async def stop_monitored(monitor, stub) -> None:
    await monitor.stop()
    await stub.stop()


class ScoreboardSequenceTests(unittest.TestCase):
    def test_correctly_ordered_bytes(self):
        compare_byte_sequences([0x10, 0x20, 0x30], [0x10, 0x20, 0x30], "tx")

    def test_legitimate_identical_consecutive_bytes(self):
        compare_byte_sequences([0x55, 0x55, 0x55], [0x55, 0x55, 0x55], "tx")

    def test_duplicate_bytes_are_detected(self):
        with self.assertRaises(ScoreboardError) as ctx:
            compare_byte_sequences([0x55], [0x55, 0x55], "tx")
        self.assertIn("extra", str(ctx.exception).lower() + " duplicated")

    def test_dropped_bytes_are_detected(self):
        with self.assertRaises(ScoreboardError) as ctx:
            compare_byte_sequences([0x01, 0x02, 0x03], [0x01, 0x03], "rx")
        text = str(ctx.exception).lower()
        self.assertTrue("dropped" in text or "missing" in text)

    def test_reordered_bytes_are_detected(self):
        with self.assertRaises(ScoreboardError) as ctx:
            compare_byte_sequences([0x01, 0x02, 0x03], [0x01, 0x03, 0x02], "load")
        self.assertIn("reordered", str(ctx.exception).lower())

    def test_corrupted_bytes_are_detected(self):
        with self.assertRaises(ScoreboardError) as ctx:
            compare_byte_sequences([0xA5], [0xA4], "tx")
        self.assertIn("corrupt", str(ctx.exception).lower())


class ScoreboardHandshakeTests(unittest.TestCase):
    def _complete(self, board: HostScoreboard, channel: str, payload: int) -> None:
        board.observe_pins(channel, False, False)
        board.observe_pins(channel, True, False)
        board.observe_pins(channel, True, True, payload)
        board.observe_pins(channel, False, True)
        board.observe_pins(channel, False, False)

    def test_ordered_handshake_and_identical_payloads(self):
        board = HostScoreboard(seed=7)
        board.expect_tx([0x11, 0x11])
        self._complete(board, "tx", 0x11)
        self._complete(board, "tx", 0x11)
        board.check_all()
        self.assertEqual(board.observed("tx"), [0x11, 0x11])

    def test_illegal_ack_before_request(self):
        board = HostScoreboard(seed=8)
        board.observe_pins("tx", False, False)
        with self.assertRaises(ScoreboardError) as ctx:
            board.observe_pins("tx", False, True)
        self.assertIn("illegal handshake", str(ctx.exception))

    def test_request_drop_before_accept_is_illegal(self):
        board = HostScoreboard(seed=9)
        board.observe_pins("load", True, False)
        with self.assertRaises(ScoreboardError):
            board.observe_pins("load", False, False)

    def test_reset_flush_starts_new_epoch(self):
        board = HostScoreboard(seed=10)
        board.expect_tx([0x22])
        board.observe_pins("tx", True, False)
        board.observe_pins("tx", True, True, 0x22)
        board.begin_epoch()
        self.assertEqual(board.epoch, 1)
        self.assertTrue(board.aborted)
        self.assertEqual(board.channels["tx"].phase, PHASE_IDLE)
        board.expect_tx([0x33])
        self._complete(board, "tx", 0x33)
        board.check_all()

    def test_outstanding_transaction_fails_check(self):
        board = HostScoreboard(seed=11)
        board.expect_rx([0x44])
        board.observe_pins("rx", True, False)
        board.observe_pins("rx", True, True, 0x44)
        with self.assertRaises(ScoreboardError) as ctx:
            board.check_channel("rx")
        self.assertIn("outstanding", str(ctx.exception))

    def test_backpressure_samples_are_counted(self):
        board = HostScoreboard(seed=12)
        board.observe_pins("tx", True, False)
        board.observe_pins("tx", True, False)
        board.observe_pins("tx", True, False)
        self.assertEqual(board.channels["tx"].phase, PHASE_REQUEST)
        self.assertGreaterEqual(board.channels["tx"].backpressure_samples, 2)
        board.observe_pins("tx", True, True, 0x01)
        self.assertEqual(board.channels["tx"].phase, PHASE_ACK)

    def test_check_all_fails_outstanding_rx_without_expectation(self):
        board = HostScoreboard()
        board.observe_pins("rx", True, False)
        with self.assertRaises(ScoreboardError) as ctx:
            board.check_all()
        self.assertIn("outstanding", str(ctx.exception))

    def test_check_all_fails_unexpected_accept_on_every_channel(self):
        for channel in ("load", "tx", "rx"):
            board = HostScoreboard()
            board.observe_pins(channel, True, False)
            board.observe_pins(channel, True, True, 0x5A)
            board.observe_pins(channel, False, True)
            board.observe_pins(channel, False, False)
            with self.assertRaises(ScoreboardError):
                board.check_all()


class ResetEpochIntegrityTests(unittest.TestCase):
    CHANNELS = ("load", "tx", "rx")

    def _expect(self, board: HostScoreboard, channel: str, payload) -> None:
        getattr(board, f"expect_{channel}")(payload)

    def _request(self, board: HostScoreboard, channel: str) -> None:
        board.observe_pins(channel, True, False)

    def _accept(self, board: HostScoreboard, channel: str, payload: int) -> None:
        board.observe_pins(channel, True, False)
        board.observe_pins(channel, True, True, payload)

    def _complete(self, board: HostScoreboard, channel: str, payload: int) -> None:
        self._accept(board, channel, payload)
        board.observe_pins(channel, False, True)
        board.observe_pins(channel, False, False)

    def test_correct_completed_prefix_followed_by_reset(self):
        for channel in self.CHANNELS:
            with self.subTest(channel=channel):
                board = HostScoreboard(seed=70)
                self._expect(board, channel, [0xA5, 0x5A])
                self._complete(board, channel, 0xA5)
                board.begin_epoch()
                self.assertEqual(board.epoch, 1)
                self.assertEqual(board.observed(channel), [])
                self.assertEqual(board.closed_epochs[-1]["channels"][channel]["accepts"], [0xA5])
                board.check_all()

    def test_incorrect_completed_payload_followed_by_reset(self):
        board = HostScoreboard(seed=71)
        board.expect_tx([0xA5])
        self._complete(board, "tx", 0x33)
        with self.assertRaises(ScoreboardError) as ctx:
            board.begin_epoch()
        self.assertIn("mismatch", str(ctx.exception).lower() + " corrupt")
        self.assertEqual(board.observed("tx"), [0x33])
        self.assertEqual(board.expected["tx"], [0xA5])
        with self.assertRaises(ScoreboardError):
            board.check_all()

        for channel in ("load", "rx"):
            with self.subTest(channel=channel):
                other = HostScoreboard(seed=72)
                self._expect(other, channel, [0xA5])
                self._complete(other, channel, 0x33)
                with self.assertRaises(ScoreboardError):
                    other.begin_epoch()
                self.assertEqual(other.observed(channel), [0x33])

    def test_incorrect_accepted_payload_followed_by_reset(self):
        for channel in self.CHANNELS:
            with self.subTest(channel=channel):
                board = HostScoreboard(seed=73)
                self._expect(board, channel, [0xA5])
                self._accept(board, channel, 0x33)
                self.assertTrue(board.channels[channel].outstanding_accept)
                self.assertEqual(board.channels[channel].completions, 0)
                with self.assertRaises(ScoreboardError):
                    board.begin_epoch()
                self.assertEqual(board.observed(channel), [0x33])
                self.assertEqual(board.channels[channel].completions, 0)

    def test_request_aborted_before_acceptance(self):
        for channel in self.CHANNELS:
            with self.subTest(channel=channel):
                board = HostScoreboard(seed=74)
                self._expect(board, channel, [0xA5])
                self._request(board, channel)
                board.begin_epoch()
                self.assertTrue(board.aborted)
                self.assertIn("aborted in phase request", board.aborted[-1])
                self.assertEqual(board.observed(channel), [])
                board.check_all()

    def test_accepted_handshake_aborted_before_return_to_idle(self):
        for channel in self.CHANNELS:
            with self.subTest(channel=channel):
                board = HostScoreboard(seed=75)
                self._expect(board, channel, [0xA5])
                self._accept(board, channel, 0xA5)
                self.assertEqual(board.channels[channel].completions, 0)
                board.begin_epoch()
                self.assertTrue(board.aborted)
                self.assertIn("aborted in phase ack", board.aborted[-1])
                closed = board.closed_epochs[-1]["channels"][channel]
                self.assertEqual(closed["accepts"], [0xA5])
                self.assertEqual(closed["completions"], 0)
                self.assertTrue(closed["outstanding_accept"])
                board.check_all()

    def test_partial_planned_sequence_followed_by_reset(self):
        for channel in self.CHANNELS:
            with self.subTest(channel=channel):
                board = HostScoreboard(seed=76)
                self._expect(board, channel, [0x11, 0x22, 0x33])
                self._complete(board, channel, 0x11)
                board.begin_epoch()
                self.assertEqual(board.closed_epochs[-1]["expected"][channel], [0x11, 0x22, 0x33])
                board.check_all()

    def test_repeated_reset_epochs(self):
        board = HostScoreboard(seed=77)
        board.expect_tx([0x10])
        self._complete(board, "tx", 0x10)
        board.begin_epoch()
        board.expect_load([0x20, 0x21])
        self._complete(board, "load", 0x20)
        board.begin_epoch()
        board.expect_rx([0x30])
        self._request(board, "rx")
        board.begin_epoch()
        self.assertEqual(board.epoch, 3)
        self.assertEqual(len(board.closed_epochs), 3)
        self.assertEqual(board.closed_epochs[0]["channels"]["tx"]["accepts"], [0x10])
        self.assertEqual(board.closed_epochs[1]["channels"]["load"]["accepts"], [0x20])
        self.assertTrue(any("rx aborted" in item for item in board.aborted))
        board.check_all()

    def test_successful_fresh_transactions_after_legitimate_reset(self):
        board = HostScoreboard(seed=78)
        board.expect_tx([0xA5])
        self._complete(board, "tx", 0xA5)
        board.begin_epoch()
        board.expect_load([0x01, 0x02])
        self._complete(board, "load", 0x01)
        self._complete(board, "load", 0x02)
        board.expect_tx([0x3C])
        self._complete(board, "tx", 0x3C)
        board.expect_rx([0x81])
        self._complete(board, "rx", 0x81)
        board.check_all()
        self.assertEqual(board.observed("load"), [0x01, 0x02])
        self.assertEqual(board.observed("tx"), [0x3C])
        self.assertEqual(board.observed("rx"), [0x81])
        self.assertEqual(board.closed_epochs[0]["channels"]["tx"]["accepts"], [0xA5])

    def test_unplanned_observation_can_still_reset_without_a_payload_plan(self):
        board = HostScoreboard(seed=79)
        self._complete(board, "load", 0x22)
        board.begin_epoch()
        self.assertEqual(board.observed("load"), [])
        board.check_all()

    def test_explicit_empty_plan_with_no_accepts_succeeds(self):
        for channel in self.CHANNELS:
            with self.subTest(channel=channel):
                board = HostScoreboard(seed=80)
                self._expect(board, channel, [])
                board.begin_epoch()
                self.assertEqual(board.epoch, 1)
                self.assertEqual(board.observed(channel), [])
                self.assertEqual(board.closed_epochs[-1]["expected"][channel], [])
                self.assertTrue(board.closed_epochs[-1]["plan_registered"][channel])
                self.assertFalse(board.plan_registered[channel])
                board.check_all()

    def test_explicit_empty_plan_rejects_unexpected_completed_transaction(self):
        for channel in self.CHANNELS:
            with self.subTest(channel=channel):
                board = HostScoreboard(seed=81)
                self._expect(board, channel, [])
                self._complete(board, channel, 0x5A)
                with self.assertRaises(ScoreboardError):
                    board.begin_epoch()
                self.assertEqual(board.epoch, 0)
                self.assertEqual(board.observed(channel), [0x5A])
                self.assertEqual(board.expected[channel], [])
                with self.assertRaises(ScoreboardError):
                    board.check_all()

    def test_explicit_empty_plan_rejects_accepted_incomplete_transaction(self):
        for channel in self.CHANNELS:
            with self.subTest(channel=channel):
                board = HostScoreboard(seed=82)
                self._expect(board, channel, [])
                self._accept(board, channel, 0x5A)
                self.assertTrue(board.channels[channel].outstanding_accept)
                self.assertEqual(board.channels[channel].completions, 0)
                with self.assertRaises(ScoreboardError):
                    board.begin_epoch()
                self.assertEqual(board.epoch, 0)
                self.assertEqual(board.observed(channel), [0x5A])
                self.assertEqual(board.channels[channel].completions, 0)

    def test_unregistered_plan_still_permits_reset(self):
        for channel in self.CHANNELS:
            with self.subTest(channel=channel):
                board = HostScoreboard(seed=83)
                self._complete(board, channel, 0x22)
                board.begin_epoch()
                self.assertEqual(board.observed(channel), [])
                board.check_all()

    def test_plan_registration_does_not_leak_into_subsequent_epochs(self):
        for channel in self.CHANNELS:
            with self.subTest(channel=channel):
                board = HostScoreboard(seed=84)
                self._expect(board, channel, [])
                board.begin_epoch()
                self.assertTrue(board.closed_epochs[-1]["plan_registered"][channel])
                self.assertFalse(board.plan_registered[channel])
                self._complete(board, channel, 0x33)
                board.begin_epoch()
                self.assertEqual(board.epoch, 2)
                self.assertFalse(board.closed_epochs[-1]["plan_registered"][channel])
                self.assertEqual(board.observed(channel), [])
                board.check_all()

    def test_failed_empty_plan_validation_preserves_original_evidence(self):
        for channel in self.CHANNELS:
            with self.subTest(channel=channel):
                board = HostScoreboard(seed=85)
                self._expect(board, channel, [])
                self._complete(board, channel, 0x7E)
                with self.assertRaises(ScoreboardError) as ctx:
                    board.begin_epoch()
                self.assertEqual(board.epoch, 0)
                self.assertEqual(board.observed(channel), [0x7E])
                self.assertEqual(board.expected[channel], [])
                self.assertEqual(board.channels[channel].completions, 1)
                self.assertEqual(board.closed_epochs, [])
                self.assertTrue(board.plan_registered[channel])
                self.assertIn(channel, str(ctx.exception))


class DriverHelperTests(unittest.TestCase):
    def test_uio_owner_preserves_the_other_host_bit(self):
        async def body():
            pins = MockPins()
            owner = UioOwner(pins)
            owner.set_host_bits(1 << REQ_BIT, 1 << REQ_BIT)
            owner.set_host_bits(1 << RX_ACK_BIT, 1 << RX_ACK_BIT)
            self.assertEqual(pins.read("uio_in") & HOST_DRIVE_MASK, HOST_DRIVE_MASK)
            owner.set_host_bits(1 << REQ_BIT, 0)
            self.assertEqual(pins.read("uio_in") & (1 << RX_ACK_BIT), 1 << RX_ACK_BIT)
            self.assertEqual(pins.read("uio_in") & (1 << REQ_BIT), 0)

        run(body())

    def test_driver_load_tx_and_rx_against_handshake_stub(self):
        async def body():
            pins = MockPins()
            board = HostScoreboard(seed=21)
            driver, monitor, stub = await start_monitored(pins, board)
            try:
                await driver.reset_and_startup()
                image = bytes((index * 3) & 0xFF for index in range(IMAGE_BYTES))
                board.expect_load(image)
                await driver.load_image(image)
                board.expect_tx([0xA5, 0xA5])
                stub.queue_rx(0x3C)
                rx_value = await driver.service_tx_rx(0xA5, True)
                await driver.tx_byte(0xA5)
                await pins.delay_ns(5.0)
                self.assertEqual(rx_value, 0x3C)
                board.expect_rx([0x3C])
                board.check_all()
                self.assertEqual(driver.mode, "run")
                self.assertEqual(monitor.mode, "run")
                self.assertEqual(stub.accepted[:IMAGE_BYTES], list(image))
                self.assertEqual(stub.accepted[IMAGE_BYTES:], [0xA5, 0xA5])
            finally:
                await stop_monitored(monitor, stub)

        run(body())

    def test_timeout_reports_pin_diagnostics(self):
        async def body():
            pins = MockPins()
            driver = HostDriver(pins, HostTiming(timeout_ns=20.0, poll_ns=5.0, startup_clocks=1))
            pins.write("uio_oe", ASIC_DRIVE_MASK)
            pins.write("uio_out", 0)
            driver.mode = "run"
            with self.assertRaises(HostTimeout) as ctx:
                await driver.tx_byte(0x5A)
            text = str(ctx.exception)
            self.assertIn("timeout", text)
            self.assertIn("uio_out=", text)
            self.assertIn("0x5a", text.lower())

        run(body())

    def test_backpressure_then_accept(self):
        async def body():
            pins = MockPins()
            board = HostScoreboard(seed=22)
            driver, monitor, stub = await start_monitored(
                pins, board, HostTiming(timeout_ns=4000.0, startup_clocks=1)
            )
            stub.backpressure_polls = 4
            try:
                await driver.reset_and_startup()
                driver.mode = "run"
                driver.completed_loads = IMAGE_BYTES
                monitor.mode = "run"
                monitor.completed_loads = IMAGE_BYTES
                board.expect_tx([0x77])
                await driver.tx_byte(0x77)
                await pins.delay_ns(5.0)
                board.check_all()
                self.assertGreater(board.channels["tx"].backpressure_samples, 0)
            finally:
                await stop_monitored(monitor, stub)

        run(body())

    def test_sixty_six_individual_loads_enter_run_mode(self):
        async def body():
            pins = MockPins()
            board = HostScoreboard(seed=31)
            driver, monitor, stub = await start_monitored(pins, board)
            try:
                await driver.reset_and_startup()
                image = bytes(range(IMAGE_BYTES))
                board.expect_load(image)
                for value in image:
                    self.assertEqual(driver.mode, "load")
                    await driver.load_byte(value)
                self.assertEqual(driver.completed_loads, IMAGE_BYTES)
                self.assertEqual(driver.mode, "run")
                await pins.delay_ns(5.0)
                self.assertEqual(monitor.completed_loads, IMAGE_BYTES)
                self.assertEqual(monitor.mode, "run")
                board.expect_tx([0x01])
                await driver.tx_byte(0x01)
                await pins.delay_ns(5.0)
                board.check_all()
                with self.assertRaises(RuntimeError):
                    await driver.load_byte(0xFF)
            finally:
                await stop_monitored(monitor, stub)

        run(body())

    def test_load_image_rejected_after_partial_individual_load(self):
        async def body():
            pins = MockPins()
            board = HostScoreboard(seed=32)
            driver, monitor, stub = await start_monitored(pins, board)
            try:
                await driver.reset_and_startup()
                await driver.load_byte(0x11)
                with self.assertRaises(RuntimeError) as ctx:
                    await driver.load_image(bytes(IMAGE_BYTES))
                self.assertIn("partial", str(ctx.exception))
                self.assertEqual(driver.mode, "load")
                self.assertEqual(driver.completed_loads, 1)
            finally:
                await stop_monitored(monitor, stub)

        run(body())

    def test_reset_clears_driver_load_count(self):
        async def body():
            pins = MockPins()
            board = HostScoreboard(seed=33)
            driver, monitor, stub = await start_monitored(pins, board)
            try:
                await driver.reset_and_startup()
                await driver.load_byte(0x22)
                self.assertEqual(driver.completed_loads, 1)
                await driver.reset_and_startup()
                self.assertEqual(driver.completed_loads, 0)
                self.assertEqual(driver.mode, "load")
            finally:
                await stop_monitored(monitor, stub)

        run(body())

    def test_concurrent_timeout_does_not_leave_orphan_tasks(self):
        async def body():
            pins = MockPins()
            driver = HostDriver(pins, HostTiming(timeout_ns=30.0, poll_ns=5.0, startup_clocks=1))
            pins.write("uio_oe", ASIC_DRIVE_MASK)
            pins.write("uio_out", 0)
            driver.mode = "run"
            pending_before = len(asyncio.all_tasks())
            with self.assertRaises(HostTimeout):
                await driver.service_tx_rx(0x5A, True)
            await asyncio.sleep(0)
            pending_after = [task for task in asyncio.all_tasks() if not task.done()]
            self.assertLessEqual(len(pending_after), pending_before)

        run(body())


class MonitorNegativeTests(unittest.TestCase):
    def _ready_pins(self) -> MockPins:
        pins = MockPins()
        pins.write("rst_n", 1)
        pins.write("uio_oe", ASIC_DRIVE_MASK)
        pins.write("uio_out", 0)
        pins.write("uio_in", 0)
        return pins

    def test_preasserted_acknowledgement_is_rejected(self):
        pins = self._ready_pins()
        board = HostScoreboard(seed=41)
        monitor = HostMonitor(pins, board)
        pins.write("uio_out", 1 << ACK_BIT)
        with self.assertRaises(ScoreboardError) as ctx:
            monitor.sample()
        self.assertIn("illegal handshake", str(ctx.exception))

    def test_premature_request_withdrawal_is_rejected(self):
        pins = self._ready_pins()
        board = HostScoreboard(seed=42)
        monitor = HostMonitor(pins, board)
        pins.write("ui_in", 0x12)
        pins.write("uio_in", 1 << REQ_BIT)
        monitor.sample()
        pins.write("uio_in", 0)
        with self.assertRaises(ScoreboardError):
            monitor.sample()

    def test_premature_acknowledgement_withdrawal_is_rejected(self):
        pins = self._ready_pins()
        board = HostScoreboard(seed=43)
        monitor = HostMonitor(pins, board)
        pins.write("ui_in", 0x34)
        pins.write("uio_in", 1 << REQ_BIT)
        monitor.sample()
        pins.write("uio_out", 1 << ACK_BIT)
        monitor.sample()
        pins.write("uio_out", 0)
        with self.assertRaises(ScoreboardError):
            monitor.sample()

    def test_unstable_tx_data_is_rejected(self):
        pins = self._ready_pins()
        board = HostScoreboard(seed=44)
        monitor = HostMonitor(pins, board)
        pins.write("ui_in", 0x56)
        pins.write("uio_in", 1 << REQ_BIT)
        monitor.sample()
        pins.write("ui_in", 0x57)
        with self.assertRaises(ScoreboardError) as ctx:
            monitor.sample()
        self.assertIn("unstable TX/load data", str(ctx.exception))

    def test_unstable_rx_data_is_rejected(self):
        pins = self._ready_pins()
        board = HostScoreboard(seed=45)
        monitor = HostMonitor(pins, board)
        pins.write("uo_out", 0x9A)
        monitor.sample()
        pins._time_ns += 20.0
        pins.write("uio_out", 1 << RX_VALID_BIT)
        monitor.sample()
        pins.write("uo_out", 0x9B)
        with self.assertRaises(ScoreboardError) as ctx:
            monitor.sample()
        self.assertIn("unstable RX data", str(ctx.exception))

    def test_incorrect_output_enable_is_rejected(self):
        pins = self._ready_pins()
        board = HostScoreboard(seed=46)
        monitor = HostMonitor(pins, board)
        pins.write("uio_oe", 0)
        with self.assertRaises(ScoreboardError) as ctx:
            monitor.sample()
        self.assertIn("output enable", str(ctx.exception))

    def test_unexpected_transaction_without_driver_is_observed(self):
        pins = self._ready_pins()
        board = HostScoreboard(seed=47)
        monitor = HostMonitor(pins, board)
        pins.write("ui_in", 0xAB)
        pins.write("uio_in", 1 << REQ_BIT)
        monitor.sample()
        pins.write("uio_out", 1 << ACK_BIT)
        monitor.sample()
        pins.write("uio_in", 0)
        monitor.sample()
        pins.write("uio_out", 0)
        monitor.sample()
        self.assertEqual(board.observed("load"), [0xAB])
        with self.assertRaises(ScoreboardError):
            board.check_all()

    def test_rx_valid_before_data_stable_is_rejected(self):
        pins = self._ready_pins()
        board = HostScoreboard(seed=48)
        monitor = HostMonitor(pins, board)
        pins.write("uo_out", 0x01)
        monitor.sample()
        pins.write("uio_out", 1 << RX_VALID_BIT)
        with self.assertRaises(ScoreboardError) as ctx:
            monitor.sample()
        self.assertIn("stable", str(ctx.exception))

    def test_skipped_handshake_phases_are_rejected(self):
        pins = self._ready_pins()
        board = HostScoreboard(seed=49)
        monitor = HostMonitor(pins, board)
        monitor.sample()
        pins.write("ui_in", 0x44)
        pins.write("uio_in", 1 << REQ_BIT)
        pins.write("uio_out", 1 << ACK_BIT)
        with self.assertRaises(ScoreboardError) as ctx:
            monitor.sample()
        self.assertIn("illegal handshake", str(ctx.exception))

        pins = self._ready_pins()
        board = HostScoreboard(seed=50)
        monitor = HostMonitor(pins, board)
        pins.write("ui_in", 0x45)
        pins.write("uio_in", 1 << REQ_BIT)
        monitor.sample()
        pins.write("uio_out", 1 << ACK_BIT)
        monitor.sample()
        pins.write("uio_in", 0)
        pins.write("uio_out", 0)
        with self.assertRaises(ScoreboardError) as ctx:
            monitor.sample()
        self.assertIn("illegal handshake", str(ctx.exception))

    def test_reset_held_request_is_not_a_phantom_transaction(self):
        pins = self._ready_pins()
        board = HostScoreboard(seed=51)
        monitor = HostMonitor(pins, board)
        pins.write("rst_n", 0)
        pins.write("uio_in", 1 << REQ_BIT)
        monitor.sample()
        pins.write("rst_n", 1)
        monitor.sample()
        pins.write("uio_in", 0)
        monitor.sample()
        self.assertEqual(board.observed("load"), [])
        self.assertEqual(board.channels["load"].phase, PHASE_IDLE)
        pins.write("ui_in", 0x5A)
        pins.write("uio_in", 1 << REQ_BIT)
        monitor.sample()
        pins.write("uio_out", 1 << ACK_BIT)
        monitor.sample()
        pins.write("uio_in", 0)
        monitor.sample()
        pins.write("uio_out", 0)
        monitor.sample()
        self.assertEqual(board.observed("load"), [0x5A])

    def test_reset_held_rx_ack_is_qualified(self):
        pins = self._ready_pins()
        board = HostScoreboard(seed=52)
        monitor = HostMonitor(pins, board)
        pins.write("rst_n", 0)
        pins.write("uio_in", 1 << RX_ACK_BIT)
        monitor.sample()
        pins.write("rst_n", 1)
        monitor.sample()
        pins.write("uio_in", 0)
        monitor.sample()
        self.assertEqual(board.observed("rx"), [])
        board.check_all()


class MonitorBackgroundTests(unittest.TestCase):
    def test_background_oe_violation_fails_without_expected_transactions(self):
        async def body():
            pins = MockPins()
            board = HostScoreboard(seed=61)
            monitor = HostMonitor(pins, board, sample_ns=1.0)
            pins.write("rst_n", 1)
            pins.write("uio_oe", 0)
            monitor.start()
            await pins.delay_ns(5.0)
            with self.assertRaises(ScoreboardError) as ctx:
                await monitor.stop()
            self.assertIn("output enable", str(ctx.exception))
            self.assertEqual(board.expected["load"], [])
            self.assertEqual(board.observed("load"), [])

        run(body())

    def test_concurrent_failure_preserves_original_exception(self):
        async def body():
            pins = MockPins()
            driver = HostDriver(pins, HostTiming(timeout_ns=40.0, poll_ns=5.0))
            pins.write("uio_oe", ASIC_DRIVE_MASK)
            pins.write("uio_out", 0)
            driver.mode = "load"
            with self.assertRaises(RuntimeError) as ctx:
                await driver.service_tx_rx(0x5A, True)
            self.assertIn("tx_byte", str(ctx.exception))
            self.assertNotIsInstance(ctx.exception, asyncio.CancelledError)

        run(body())


if __name__ == "__main__":
    unittest.main()
