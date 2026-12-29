"""Passive PS/2 checker using Tiny Tapeout pins only.

Frames, parity and publication order are reconstructed from resolved
external DATA/CLK edges and host RX pins. The checker does not inspect
engine internals, firmware state, or the Python timing model.
"""

from __future__ import annotations

from cocotb.simtime import get_sim_time
from cocotb.triggers import FallingEdge

SYS_CLK_NS = 20.0
DATA_BIT = 2
CLK_BIT = 3
RESET_OE = 0x42
INHIBIT_OE = 0x4A
HOST_OE = 0x42
MIN_HIGH_NS = 30_000.0
MAX_HIGH_NS = 50_000.0
MIN_LOW_NS = 30_000.0
MAX_LOW_NS = 50_000.0
MIN_SETUP_NS = 5_000.0
IDLE_HIGH_NS = 50_000.0
MIN_INHIBIT_NS = 160_000.0
SAMPLE_TOLERANCE_NS = 40.0


class Ps2CheckError(AssertionError):
    """Raised when observed PS/2 pins disagree with the receive contract."""


def odd_parity_bit(payload: int) -> int:
    ones = 0
    value = payload & 0xFF
    while value:
        ones += value & 1
        value >>= 1
    return 0 if (ones & 1) else 1


def resolve_sample(dut) -> dict[str, float | int]:
    oe = int(dut.uio_oe.value)
    out = int(dut.uio_out.value)
    inn = int(dut.uio_in.value)
    data_oe = (oe >> DATA_BIT) & 1
    clk_oe = (oe >> CLK_BIT) & 1
    data_out = (out >> DATA_BIT) & 1
    clk_out = (out >> CLK_BIT) & 1
    data = data_out if data_oe else (inn >> DATA_BIT) & 1
    clk = clk_out if clk_oe else (inn >> CLK_BIT) & 1
    return {
        "time_ns": float(get_sim_time(unit="ns")),
        "data": data,
        "clk": clk,
        "data_oe": data_oe,
        "clk_oe": clk_oe,
        "data_out": data_out,
        "clk_out": clk_out,
        "uio_oe": oe,
        "uio_out": out,
        "uio_in": inn,
        "rx_valid": (out >> 6) & 1,
        "rx_ack": (inn >> 7) & 1,
        "uo_out": int(dut.uo_out.value),
        "rst_n": int(dut.rst_n.value),
        "req": inn & 1,
        "ack": (out >> 1) & 1,
    }


def reconstruct_frames(samples: list[dict[str, float | int]]) -> list[dict[str, object]]:
    frames: list[dict[str, object]] = []
    bits: list[int] = []
    falls: list[float] = []
    rises: list[float] = []
    data_falls: list[int] = []
    start_data_ns: float | None = None
    prev_clk = 1
    prev_data = 1
    collecting = False
    for sample in samples:
        clk = int(sample["clk"])
        data = int(sample["data"])
        stamp = float(sample["time_ns"])
        if prev_data == 1 and data == 0 and clk == 1 and not collecting:
            start_data_ns = stamp
        if prev_clk == 1 and clk == 0:
            collecting = True
            bits.append(data)
            falls.append(stamp)
            data_falls.append(data)
        if prev_clk == 0 and clk == 1:
            rises.append(stamp)
        if collecting and len(bits) == 11 and prev_clk == 0 and clk == 1 and int(sample["clk_oe"]) == 0:
            payload = 0
            for index, bit in enumerate(bits[1:9]):
                payload |= (bit & 1) << index
            parity = bits[9]
            start = bits[0]
            stop = bits[10]
            expected_parity = odd_parity_bit(payload)
            valid = start == 0 and parity == expected_parity and stop == 1
            frames.append(
                {
                    "start": start,
                    "payload": payload,
                    "parity": parity,
                    "expected_parity": expected_parity,
                    "stop": stop,
                    "valid": valid,
                    "bits": list(bits),
                    "falls": list(falls),
                    "rises": list(rises),
                    "start_data_ns": start_data_ns,
                    "stop_rise_ns": stamp,
                }
            )
            bits = []
            falls = []
            rises = []
            data_falls = []
            collecting = False
            start_data_ns = None
        prev_clk = clk
        prev_data = data
    return frames


def expected_publications(frames: list[dict[str, object]]) -> list[int]:
    return [int(frame["payload"]) for frame in frames if frame["valid"]]


