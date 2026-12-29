"""Pin-level PS/2 device-to-host source for Tiny Tapeout shell tests.

The device generates the external clock and DATA waveform through uio[3]
and uio[2]. CLK is open-drain: the device pulls LOW or releases. Resolved
CLK is reconstructed from ASIC uio_oe/uio_out and the device driver.
Host request and RX acknowledge bits are preserved by read-modify-write.
The model does not rely on immediate simulator readback of uio_in.
"""

from __future__ import annotations

from dataclasses import dataclass

from cocotb.simtime import get_sim_time
from cocotb.triggers import FallingEdge, First, Timer

SYS_CLK_NS = 20.0
DATA_BIT = 2
CLK_BIT = 3
DATA_MASK = 1 << DATA_BIT
CLK_MASK = 1 << CLK_BIT
PROTOCOL_MASK = 0x3C
HOST_MASK = 0x81
IDLE_HIGH_NS = 50_000.0
MIN_HIGH_NS = 30_000.0
MAX_HIGH_NS = 50_000.0
MIN_LOW_NS = 30_000.0
MAX_LOW_NS = 50_000.0
MIN_SETUP_NS = 5_000.0
MAX_SETUP_NS = 25_000.0
MIN_DATA_AFTER_RISE_NS = 5_000.0


class Ps2DeviceError(AssertionError):
    """Raised when the PS/2 device cannot emit a legal frame."""


def odd_parity_bit(payload: int) -> int:
    ones = 0
    value = payload & 0xFF
    while value:
        ones += value & 1
        value >>= 1
    return 0 if (ones & 1) else 1


def frame_bits(
    payload: int,
    *,
    start: int = 0,
    parity: int | None = None,
    stop: int = 1,
) -> list[int]:
    data = [(payload >> index) & 1 for index in range(8)]
    parity_bit = odd_parity_bit(payload) if parity is None else (1 if parity else 0)
    return [1 if start else 0, *data, parity_bit, 1 if stop else 0]


@dataclass
class Ps2Frame:
    payload: int
    start: int = 0
    parity: int | None = None
    stop: int = 1
    high_ns: float = 40_000.0
    low_ns: float = 40_000.0
    setup_ns: float = 10_000.0
    data_after_rise_ns: float = 5_000.0
    high_widths: list[float] | None = None
    low_widths: list[float] | None = None
    setup_widths: list[float] | None = None

    def valid(self) -> bool:
        parity = odd_parity_bit(self.payload) if self.parity is None else (1 if self.parity else 0)
        return self.start == 0 and parity == odd_parity_bit(self.payload) and self.stop == 1

    def bits(self) -> list[int]:
        return frame_bits(self.payload, start=self.start, parity=self.parity, stop=self.stop)


@dataclass
class TimedEvent:
    time_ns: float
    kind: str
    value: int = 0


def set_ps2_inputs(dut, data: int, clk: int) -> None:
    """Drive released DATA/CLK inputs without disturbing host handshake bits."""
    current = int(dut.uio_in.value)
    updated = (current & ~(DATA_MASK | CLK_MASK)) | ((data & 1) << DATA_BIT) | ((clk & 1) << CLK_BIT)
    if updated != current:
        dut.uio_in.value = updated


def resolve_bus(dut, device_data: int, device_clk: int) -> dict[str, int]:
    oe = int(dut.uio_oe.value)
    out = int(dut.uio_out.value)
    data_oe = (oe >> DATA_BIT) & 1
    clk_oe = (oe >> CLK_BIT) & 1
    data_out = (out >> DATA_BIT) & 1
    clk_out = (out >> CLK_BIT) & 1
    data = data_out if data_oe else (device_data & 1)
    clk = clk_out if clk_oe else (device_clk & 1)
    return {
        "data": data,
        "clk": clk,
        "data_oe": data_oe,
        "clk_oe": clk_oe,
        "data_out": data_out,
        "clk_out": clk_out,
        "pin2_oe": (oe >> 4) & 1,
        "pin3_oe": (oe >> 5) & 1,
        "uio_oe": oe,
        "uio_out": out,
        "uio_in": int(dut.uio_in.value),
        "rx_valid": (out >> 6) & 1,
        "rx_ack": (int(dut.uio_in.value) >> 7) & 1,
        "uo_out": int(dut.uo_out.value),
        "rst_n": int(dut.rst_n.value),
        "device_data": device_data & 1,
        "device_clk": device_clk & 1,
    }


