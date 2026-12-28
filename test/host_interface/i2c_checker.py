"""Passive I2C checker using Tiny Tapeout pins only.

Timing is reconstructed from resolved external SDA/SCL edges recorded by
the bus target. The checker does not use program counters, firmware delay
fields, or the Python engine model as an oracle.
"""

from __future__ import annotations

from dataclasses import dataclass

SYS_CLK_NS = 20.0
RESET_UIO_OE = 0x42


class I2cCheckError(AssertionError):
    """Raised when observed I2C pins disagree with the write contract."""


NOMINAL = {
    100_000: {
        "low_ns": 5000.0,
        "high_ns": 5000.0,
        "addr_ack_high_ns": 5200.0,
        "data_ack_high_ns": 5000.0,
        "period_ns": 10000.0,
        "addr_ack_period_ns": 10200.0,
        "hd_sta_ns": 4400.0,
        "su_sto_ns": 5200.0,
        "buf_ns": 6400.0,
        "su_dat_ns": 250.0,
        "min_low_ns": 4700.0,
        "min_high_ns": 4000.0,
        "min_hd_sta_ns": 4000.0,
        "min_su_sto_ns": 4000.0,
        "min_buf_ns": 4700.0,
    },
    400_000: {
        "low_ns": 1500.0,
        "high_ns": 1000.0,
        "addr_ack_high_ns": 1100.0,
        "data_ack_high_ns": 1000.0,
        "period_ns": 2500.0,
        "addr_ack_period_ns": 2600.0,
        "hd_sta_ns": 800.0,
        "su_sto_ns": 1000.0,
        "buf_ns": 2200.0,
        "su_dat_ns": 100.0,
        "min_low_ns": 1300.0,
        "min_high_ns": 600.0,
        "min_hd_sta_ns": 600.0,
        "min_su_sto_ns": 600.0,
        "min_buf_ns": 1300.0,
    },
}


@dataclass
class I2cTiming:
    scl_hz: int
    values: dict[str, float]


def timing_for_scl(scl_hz: int) -> I2cTiming:
    try:
        return I2cTiming(scl_hz, dict(NOMINAL[scl_hz]))
    except KeyError as exc:
        raise ValueError(f"unsupported SCL {scl_hz}") from exc


def _edges(samples: list[dict[str, float | int]], key: str) -> tuple[list[float], list[float]]:
    rises: list[float] = []
    falls: list[float] = []
    for index in range(1, len(samples)):
        prev = int(samples[index - 1][key])
        now = int(samples[index][key])
        stamp = float(samples[index]["time_ns"])
        if prev == 0 and now == 1:
            rises.append(stamp)
        elif prev == 1 and now == 0:
            falls.append(stamp)
    return rises, falls


def reconstruct_transactions(samples: list[dict[str, float | int]]) -> list[dict[str, object]]:
    transactions: list[dict[str, object]] = []
    current: dict[str, object] | None = None
    clocks = 0
    bits: list[int] = []
    bytes_out: list[int] = []
    acks: list[int] = []
    rises: list[float] = []
    falls: list[float] = []
    for index in range(1, len(samples)):
        prev = samples[index - 1]
        now = samples[index]
        prev_sda, prev_scl = int(prev["sda"]), int(prev["scl"])
        sda, scl = int(now["sda"]), int(now["scl"])
        stamp = float(now["time_ns"])
        if prev_scl == 1 and scl == 1 and prev_sda == 1 and sda == 0:
            current = {"start_ns": stamp, "bytes": [], "acks": [], "rises": [], "falls": []}
            clocks = 0
            bits = []
            bytes_out = []
            acks = []
            rises = []
            falls = []
            continue
        if current is None:
            continue
        if prev_scl == 0 and scl == 1:
            clocks += 1
            rises.append(stamp)
            if clocks <= 8:
                bits.append(sda)
            elif clocks == 9:
                value = 0
                for bit in bits:
                    value = ((value << 1) | bit) & 0xFF
                bytes_out.append(value)
                acks.append(sda)
                bits = []
                clocks = 0
        if prev_scl == 1 and scl == 0:
            falls.append(stamp)
        if prev_scl == 1 and scl == 1 and prev_sda == 0 and sda == 1:
            current["stop_ns"] = stamp
            current["bytes"] = list(bytes_out)
            current["acks"] = list(acks)
            current["rises"] = list(rises)
            current["falls"] = list(falls)
            current["stop_rise_ns"] = rises[-1] if rises else None
            current["transfer_rises"] = list(rises[:-1]) if rises else []
            transactions.append(current)
            current = None
    return transactions


