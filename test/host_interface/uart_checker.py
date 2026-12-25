"""Pin-level UART frame checker for protocol pin 0.

The first sample on which the start bit is observed is sample 0 of that
start bit. The checker does not discard that sample.
"""

from __future__ import annotations


class UartCheckError(AssertionError):
    """Raised when a sampled UART frame does not match the expected 8-N-1 bits."""


def frame_bits(byte: int) -> list[int]:
    return [0] + [((byte >> i) & 1) for i in range(8)] + [1]


def check_uart_trace(
    samples: list[tuple[int, int]],
    byte: int,
    divider: int,
    require_oe: bool = True,
) -> None:
    """Check one 8-N-1 frame.

    Each sample is `(pin_level, output_enable)` for one ASIC clock.
    """
    if divider < 1:
        raise ValueError("divider must be at least 1")
    start = None
    for index, (level, oe) in enumerate(samples):
        if require_oe and not oe:
            continue
        if level == 0 and (oe or not require_oe):
            start = index
            break
    if start is None:
        raise UartCheckError(f"start bit missing for 0x{byte:02x}")

    expected = frame_bits(byte)
    needed = 10 * divider
    window = samples[start : start + needed]
    if len(window) < needed:
        raise UartCheckError(
            f"frame 0x{byte:02x} truncated: got {len(window)} samples, need {needed}"
        )

    for bit_i, exp_bit in enumerate(expected):
        for offset in range(divider):
            sample_i = bit_i * divider + offset
            level, oe = window[sample_i]
            if require_oe and not oe:
                raise UartCheckError(
                    f"frame 0x{byte:02x} bit {bit_i} clk {offset}: "
                    "protocol output enable deasserted"
                )
            if level != exp_bit:
                kind = "start" if bit_i == 0 else "stop" if bit_i == 9 else "data"
                raise UartCheckError(
                    f"frame 0x{byte:02x} {kind} bit {bit_i} clk {offset}: "
                    f"expected {exp_bit}, got {level}"
                )