class Ps2Device:
    """External PS/2 device that owns CLK unless the ASIC inhibits the line."""

    def __init__(self, dut, phase_ns: float = 0.0) -> None:
        self.dut = dut
        self.phase_ns = float(phase_ns)
        self.queue: list[Ps2Frame] = []
        self.events: list[TimedEvent] = []
        self.device_data = 1
        self.device_clk = 1
        self.busy = False
        self.high_since_ns: float | None = None
        self.started: list[dict[str, float | int]] = []
        self.completed = 0
        self.samples: list[dict[str, float | int]] = []
        self.stopped = False
        self._task = None
        self.current: Ps2Frame | None = None

    def offer(self, frame: Ps2Frame) -> None:
        self._check_timing(frame)
        self.queue.append(frame)

    def offer_payload(self, payload: int, **kwargs: object) -> None:
        self.offer(Ps2Frame(payload, **kwargs))  # type: ignore[arg-type]

    def start(self):
        import cocotb

        self.stopped = False
        set_ps2_inputs(self.dut, 1, 1)
        self._task = cocotb.start_soon(self.run())
        return self._task

    def stop(self) -> None:
        self.stopped = True
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def idle_boundary(self) -> None:
        self.queue.clear()
        self.events.clear()
        self.busy = False
        self.current = None
        self.device_data = 1
        self.device_clk = 1
        self.high_since_ns = None
        set_ps2_inputs(self.dut, 1, 1)

    def _check_timing(self, frame: Ps2Frame) -> None:
        highs = frame.high_widths or [frame.high_ns] * 11
        lows = frame.low_widths or [frame.low_ns] * 11
        setups = frame.setup_widths or [frame.setup_ns] * 11
        if len(highs) != 11 or len(lows) != 11 or len(setups) != 11:
            raise Ps2DeviceError("PS/2 frame timing must cover 11 clocks")
        for index, (high, low, setup) in enumerate(zip(highs, lows, setups)):
            if not MIN_HIGH_NS <= high <= MAX_HIGH_NS or not MIN_LOW_NS <= low <= MAX_LOW_NS:
                raise Ps2DeviceError(f"illegal CLK width high={high} low={low}")
            if not MIN_SETUP_NS <= setup <= MAX_SETUP_NS:
                raise Ps2DeviceError(f"illegal DATA setup {setup}")
            if index > 0 and high - setup < MIN_DATA_AFTER_RISE_NS - 1e-6:
                raise Ps2DeviceError("DATA transition earlier than 5 us after CLK rise")
            if frame.data_after_rise_ns < MIN_DATA_AFTER_RISE_NS - 1e-6:
                raise Ps2DeviceError("DATA transition earlier than 5 us after CLK rise")

    def _schedule(self, now_ns: float, frame: Ps2Frame) -> None:
        bits = frame.bits()
        highs = frame.high_widths or [frame.high_ns] * 11
        lows = frame.low_widths or [frame.low_ns] * 11
        setups = frame.setup_widths or [frame.setup_ns] * 11
        start_ns = now_ns + (self.phase_ns if not self.started else 0.0)
        self.events.append(TimedEvent(start_ns, "data", bits[0]))
        fall = start_ns + setups[0]
        self.started.append(
            {
                "time_ns": start_ns,
                "payload": frame.payload,
                "start_data_ns": start_ns,
                "start_fall_ns": fall,
                "valid": int(frame.valid()),
            }
        )
        for index, bit in enumerate(bits):
            self.events.append(TimedEvent(fall, "clk", 0))
            rise = fall + lows[index]
            self.events.append(TimedEvent(rise, "clk", 1))
            if index + 1 < len(bits):
                next_setup = setups[index + 1]
                next_fall = rise + highs[index + 1]
                data_time = next_fall - next_setup
                earliest = rise + frame.data_after_rise_ns
                if data_time + 1e-9 < earliest:
                    data_time = earliest
                if data_time > next_fall - MIN_SETUP_NS + 1e-9:
                    raise Ps2DeviceError("could not place legal DATA setup")
                self.events.append(TimedEvent(data_time, "data", bits[index + 1]))
                fall = next_fall
            else:
                self.events.append(TimedEvent(rise + frame.data_after_rise_ns, "data", 1))
                self.events.append(TimedEvent(rise, "frame_end", 0))
        self.events.sort(key=lambda item: (item.time_ns, item.kind != "data"))
        self.busy = True
        self.current = frame
        self.high_since_ns = None

    def _apply_events(self, now_ns: float) -> None:
        while self.events and self.events[0].time_ns <= now_ns + 1e-9:
            event = self.events.pop(0)
            if event.kind == "data":
                self.device_data = 1 if event.value else 0
            elif event.kind == "clk":
                self.device_clk = 1 if event.value else 0
            elif event.kind == "frame_end":
                self.busy = False
                self.current = None
                self.completed += 1
                self.device_clk = 1

    def _drive(self) -> None:
        set_ps2_inputs(self.dut, self.device_data, self.device_clk)

    def _observe(self, snap: dict[str, int], now_ns: float) -> None:
        if snap["clk"]:
            if self.high_since_ns is None:
                self.high_since_ns = now_ns
        else:
            self.high_since_ns = None

    def _maybe_start(self, snap: dict[str, int], now_ns: float) -> None:
        if self.busy or not self.queue:
            return
        if not snap["clk"] or self.high_since_ns is None:
            return
        if now_ns - self.high_since_ns + 1e-9 < IDLE_HIGH_NS:
            return
        frame = self.queue.pop(0)
        self._schedule(now_ns, frame)

    def _next_wakeup_ns(self, now_ns: float) -> float | None:
        candidates: list[float] = []
        if self.events:
            candidates.append(self.events[0].time_ns)
        if (
            not self.busy
            and self.queue
            and self.high_since_ns is not None
        ):
            candidates.append(self.high_since_ns + IDLE_HIGH_NS)
        if not candidates:
            return None
        target = min(candidates)
        if target <= now_ns + 1e-9:
            return now_ns
        return target

    async def run(self) -> None:
        while not self.stopped:
            now_ns = float(get_sim_time(unit="ns"))
            wakeup = self._next_wakeup_ns(now_ns)
            if wakeup is None or wakeup <= now_ns + 1e-9:
                await FallingEdge(self.dut.clk)
            else:
                delay_ps = int(round((wakeup - now_ns) * 1000.0))
                if delay_ps <= 0:
                    await FallingEdge(self.dut.clk)
                else:
                    await First(Timer(delay_ps, unit="ps"), FallingEdge(self.dut.clk))
            now_ns = float(get_sim_time(unit="ns"))
            if int(self.dut.rst_n.value) == 0:
                self.idle_boundary()
                self.high_since_ns = None
                continue
            self._apply_events(now_ns)
            self._drive()
            snap = resolve_bus(self.dut, self.device_data, self.device_clk)
            self._observe(snap, now_ns)
            self._maybe_start(snap, now_ns)
            self._apply_events(now_ns)
            self._drive()
            snap = resolve_bus(self.dut, self.device_data, self.device_clk)
            sample = {"time_ns": now_ns, **snap}
            if not self.samples or any(
                sample[key] != self.samples[-1][key]
                for key in ("data", "clk", "clk_oe", "device_clk", "device_data", "rx_valid")
            ):
                self.samples.append(sample)
