"""Passive SPI checker using Tiny Tapeout pins only.

The checker samples on the falling clock edge, reconstructs CS windows,
and verifies CPOL/CPHA polarity, edge counts, pulse widths, MOSI placement
and independent MSB-first wire order. It does not use the Python engine
model as an oracle.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from cocotb.triggers import FallingEdge
from cocotb.simtime import get_sim_time

from spi_peripheral import (
    MODE_TIMING,
    SYS_CLK_NS,
    assemble_msb_first,
    msb_first_bits,
    protocol_snapshot,
)

RUNNING_UIO_OE = 0x5E
RESET_UIO_OE = 0x42


class SpiCheckError(AssertionError):
    """Raised when observed SPI pins disagree with the selected mode."""


@dataclass
class SpiTiming:
    sclk_hz: int
    half_ns: float
    cs_setup_ns: float
    high_ns: float
    low_ns: float
    mosi_setup_cpha0_ns: float
    mosi_setup_cpha1_ns: float
    final_hold_ns: float
    cs_high_ns: float
    transaction_ns: float


def timing_for_sclk(sclk_hz: int) -> SpiTiming:
    if sclk_hz == 2_500_000:
        half_ns = 200.0
    elif sclk_hz == 1_250_000:
        half_ns = 400.0
    else:
        raise ValueError(f"unsupported SCLK {sclk_hz}")
    bit_ns = 2.0 * half_ns
    return SpiTiming(
        sclk_hz=sclk_hz,
        half_ns=half_ns,
        cs_setup_ns=half_ns,
        high_ns=half_ns,
        low_ns=half_ns,
        mosi_setup_cpha0_ns=half_ns - 40.0,
        mosi_setup_cpha1_ns=half_ns - 40.0,
        final_hold_ns=half_ns,
        cs_high_ns=half_ns,
        transaction_ns=17.0 * half_ns,
    )


@dataclass
class SpiTransaction:
    start_ns: float
    end_ns: float
    mosi_bits: list[int]
    miso_bits: list[int]
    leading_ns: list[float] = field(default_factory=list)
    trailing_ns: list[float] = field(default_factory=list)
    rise_ns: list[float] = field(default_factory=list)
    fall_ns: list[float] = field(default_factory=list)
    mosi_change_ns: list[float] = field(default_factory=list)

    @property
    def logical_mosi(self) -> int:
        return assemble_msb_first(self.mosi_bits)

    @property
    def logical_miso(self) -> int:
        return assemble_msb_first(self.miso_bits)


def snapshot_text(dut) -> str:
    snap = protocol_snapshot(dut)
    return (
        f"t={get_sim_time(unit='ns')} ns mosi={snap['mosi']} sclk={snap['sclk']} "
        f"cs={snap['cs']} miso={snap['miso']} uio_oe=0x{snap['uio_oe']:02x} "
        f"uio_out=0x{int(dut.uio_out.value):02x} uio_in=0x{int(dut.uio_in.value):02x}"
    )


class SpiMode0Checker:
    """Observe SPI transactions on external pins. Mode 0 remains the default."""

    def __init__(self, dut, sclk_hz: int = 2_500_000, mode: int = 0) -> None:
        if mode not in MODE_TIMING:
            raise ValueError(f"unsupported SPI mode {mode}")
        self.dut = dut
        self.mode = mode
        self.cpol = MODE_TIMING[mode]["cpol"]
        self.cpha = MODE_TIMING[mode]["cpha"]
        self.timing = timing_for_sclk(sclk_hz)
        self.transactions: list[SpiTransaction] = []
        self.errors: list[str] = []
        self.stopped = False
        self._task = None
        self._current: SpiTransaction | None = None
        self._prev = None
        self._cs_high_start: float | None = None
        self.saw_cs_assert = False

    def start(self):
        import cocotb

        self.stopped = False
        self._task = cocotb.start_soon(self.run())
        return self._task

    def stop(self) -> None:
        self.stopped = True
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def fail(self, message: str) -> None:
        text = f"{message}; {snapshot_text(self.dut)}"
        self.errors.append(text)
        raise SpiCheckError(text)

    def check_idle_contract(self, snap: dict[str, int], context: str) -> None:
        if snap["uio_oe"] != RUNNING_UIO_OE:
            self.fail(f"{context}: running uio_oe is 0x{snap['uio_oe']:02x}, expected 0x5E")
        if snap["oe"] != 0b0111:
            self.fail(f"{context}: protocol OE is 0b{snap['oe']:04b}, expected 0b0111")
        if snap["miso_driven"]:
            self.fail(f"{context}: MISO output enable is set")
        if snap["cs"] != 1:
            self.fail(f"{context}: CS# is not idle high")
        if snap["sclk"] != self.cpol:
            self.fail(f"{context}: SCLK is not idle CPOL={self.cpol}")

    def _leading(self, prev_sclk: int, sclk: int) -> bool:
        return prev_sclk == self.cpol and sclk != self.cpol

    def _trailing(self, prev_sclk: int, sclk: int) -> bool:
        return prev_sclk != self.cpol and sclk == self.cpol

    async def run(self) -> None:
        while not self.stopped:
            await FallingEdge(self.dut.clk)
            if int(self.dut.rst_n.value) == 0:
                self._current = None
                self._prev = None
                continue
            snap = protocol_snapshot(self.dut)
            now = float(get_sim_time(unit="ns"))
            if snap["uio_oe"] & 0x3C:
                if snap["miso_driven"]:
                    self.fail("MISO was driven by the ASIC")
                if snap["oe"] not in (0, 0b0111):
                    self.fail(f"unexpected protocol OE 0b{snap['oe']:04b}")
            prev = self._prev
            self._prev = snap
            if prev is None:
                if snap["cs_driven"] and snap["cs"] == 1:
                    self._cs_high_start = now
                continue
            cs = snap["cs"] if snap["cs_driven"] else 1
            prev_cs = prev["cs"] if prev["cs_driven"] else 1
            sclk = snap["sclk"] if snap["sclk_driven"] else self.cpol
            prev_sclk = prev["sclk"] if prev["sclk_driven"] else self.cpol
            if prev_cs == 1 and cs == 0:
                if self._current is not None:
                    self.fail("CS# asserted while a transaction was already active")
                if sclk != self.cpol:
                    self.fail("SCLK was not at CPOL at CS# assertion")
                if self.transactions and self._cs_high_start is not None:
                    high_ns = now - self._cs_high_start
                    if high_ns + 1e-9 < self.timing.cs_high_ns:
                        self.fail(
                            f"CS# high interval {high_ns} ns is below "
                            f"{self.timing.cs_high_ns} ns"
                        )
                self.saw_cs_assert = True
                self._current = SpiTransaction(
                    start_ns=now,
                    end_ns=now,
                    mosi_bits=[],
                    miso_bits=[],
                )
            if self._current is None:
                if snap["cs_driven"] and cs == 1 and sclk != self.cpol:
                    self.fail("SCLK left CPOL while CS# was inactive")
                if snap["cs_driven"] and cs == 1:
                    if prev_cs == 0 or self._cs_high_start is None:
                        self._cs_high_start = now
                continue
            current = self._current
            if snap["mosi"] != prev["mosi"]:
                current.mosi_change_ns.append(now)
                if self.cpha == 0 and sclk != self.cpol:
                    self.fail("MOSI changed during the CPHA=0 sample half-cycle")
            if self._leading(prev_sclk, sclk):
                if cs != 0:
                    self.fail("leading SCLK edge while CS# was inactive")
                if current.leading_ns:
                    half_ns = now - current.trailing_ns[-1]
                    if abs(half_ns - self.timing.half_ns) > 0.1:
                        self.fail(
                            f"SCLK CPOL half-period {half_ns} ns, expected "
                            f"{self.timing.half_ns} ns"
                        )
                else:
                    setup_ns = now - current.start_ns
                    if abs(setup_ns - self.timing.cs_setup_ns) > 0.1:
                        self.fail(
                            f"CS# setup {setup_ns} ns, expected {self.timing.cs_setup_ns} ns"
                        )
                if self.cpha == 0:
                    present_ns = current.start_ns + SYS_CLK_NS * 2.0
                    if current.mosi_change_ns and current.mosi_change_ns[-1] > current.start_ns:
                        present_ns = current.mosi_change_ns[-1]
                    mosi_setup = now - present_ns
                    if mosi_setup + 1e-9 < self.timing.mosi_setup_cpha0_ns:
                        self.fail(
                            f"MOSI setup {mosi_setup} ns, expected at least "
                            f"{self.timing.mosi_setup_cpha0_ns} ns"
                        )
                    current.mosi_bits.append(snap["mosi"])
                    current.miso_bits.append(snap["miso"])
                current.leading_ns.append(now)
                if sclk == 1:
                    current.rise_ns.append(now)
                else:
                    current.fall_ns.append(now)
            elif self._trailing(prev_sclk, sclk):
                half_ns = now - current.leading_ns[-1]
                if abs(half_ns - self.timing.half_ns) > 0.1:
                    self.fail(
                        f"SCLK active half-period {half_ns} ns, expected "
                        f"{self.timing.half_ns} ns"
                    )
                if self.cpha == 1:
                    present_ns = current.leading_ns[-1] + SYS_CLK_NS * 2.0
                    if (
                        current.mosi_change_ns
                        and current.mosi_change_ns[-1] > current.leading_ns[-1]
                    ):
                        present_ns = current.mosi_change_ns[-1]
                    mosi_setup = now - present_ns
                    if mosi_setup + 1e-9 < self.timing.mosi_setup_cpha1_ns:
                        self.fail(
                            f"MOSI setup {mosi_setup} ns, expected at least "
                            f"{self.timing.mosi_setup_cpha1_ns} ns"
                        )
                    current.mosi_bits.append(snap["mosi"])
                    current.miso_bits.append(snap["miso"])
                current.trailing_ns.append(now)
                if sclk == 1:
                    current.rise_ns.append(now)
                else:
                    current.fall_ns.append(now)
            if prev_cs == 0 and cs == 1:
                if sclk != self.cpol:
                    self.fail("CS# deasserted while SCLK was not at CPOL")
                if len(current.leading_ns) != 8 or len(current.trailing_ns) != 8:
                    self.fail(
                        f"transaction had {len(current.leading_ns)} leading and "
                        f"{len(current.trailing_ns)} trailing edges"
                    )
                if len(current.mosi_bits) != 8:
                    self.fail("final-bit capture did not complete before CS# release")
                hold_ns = now - current.trailing_ns[-1]
                if abs(hold_ns - self.timing.final_hold_ns) > 0.1:
                    self.fail(
                        f"final CS# hold {hold_ns} ns, expected {self.timing.final_hold_ns} ns"
                    )
                duration = now - current.start_ns
                if abs(duration - self.timing.transaction_ns) > 0.1:
                    self.fail(
                        f"transaction duration {duration} ns, expected "
                        f"{self.timing.transaction_ns} ns"
                    )
                current.end_ns = now
                self.transactions.append(current)
                self._current = None
                self._cs_high_start = now

    async def wait_transactions(self, count: int, timeout_ns: float) -> list[SpiTransaction]:
        waited = 0.0
        while waited <= timeout_ns:
            if self.errors:
                raise SpiCheckError(self.errors[-1])
            if len(self.transactions) >= count:
                return self.transactions[:count]
            await FallingEdge(self.dut.clk)
            waited += SYS_CLK_NS
        raise SpiCheckError(
            f"saw {len(self.transactions)} transactions, expected {count}; "
            + snapshot_text(self.dut)
        )

    def expect_logical_mosi(self, index: int, logical_tx: int) -> None:
        got = self.transactions[index].logical_mosi
        if got != logical_tx:
            raise SpiCheckError(
                f"transaction {index} MOSI 0x{got:02x}, expected 0x{logical_tx:02x}"
            )
        if self.transactions[index].mosi_bits != msb_first_bits(logical_tx):
            raise SpiCheckError(
                f"transaction {index} MOSI bits {self.transactions[index].mosi_bits} "
                f"are not MSB-first 0x{logical_tx:02x}"
            )


# Preserve the Mode 0 checker name used by existing tests.
SpiChecker = SpiMode0Checker