class Ps2Checker:
    """Background pin monitor and frame/timing checker."""

    def __init__(self, dut) -> None:
        self.dut = dut
        self.samples: list[dict[str, float | int]] = []
        self.error: str | None = None
        self.publications: list[int] = []
        self.valid_withdrawals: list[int] = []
        self.held_payload: int | None = None
        self.prev_valid = 0
        self.prev_ack = 0
        self.prev_oe = RESET_OE
        self.oe_rises: list[float] = []
        self.oe_falls: list[float] = []
        self.clk_rises: list[float] = []
        self.clk_falls: list[float] = []
        self.data_falls: list[float] = []
        self.prev_clk = 1
        self.prev_data = 1
        self.stopped = False
        self.running = False
        self._task = None
        self.allow_reset = False

    def fail(self, message: str) -> None:
        if self.error is None:
            self.error = message

    def raise_if_failed(self) -> None:
        if self.error is not None:
            raise Ps2CheckError(self.error)

    def start(self):
        import cocotb

        self.stopped = False
        self.running = True
        self._task = cocotb.start_soon(self.run())
        return self._task

    def stop(self) -> None:
        self.stopped = True
        self.running = False
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def _check_contract(self, sample: dict[str, float | int]) -> None:
        oe = int(sample["uio_oe"])
        out = int(sample["uio_out"])
        if int(sample["rst_n"]) == 0 or not self.running:
            if oe != RESET_OE and int(sample["rst_n"]) == 0:
                self.fail(f"uio_oe during reset is 0x{oe:02x}, expected 0x42")
            return
        if oe & 0x81:
            self.fail("ASIC drove a host handshake input pin")
        if oe & 0x42 != 0x42:
            self.fail(f"host handshake outputs not enabled, uio_oe=0x{oe:02x}")
        if int(sample["data_oe"]):
            self.fail("ASIC drove DATA")
        if int(sample["clk_oe"]) and int(sample["clk_out"]):
            self.fail("ASIC actively drove CLK HIGH")
        if (oe >> 4) & 1 or (oe >> 5) & 1:
            self.fail("unused protocol pins were driven")
        if int(sample["clk_oe"]):
            if oe != INHIBIT_OE:
                self.fail(f"CLK inhibition uio_oe is 0x{oe:02x}, expected 0x4A")
            if int(sample["clk_out"]) != 0:
                self.fail("CLK output value was not zero while enabled")
        elif oe != RESET_OE:
            self.fail(f"ordinary reception uio_oe is 0x{oe:02x}, expected 0x42")

        valid = int(sample["rx_valid"])
        ack = int(sample["rx_ack"])
        payload = int(sample["uo_out"])
        if valid and not self.prev_valid:
            if self.held_payload is not None:
                self.fail("duplicate RX publication while previous byte unread")
            self.publications.append(payload)
            self.held_payload = payload
        if valid and self.held_payload is not None and payload != self.held_payload:
            self.fail("unread RX payload changed while rx_valid remained asserted")
        if self.prev_valid and valid and ack and payload != self.held_payload:
            self.fail("RX payload changed after acknowledgment assertion")
        if self.prev_valid and not valid:
            if self.held_payload is None:
                self.fail("rx_valid fell without a held payload")
            else:
                self.valid_withdrawals.append(self.held_payload)
                self.held_payload = None
        if not valid and self.prev_ack and not ack and self.held_payload is not None:
            # Retirement is accepted by the engine on a later tick; keep holding.
            pass
        self.prev_valid = valid
        self.prev_ack = ack

        clk = int(sample["clk"])
        data = int(sample["data"])
        stamp = float(sample["time_ns"])
        oe_clk = int(sample["clk_oe"])
        if oe_clk and not (self.prev_oe & (1 << CLK_BIT)):
            self.oe_rises.append(stamp)
        if (not oe_clk) and (self.prev_oe & (1 << CLK_BIT)):
            self.oe_falls.append(stamp)
        if self.prev_clk == 1 and clk == 0:
            self.clk_falls.append(stamp)
        if self.prev_clk == 0 and clk == 1:
            self.clk_rises.append(stamp)
        if self.prev_data == 1 and data == 0:
            self.data_falls.append(stamp)
        self.prev_clk = clk
        self.prev_data = data
        self.prev_oe = oe

    async def run(self) -> None:
        while not self.stopped:
            await FallingEdge(self.dut.clk)
            sample = resolve_sample(self.dut)
            try:
                self._check_contract(sample)
            except Exception as exc:  # pragma: no cover - defensive
                self.fail(str(exc))
            if not self.samples or any(
                sample[key] != self.samples[-1][key]
                for key in (
                    "data",
                    "clk",
                    "clk_oe",
                    "data_oe",
                    "uio_oe",
                    "rx_valid",
                    "rx_ack",
                    "uo_out",
                    "rst_n",
                )
            ):
                self.samples.append(sample)

    def frames(self) -> list[dict[str, object]]:
        return reconstruct_frames(self.samples)

    def check_publications(self, expected: list[int]) -> None:
        self.raise_if_failed()
        if self.publications != expected:
            raise Ps2CheckError(
                f"RX publications {self.publications} != expected {expected}"
            )

    def check_no_publication(self) -> None:
        self.raise_if_failed()
        if self.publications:
            raise Ps2CheckError(f"unexpected RX publication {self.publications}")

    def measure_clocks(self, frame: dict[str, object]) -> dict[str, list[float]]:
        falls = [float(value) for value in frame["falls"]]
        rises = [float(value) for value in frame["rises"]]
        lows: list[float] = []
        highs: list[float] = []
        inhibited: list[bool] = []
        for index, fall in enumerate(falls):
            later_rises = [rise for rise in self.clk_rises if rise > fall]
            if not later_rises:
                continue
            rise = later_rises[0]
            lows.append(rise - fall)
            inhibited.append(self._inhibited_during(fall, rise))
            if index + 1 < len(falls):
                highs.append(falls[index + 1] - rise)
        return {"lows": lows, "highs": highs, "inhibited": inhibited}

    def _inhibited_during(self, start_ns: float, end_ns: float) -> bool:
        for sample in self.samples:
            stamp = float(sample["time_ns"])
            if start_ns <= stamp <= end_ns and int(sample["clk_oe"]):
                return True
        return False

    def check_device_timing(self, frame: dict[str, object]) -> dict[str, list[float]]:
        measured = self.measure_clocks(frame)
        for index, low in enumerate(measured["lows"]):
            if measured["inhibited"][index]:
                if low + SAMPLE_TOLERANCE_NS < MIN_LOW_NS:
                    raise Ps2CheckError(f"inhibited LOW {low} ns below device minimum")
                continue
            if low + SAMPLE_TOLERANCE_NS < MIN_LOW_NS or low - SAMPLE_TOLERANCE_NS > MAX_LOW_NS:
                raise Ps2CheckError(f"device CLK LOW {low} ns outside 30-50 us")
        for high in measured["highs"]:
            if high + SAMPLE_TOLERANCE_NS < MIN_HIGH_NS or high - SAMPLE_TOLERANCE_NS > MAX_HIGH_NS:
                raise Ps2CheckError(f"device CLK HIGH {high} ns outside 30-50 us")
        falls = [float(value) for value in frame["falls"]]
        bits_data_setup = []
        for fall in falls:
            last_data = None
            for sample in self.samples:
                stamp = float(sample["time_ns"])
                if stamp > fall:
                    break
                last_data = sample
            # Setup is checked from recorded DATA transitions.
        for index, fall in enumerate(falls):
            prior = [stamp for stamp in self.data_falls + self._data_rises() if stamp <= fall]
            if prior:
                setup = fall - max(prior)
                bits_data_setup.append(setup)
                if setup + SAMPLE_TOLERANCE_NS < MIN_SETUP_NS:
                    raise Ps2CheckError(f"DATA setup {setup} ns before fall {index}")
        measured["setups"] = bits_data_setup
        return measured

    def _data_rises(self) -> list[float]:
        rises: list[float] = []
        prev = 1
        for sample in self.samples:
            data = int(sample["data"])
            if prev == 0 and data == 1:
                rises.append(float(sample["time_ns"]))
            prev = data
        return rises

    def check_restart(self, previous_rise_ns: float, start_data_ns: float, start_fall_ns: float) -> None:
        high = start_data_ns - previous_rise_ns
        if high + 1e-9 < IDLE_HIGH_NS:
            raise Ps2CheckError(
                f"start DATA asserted after {high} ns of CLK HIGH, required {IDLE_HIGH_NS} ns"
            )
        setup = start_fall_ns - start_data_ns
        if setup + SAMPLE_TOLERANCE_NS < MIN_SETUP_NS:
            raise Ps2CheckError(f"start DATA setup {setup} ns below 5 us")
        for sample in self.samples:
            stamp = float(sample["time_ns"])
            if previous_rise_ns < stamp < start_data_ns and int(sample["clk"]) == 0:
                raise Ps2CheckError("resolved CLK fell during the 50 us restart interval")

    def oe_durations(self) -> list[float]:
        durations = []
        for rise in self.oe_rises:
            later = [fall for fall in self.oe_falls if fall > rise]
            if later:
                durations.append(later[0] - rise)
        return durations

    def check_nominal_inhibition(self) -> float:
        durations = self.oe_durations()
        if not durations:
            raise Ps2CheckError("no CLK inhibition observed")
        duration = durations[0]
        if duration + SAMPLE_TOLERANCE_NS < MIN_INHIBIT_NS:
            raise Ps2CheckError(
                f"CLK OE duration {duration} ns below minimum {MIN_INHIBIT_NS} ns"
            )
        return duration
