"""Independent host-interface scoreboard.

Expected results come from the test plan and from pin-visible handshake
events. This module does not reproduce loader, divider, pull, or push
control logic.

A pin-only monitor can observe storage-accept and four-phase completion.
It cannot directly observe internal pull or push events.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable


class ScoreboardError(AssertionError):
    """Raised when observed host traffic disagrees with the expected plan."""


# Host-request channels: load and TX. Chip-request channel: RX.
PHASE_IDLE = "idle"          # req/valid=0, ack=0
PHASE_REQUEST = "request"    # req/valid=1, ack=0
PHASE_ACK = "ack"            # req/valid=1, ack=1
PHASE_RETURN = "return"      # req/valid=0, ack=1

LEGAL_TRANSITIONS = {
    PHASE_IDLE: {PHASE_IDLE, PHASE_REQUEST},
    PHASE_REQUEST: {PHASE_REQUEST, PHASE_ACK},
    PHASE_ACK: {PHASE_ACK, PHASE_RETURN},
    PHASE_RETURN: {PHASE_RETURN, PHASE_IDLE},
}


def classify_phase(request: bool, acknowledge: bool) -> str:
    if not request and not acknowledge:
        return PHASE_IDLE
    if request and not acknowledge:
        return PHASE_REQUEST
    if request and acknowledge:
        return PHASE_ACK
    return PHASE_RETURN


def compare_byte_sequences(expected: Iterable[int], observed: Iterable[int], label: str) -> None:
    """Compare two byte streams and diagnose missing, extra, reordered, or corrupt data.

    Identical consecutive payloads are legal when both streams contain them.
    Transaction identity is positional, not based on payload uniqueness.
    """
    exp = [int(value) & 0xFF for value in expected]
    obs = [int(value) & 0xFF for value in observed]
    if exp == obs:
        return

    prefix = 0
    limit = min(len(exp), len(obs))
    while prefix < limit and exp[prefix] == obs[prefix]:
        prefix += 1

    detail = (
        f"{label}: sequences differ at index {prefix}; "
        f"expected { _fmt_bytes(exp) } observed { _fmt_bytes(obs) }"
    )

    if len(obs) < len(exp) and obs == exp[: len(obs)]:
        raise ScoreboardError(f"{detail}; missing {len(exp) - len(obs)} byte(s)")
    if len(obs) > len(exp) and obs[: len(exp)] == exp:
        raise ScoreboardError(f"{detail}; extra {len(obs) - len(exp)} byte(s)")
    if len(obs) == len(exp) and sorted(obs) == sorted(exp):
        raise ScoreboardError(f"{detail}; reordered bytes")
    if len(obs) > len(exp) and _is_subsequence(exp, obs):
        raise ScoreboardError(f"{detail}; duplicated byte(s)")
    if len(obs) < len(exp) and _is_subsequence(obs, exp):
        raise ScoreboardError(f"{detail}; dropped byte(s)")
    raise ScoreboardError(f"{detail}; corrupted or otherwise mismatched bytes")


def _is_subsequence(short: list[int], long: list[int]) -> bool:
    index = 0
    for value in long:
        if index < len(short) and short[index] == value:
            index += 1
    return index == len(short)


def _fmt_bytes(values: list[int]) -> str:
    return "[" + " ".join(f"{value:02x}" for value in values) + "]"


@dataclass
class ChannelState:
    name: str
    phase: str = PHASE_IDLE
    outstanding_accept: bool = False
    backpressure_samples: int = 0
    accepts: list[int] = field(default_factory=list)
    completions: int = 0
    history: list[str] = field(default_factory=list)


class HostScoreboard:
    """Track expected plans, observed pin transactions, phases, and reset epochs."""

    def __init__(self, seed: int | None = None) -> None:
        self.seed = seed
        self.epoch = 0
        self.expected = {"load": [], "tx": [], "rx": []}
        self.plan_registered = {"load": False, "tx": False, "rx": False}
        self.channels = {
            "load": ChannelState("load"),
            "tx": ChannelState("tx"),
            "rx": ChannelState("rx"),
        }
        self.aborted: list[str] = []
        self.failures: list[str] = []
        self.closed_epochs: list[dict] = []

    def begin_epoch(self) -> None:
        """Start a new reset epoch. Outstanding pin transactions are aborted.

        Completed or accepted payload mismatches from the closing epoch are
        checked before any observed state is discarded. A planned sequence may
        remain unfinished; reset may cancel those future transactions.
        """
        self._validate_closing_epoch()
        snapshot = {
            "epoch": self.epoch,
            "expected": {name: list(payload) for name, payload in self.expected.items()},
            "plan_registered": dict(self.plan_registered),
            "channels": {},
        }
        for channel in self.channels.values():
            snapshot["channels"][channel.name] = {
                "phase": channel.phase,
                "accepts": list(channel.accepts),
                "completions": channel.completions,
                "outstanding_accept": channel.outstanding_accept,
            }
            if channel.phase != PHASE_IDLE or channel.outstanding_accept:
                self.aborted.append(
                    f"epoch {self.epoch} {channel.name} aborted in phase {channel.phase}"
                )
            channel.phase = PHASE_IDLE
            channel.outstanding_accept = False
            channel.backpressure_samples = 0
            channel.accepts = []
            channel.completions = 0
            channel.history.append(f"epoch {self.epoch + 1} reset")
        self.closed_epochs.append(snapshot)
        self.expected = {"load": [], "tx": [], "rx": []}
        self.plan_registered = {"load": False, "tx": False, "rx": False}
        self.epoch += 1

    def _validate_closing_epoch(self) -> None:
        """Reject mismatches that reset must not erase.

        Storage accept and four-phase completion remain distinct: an accepted
        byte may still be aborted before return-to-idle, but its payload is
        checked against the expected prefix when a plan exists.
        """
        for name, state in self.channels.items():
            expected = self.expected[name]
            observed = list(state.accepts)
            if state.phase == PHASE_IDLE and not state.outstanding_accept:
                if state.completions != len(observed):
                    message = (
                        f"epoch {self.epoch} {name}: {len(observed)} storage accept(s) "
                        f"but {state.completions} completed handshake(s)"
                    )
                    self.failures.append(message)
                    raise ScoreboardError(self.diagnostics(message))
            if not self.plan_registered[name]:
                continue
            if len(observed) <= len(expected) and observed == expected[: len(observed)]:
                continue
            try:
                compare_byte_sequences(expected, observed, f"epoch {self.epoch} {name}")
            except ScoreboardError as exc:
                self.failures.append(str(exc).splitlines()[0])
                raise ScoreboardError(self.diagnostics(str(exc))) from exc
            message = (
                f"epoch {self.epoch} {name}: observed accepted payloads "
                f"{_fmt_bytes(observed)} are not a prefix of expected {_fmt_bytes(expected)}"
            )
            self.failures.append(message)
            raise ScoreboardError(self.diagnostics(message))

    def expect_load(self, payload: Iterable[int]) -> None:
        self.expected["load"] = [int(value) & 0xFF for value in payload]
        self.plan_registered["load"] = True

    def expect_tx(self, payload: Iterable[int]) -> None:
        self.expected["tx"] = [int(value) & 0xFF for value in payload]
        self.plan_registered["tx"] = True

    def expect_rx(self, payload: Iterable[int]) -> None:
        self.expected["rx"] = [int(value) & 0xFF for value in payload]
        self.plan_registered["rx"] = True

    def observe_pins(
        self,
        channel: str,
        request: bool,
        acknowledge: bool,
        payload: int | None = None,
    ) -> str:
        """Record one pin sample for a channel.

        `request` is load_req/tx_req for host-request channels and rx_valid
        for the RX channel. `acknowledge` is load_ack/tx_ack or rx_ack.
        Payload is required on the storage-accept transition.
        """
        state = self.channels[channel]
        phase = classify_phase(bool(request), bool(acknowledge))
        if state.phase == PHASE_IDLE and phase == PHASE_REQUEST:
            state.backpressure_samples = 0

        if phase not in LEGAL_TRANSITIONS[state.phase]:
            message = (
                f"epoch {self.epoch} {channel}: illegal handshake transition "
                f"{state.phase} -> {phase} (req/valid={int(request)} ack={int(acknowledge)})"
            )
            self.failures.append(message)
            raise ScoreboardError(self.diagnostics(message))

        if state.phase == PHASE_REQUEST and phase == PHASE_REQUEST:
            state.backpressure_samples += 1

        if state.phase == PHASE_REQUEST and phase == PHASE_ACK:
            if payload is None:
                message = (
                    f"epoch {self.epoch} {channel}: storage accept without a payload sample"
                )
                self.failures.append(message)
                raise ScoreboardError(self.diagnostics(message))
            state.accepts.append(int(payload) & 0xFF)
            state.outstanding_accept = True

        if state.phase == PHASE_RETURN and phase == PHASE_IDLE:
            if not state.outstanding_accept:
                message = (
                    f"epoch {self.epoch} {channel}: handshake completed with no outstanding accept"
                )
                self.failures.append(message)
                raise ScoreboardError(self.diagnostics(message))
            state.outstanding_accept = False
            state.completions += 1

        state.phase = phase
        state.history.append(
            f"epoch {self.epoch} {channel} {phase} "
            f"req={int(request)} ack={int(acknowledge)}"
        )
        return phase

    def check_channel(self, channel: str) -> None:
        state = self.channels[channel]
        if state.phase != PHASE_IDLE or state.outstanding_accept:
            raise ScoreboardError(
                self.diagnostics(
                    f"epoch {self.epoch} {channel}: transaction still outstanding "
                    f"in phase {state.phase}"
                )
            )
        compare_byte_sequences(self.expected[channel], state.accepts, f"epoch {self.epoch} {channel}")
        if state.completions != len(state.accepts):
            raise ScoreboardError(
                self.diagnostics(
                    f"epoch {self.epoch} {channel}: {len(state.accepts)} storage accept(s) "
                    f"but {state.completions} completed handshake(s)"
                )
            )

    def check_all(self) -> None:
        """Check every channel, including idle channels with no expected payload."""
        for channel in ("load", "tx", "rx"):
            self.check_channel(channel)

    def observed(self, channel: str) -> list[int]:
        return list(self.channels[channel].accepts)

    def diagnostics(self, message: str | None = None) -> str:
        lines = [
            f"scoreboard seed={self.seed} epoch={self.epoch}",
        ]
        if message:
            lines.append(message)
        for name, state in self.channels.items():
            lines.append(
                f"{name}: phase={state.phase} accepts={_fmt_bytes(state.accepts)} "
                f"completions={state.completions} outstanding={state.outstanding_accept} "
                f"backpressure_samples={state.backpressure_samples} "
                f"expected={_fmt_bytes(self.expected[name])} "
                f"plan_registered={self.plan_registered[name]}"
            )
        if self.aborted:
            lines.append("aborted: " + "; ".join(self.aborted))
        if self.failures:
            lines.append("failures: " + "; ".join(self.failures))
        if self.closed_epochs:
            for closed in self.closed_epochs:
                parts = []
                for name, state in closed["channels"].items():
                    parts.append(
                        f"{name} accepts={_fmt_bytes(state['accepts'])} "
                        f"completions={state['completions']} phase={state['phase']} "
                        f"expected={_fmt_bytes(closed['expected'][name])} "
                        f"plan_registered={closed['plan_registered'][name]}"
                    )
                lines.append(f"closed epoch {closed['epoch']}: " + "; ".join(parts))
        return "\n".join(lines)