class I2cChecker:
    """Check reconstructed I2C writes and resolved timing."""

    def __init__(self, scl_hz: int = 100_000) -> None:
        self.timing = timing_for_scl(scl_hz)

    def fail(self, message: str) -> None:
        raise I2cCheckError(message)

    def check_open_drain(self, samples: list[dict[str, float | int]]) -> None:
        for sample in samples:
            if int(sample["sda_oe"]) and int(sample["sda_out"]) == 1:
                self.fail("controller drove SDA HIGH")
            if int(sample["scl_oe"]) and int(sample["scl_out"]) == 1:
                self.fail("controller drove SCL HIGH")
            if int(sample["uio_oe"]) & 0x81:
                self.fail("ASIC drove a host handshake pin")

    def measure_frame(self, frame: dict[str, object], samples: list[dict[str, float | int]]) -> dict[str, object]:
        start_ns = float(frame["start_ns"])
        stop_ns = float(frame["stop_ns"])
        rises = [float(value) for value in frame["rises"]]
        if not rises:
            self.fail("frame has no SCL rise")
        stop_rise = rises[-1]
        transfer = rises[:-1]
        scl_rises, scl_falls = _edges(samples, "scl")
        clocks = []
        for index, rise in enumerate(transfer):
            fall_before = max(edge for edge in scl_falls if edge < rise)
            fall_after = min(edge for edge in scl_falls if edge > rise)
            next_rise = min(edge for edge in scl_rises if edge > rise)
            role = (
                "address"
                if index < 8
                else "address_ack"
                if index == 8
                else "data"
                if index < 17
                else "data_ack"
            )
            last_change = None
            for sample_index in range(1, len(samples)):
                stamp = float(samples[sample_index]["time_ns"])
                if stamp <= fall_before or stamp > rise:
                    continue
                if int(samples[sample_index]["sda"]) != int(samples[sample_index - 1]["sda"]):
                    last_change = stamp
            setup_ns = None if last_change is None else rise - last_change
            ack_sample = next(sample for sample in samples if float(sample["time_ns"]) >= rise)
            clocks.append(
                {
                    "index": index + 1,
                    "role": role,
                    "low_ns": rise - fall_before,
                    "high_ns": fall_after - rise,
                    "period_ns": next_rise - rise,
                    "setup_ns": setup_ns,
                    "sda_oe_at_rise": int(ack_sample["sda_oe"]),
                    "rise_ns": rise,
                }
            )
        first_fall = min(edge for edge in scl_falls if edge > start_ns)
        pre_stop_low = stop_rise - max(edge for edge in scl_falls if edge < stop_rise)
        sda_high_changes = []
        for index in range(1, len(samples)):
            stamp = float(samples[index]["time_ns"])
            if stamp <= start_ns or stamp >= stop_ns:
                continue
            if (
                int(samples[index]["sda"]) != int(samples[index - 1]["sda"])
                and int(samples[index]["scl"]) == 1
                and int(samples[index - 1]["scl"]) == 1
            ):
                sda_high_changes.append(stamp)
        return {
            "start_ns": start_ns,
            "stop_ns": stop_ns,
            "stop_rise_ns": stop_rise,
            "transfer_count": len(transfer),
            "clocks": clocks,
            "hd_sta_ns": first_fall - start_ns,
            "su_sto_ns": stop_ns - stop_rise,
            "pre_stop_low_ns": pre_stop_low,
            "sda_high_changes": sda_high_changes,
        }

    def check_timing(
        self,
        measured: dict[str, object],
        *,
        expect_clocks: int,
        require_nominal: bool,
        next_start_ns: float | None = None,
        allow_stretched_low: bool = False,
    ) -> None:
        values = self.timing.values
        if int(measured["transfer_count"]) != expect_clocks:
            self.fail(
                f"expected {expect_clocks} transfer clocks, observed {measured['transfer_count']}"
            )
        if float(measured["stop_rise_ns"]) >= float(measured["stop_ns"]):
            self.fail("STOP SCL release was not distinguished from STOP")
        for clock in measured["clocks"]:
            low_ns = float(clock["low_ns"])
            high_ns = float(clock["high_ns"])
            period_ns = float(clock["period_ns"])
            if low_ns + 1e-9 < values["min_low_ns"] or high_ns + 1e-9 < values["min_high_ns"]:
                self.fail(
                    f"clock {clock['index']} {clock['role']} LOW {low_ns} HIGH {high_ns} below minimum"
                )
            if clock["role"] != "address_ack" and period_ns + 1e-9 < values["period_ns"] and require_nominal:
                self.fail(f"clock {clock['index']} period {period_ns} ns is short")
            if require_nominal:
                if abs(low_ns - values["low_ns"]) > 20.0 and not allow_stretched_low:
                    self.fail(f"clock {clock['index']} LOW {low_ns} ns, expected {values['low_ns']}")
                if clock["role"] == "address_ack":
                    if abs(high_ns - values["addr_ack_high_ns"]) > 20.0:
                        self.fail(
                            f"address ACK HIGH {high_ns} ns, expected {values['addr_ack_high_ns']}"
                        )
                elif clock["role"] == "data_ack":
                    if high_ns + 1e-9 < values["data_ack_high_ns"] - 20.0:
                        self.fail(f"data ACK HIGH {high_ns} ns is short")
                    if abs(high_ns - values["data_ack_high_ns"]) > 20.0:
                        self.fail(
                            f"data ACK HIGH {high_ns} ns, expected {values['data_ack_high_ns']}"
                        )
                elif abs(high_ns - values["high_ns"]) > 20.0:
                    self.fail(f"clock {clock['index']} HIGH {high_ns} ns, expected {values['high_ns']}")
            if clock["role"] in ("address", "data"):
                setup_ns = (
                    float(clock["low_ns"])
                    if clock["setup_ns"] is None
                    else float(clock["setup_ns"])
                )
                if clock["setup_ns"] == 0.0 or setup_ns + 1e-9 < values["su_dat_ns"]:
                    self.fail(f"clock {clock['index']} data setup {setup_ns} ns")
            if clock["role"] in ("address_ack", "data_ack") and int(clock["sda_oe_at_rise"]) != 0:
                self.fail(f"SDA still driven at ACK rise of clock {clock['index']}")
        if float(measured["pre_stop_low_ns"]) + 1e-9 < values["min_low_ns"]:
            self.fail(
                f"pre-STOP LOW {measured['pre_stop_low_ns']} ns below minimum {values['min_low_ns']}"
            )
        if float(measured["hd_sta_ns"]) + 1e-9 < values["min_hd_sta_ns"]:
            self.fail("START hold below specification")
        if require_nominal and abs(float(measured["hd_sta_ns"]) - values["hd_sta_ns"]) > 20.0:
            self.fail(f"START hold {measured['hd_sta_ns']} ns, expected {values['hd_sta_ns']}")
        if float(measured["su_sto_ns"]) + 1e-9 < values["min_su_sto_ns"]:
            self.fail(f"STOP setup {measured['su_sto_ns']} ns below specification")
        if require_nominal and abs(float(measured["su_sto_ns"]) - values["su_sto_ns"]) > 20.0:
            self.fail(f"STOP setup {measured['su_sto_ns']} ns, expected {values['su_sto_ns']}")
        if measured["sda_high_changes"]:
            self.fail(f"SDA changed while SCL HIGH at {measured['sda_high_changes']}")
        if next_start_ns is not None:
            buf_ns = next_start_ns - float(measured["stop_ns"])
            if buf_ns + 1e-9 < values["min_buf_ns"]:
                self.fail(f"bus-free {buf_ns} ns below specification")
            if require_nominal and buf_ns + 1e-9 < values["buf_ns"] - 20.0:
                self.fail(f"bus-free {buf_ns} ns, expected at least {values['buf_ns']}")

    def check_write(
        self,
        samples: list[dict[str, float | int]],
        *,
        address: int,
        payload: int | None,
        ack_address: bool,
        ack_data: bool,
        require_nominal: bool,
        next_start_ns: float | None = None,
        allow_stretched_low: bool = False,
        frame_index: int = 0,
    ) -> dict[str, object]:
        self.check_open_drain(samples)
        frames = reconstruct_transactions(samples)
        if frame_index >= len(frames):
            self.fail("no reconstructed I2C transaction")
        frame = frames[frame_index]
        expect_clocks = 18 if ack_address else 9
        if ack_address:
            if frame["bytes"] != [(address << 1) | 0, payload]:
                self.fail(f"reconstructed bytes {frame['bytes']}, expected address/payload")
            expect_acks = [0, 0 if ack_data else 1]
            if frame["acks"] != expect_acks:
                self.fail(f"ACK bits {frame['acks']}, expected {expect_acks}")
        else:
            if frame["bytes"] != [(address << 1) | 0]:
                self.fail(f"address NACK reconstructed {frame['bytes']}")
            if frame["acks"] != [1]:
                self.fail(f"address NACK ACK bits {frame['acks']}")
        measured = self.measure_frame(frame, samples)
        self.check_timing(
            measured,
            expect_clocks=expect_clocks,
            require_nominal=require_nominal,
            next_start_ns=next_start_ns,
            allow_stretched_low=allow_stretched_low,
        )
        measured["frame"] = frame
        return measured
