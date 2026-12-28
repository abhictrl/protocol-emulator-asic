# SPI controller programs

Loadable SPI controller programs for the pin engine. Mode 0 remains [sw/spi_mode0.asm](../sw/spi_mode0.asm). Modes 1–3 use the shared generator in [sw/spi.py](../sw/spi.py) and the CPHA=1 source [sw/spi_cpha1.asm](../sw/spi_cpha1.asm). There is no dedicated SPI hardware.

Each program performs single-byte CS-framed transactions. CS# is not held across multi-byte peripheral command sequences.

This page records simulated behavior. It is not physical timing closure, silicon validation, gate-level verification of Modes 1–3, or a universal peripheral-compatibility claim.

## Mode table

| Mode | CPOL | CPHA | Idle SCLK | Leading edge | Trailing edge | MOSI launch | MOSI sample | First MISO |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 0 | 0 | Low | Rise | Fall | Before leading | Leading | After CS# assertion |
| 1 | 0 | 1 | Low | Rise | Fall | After leading | Trailing | After first leading edge |
| 2 | 1 | 0 | High | Fall | Rise | Before leading | Leading | After CS# assertion |
| 3 | 1 | 1 | High | Fall | Rise | After leading | Trailing | After first leading edge |

All modes use active-low CS#, eight complete SCLK cycles, full-duplex bytes, and logical MSB-first transfers.

## External pin mapping

| Protocol pin | Tiny Tapeout pin | Role |
| --- | --- | --- |
| 0 | `uio[2]` | MOSI output |
| 1 | `uio[3]` | SCLK output |
| 2 | `uio[4]` | CS# output |
| 3 | `uio[5]` | MISO input |

Protocol output enables are `0b0111`. Running `uio_oe` is `0x5E`. MISO is never driven by the ASIC.

Initialization idle pins are `0b0100` for CPOL=0 and `0b0110` for CPOL=1. The program writes CS# and the idle SCLK level before enabling protocol outputs. Between transactions CS# is high and SCLK equals CPOL, while MOSI retains the final transmitted bit.

During reset and loading, protocol pins remain released and `uio_oe` stays `0x42`. An external pull-up on CS# is recommended while the ASIC pins are released.

## Logical and raw byte order

The engine OSR and ISR operate LSB first. Host software reverses each eight-bit payload. Logical TX `0x96` becomes raw `0x69`. A peripheral response of logical `0x37` is published as raw `0xEC`.

## Program selection

```sh
python3 sw/spi_mode0.py --sclk 2500000
python3 sw/spi.py --mode 0 --sclk 2500000
python3 sw/spi.py --mode 1 --sclk 2500000
python3 sw/spi.py --mode 2 --sclk 1250000
python3 sw/spi.py --mode 3 --sclk 1250000
```

`sw/spi_mode0.py` remains the Mode 0 CLI and produces the same images as `sw/spi.py --mode 0`. Both images are 66 bytes and start with divider bytes `02 00`. Drive the byte values, not the ASCII characters.

## Software architecture

Two scheduling families are used:

- CPHA=0: canonical Mode 0 source. Mode 2 rewrites only the verified idle-pin and SCLK polarity sites.
- CPHA=1: canonical Mode 1 source. Mode 3 rewrites only the verified idle-pin and SCLK polarity sites.

Frequency selection rewrites only verified delay fields. Divider remains 2 at 2.5 MHz and 1.25 MHz.

## Instruction scheduling

Let `H` be the instruction ticks per half-period. `H=5` at 2.5 MHz and `H=10` at 1.25 MHz. A scheduling instruction with delay `N` occupies `1+N` ticks.

### CPHA=0

Mode 0 listing and encodings remain those in [spi_mode0.md](spi_mode0.md). Relative to CS# assertion at tick 0:

| Event | Tick |
| --- | --- |
| CS# assertion | 0 |
| First MOSI | 1 |
| First leading edge | H |
| First `in` | H+1 |
| First trailing edge | 2H |
| Eighth trailing edge | 16H |
| CS# deassertion | 17H |
| Earliest `push` | 18H |

Mode 2 uses the same ticks with inverted SCLK polarity.

Occupied instruction count: 14 words.

### CPHA=1

Canonical Mode 1 source at 2.5 MHz:

```
    set pins, 4
    set pindirs, 7
wait_tx:
    pull
    set x, 7
    set pin 2, 0 [4]
bits:
    set pin 1, 1
    out [3]
    set pin 1, 0
    in pin 3 [3]
    jmp x--, bits
    set pin 2, 1 [4]
    push
    jmp wait_tx
```

| Addr | Instruction | Encoding | Role |
| --- | --- | --- | --- |
| 0 | `set pins, 4` | `16'h2004` | Idle pin values while still released |
| 1 | `set pindirs, 7` | `16'h2027` | Drive MOSI, SCLK and CS# |
| 2 | `pull` | `16'h6000` | Take a TX byte, or stall while CS# is high |
| 3 | `set x, 7` | `16'h2047` | Eight-bit loop count |
| 4 | `set pin 2, 0 [4]` | `16'h2464` | Assert CS# and hold idle SCLK for H ticks |
| 5 | `set pin 1, 1` | `16'h2063` | Leading edge |
| 6 | `out [3]` | `16'h4300` | Present MOSI one tick after leading |
| 7 | `set pin 1, 0` | `16'h2062` | Trailing edge |
| 8 | `in pin 3 [3]` | `16'h8303` | Sample MISO one tick after trailing |
| 9 | `jmp x--, bits` | `16'h0045` | Repeat for eight bits |
| 10 | `set pin 2, 1 [4]` | `16'h2465` | Deassert CS# and hold CS# high |
| 11 | `push` | `16'hA000` | Publish the raw ISR byte |
| 12 | `jmp wait_tx` | `16'h0002` | Next independent byte |

Occupied instruction count: 13 words. Addresses 13–31 are `jmp 0`.

Relative to CS# assertion at tick 0:

| Event | Tick |
| --- | --- |
| CS# assertion | 0 |
| First leading edge | H |
| First MOSI | H+1 |
| First trailing edge | 2H |
| First `in` | 2H+1 |
| Eighth leading edge | 15H |
| Final MOSI | 15H+1 |
| Eighth trailing edge | 16H |
| Final `in` | 16H+1 |
| CS# deassertion | 17H |
| Earliest `push` | 18H |

The final `in` hold supplies the CS# hold after the eighth trailing edge. Mode 3 uses the same ticks with inverted SCLK polarity.

`pull` and a blocked `push` stall only while CS# is inactive and SCLK is at CPOL.

## Timing tables

| SCLK | H | Half-period | CS# setup | MOSI setup | Final CS# hold | CS# assert to deassert |
| --- | --- | --- | --- | --- | --- | --- |
| 2.5 MHz | 5 | 200 ns | 200 ns | 160 ns | 200 ns | 3400 ns |
| 1.25 MHz | 10 | 400 ns | 400 ns | 360 ns | 400 ns | 6800 ns |

## Synchronizer compensation

The shell samples protocol inputs through two flops. The engine samples `pin_sync` on the `in` execution edge. Divider 2 places that `in` one instruction tick after the sampling edge: the leading edge for CPHA=0, and the trailing edge for CPHA=1.

The Python engine model samples `pin_in` directly. Model tests therefore include a two-flop harness and leave `Machine.tick()` unchanged.

## Verification

Model checks assemble the actual sources, preserve Mode 0 image identity, and reconstruct MSB-first wire order independently of `reverse8()`.

Shell checks use the pin-level peripheral and checker. Those tests observe only external pins.

```sh
make model
make verify
(cd test && make SIM=verilator EXTRA_ARGS=--timing)
```

Local results from 2026-12-27, run on this machine with Verilator 5.052:

| Check | Result |
| --- | --- |
| `make model` | 37 assembler/model unit tests passed, including SPI Modes 0–3 |
| SPI model | Mode 0 image identity, all eight mode/frequency combinations, all 256 TX values and all 256 RX values in each combination, consecutive bytes, starvation, backpressure, and model delays |
| Default cocotb RTL | 27 passing tests, including Mode 0 S01–S15 and Modes 1–3 directed cases |
| Local Icarus `(cd test && make)` | not run locally; `iverilog` is not installed on this machine |
| Independent snapshot review | Icarus Verilog 12.0, cocotb 2.0.1: 27/27 RTL shell tests passed. This is separate from the local Verilator results above. |

The cocotb SPI peripheral observes controller transitions on the falling system-clock edge. At 50 MHz that introduces a 10 ns observation offset. Configured delays of 0/20/60/100 ns therefore correspond to nominal RTL response delays of 10/30/70/110 ns relative to the controller output transition.

Python model delay cases are separate. They use clock delays of 0, 1, 3 and 5 in the tick-model harness.

## Known limitations

- Each CS# assertion transfers exactly one byte.
- Multi-byte commands that require CS# to remain low are not supported.
- The controller does not implement SPI target/peripheral role.
- There is one TX byte and one RX byte of host-visible storage.
- Logical MSB-first order is a host software convention; the engine remains LSB first.
- Simulation does not prove physical setup/hold at the pads or compatibility with every SPI peripheral.
- Gate-level SPI simulation has not been run for Modes 1–3.
