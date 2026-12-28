# SPI Mode 0 controller program

Loadable SPI controller program for the pin engine. The program is [sw/spi_mode0.asm](../sw/spi_mode0.asm). Host-side image generation and byte reversal live in [sw/spi_mode0.py](../sw/spi_mode0.py). The program uses the existing ISA, divider, `out`/`in`/`pull`/`push` path and four-phase host interface. There is no dedicated SPI hardware.

This initial program performs single-byte CS-framed transactions. It does not hold CS# across multi-byte peripheral command sequences. The four-mode controller reference is [spi.md](spi.md).

This page records simulated behavior. It is not physical timing closure, silicon validation, or a universal peripheral-compatibility claim.

## Mode 0 requirements

| Item | Value |
| --- | --- |
| Role | Controller |
| Mode | 0 |
| CPOL / CPHA | 0 / 0 |
| Idle SCLK | Low |
| Chip select | Active low |
| Frame | One 8-bit full-duplex byte per CS# assertion |
| Clocking | Exactly eight complete SCLK cycles |
| MOSI | Prepared before each rising edge |
| Peripheral MOSI sample | Rising edge |
| Peripheral MISO launch | First bit after CS# assertion; later bits after falling edges |
| Completion | Automatic return to idle after each byte |

## External pin mapping

| Protocol pin | Tiny Tapeout pin | Role |
| --- | --- | --- |
| 0 | `uio[2]` | MOSI output |
| 1 | `uio[3]` | SCLK output |
| 2 | `uio[4]` | CS# output |
| 3 | `uio[5]` | MISO input |

The initialization idle pin value is `0b0100`: CS# high, SCLK low, MOSI low. Protocol output enables are `0b0111`. Running `uio_oe` is `0x5E`. MISO is never driven by the ASIC.

Between transactions, CS# remains high and SCLK remains low, while MOSI retains the final transmitted bit. Both `0b0100` and `0b0101` are therefore valid intertransaction pin states.

The program writes the initialization idle pin values before enabling the protocol output drivers. During reset and loading, protocol pins remain released and `uio_oe` stays `0x42`.

An external pull-up on CS# is recommended so the peripheral sees an inactive chip-select while the ASIC pins are released.

## Logical and raw byte order

The engine OSR and ISR operate LSB first. Logical SPI is MSB first. Host software therefore reverses each eight-bit payload:

| Direction | Logical byte | Raw engine byte |
| --- | --- | --- |
| TX | `0x96` | `0x69` |
| RX | `0x37` | `0xEC` |

`reverse8()` in `sw/spi_mode0.py` prepares the raw TX byte and recovers the logical RX byte. Independent verification reconstructs wire order from MSB-first bit lists and does not use `reverse8()` as the oracle.

## Assembly program

```
    set pins, 4
    set pindirs, 7
wait_tx:
    pull
    set x, 7
    set pin 2, 0
bits:
    out [3]
    set pin 1, 1
    in pin 3 [3]
    set pin 1, 0
    jmp x--, bits
    set pin 2, 0 [3]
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
| 4 | `set pin 2, 0` | `16'h2064` | Assert CS# |
| 5 | `out [3]` | `16'h4300` | Present MOSI; four ticks at 2.5 MHz |
| 6 | `set pin 1, 1` | `16'h2063` | Rising SCLK |
| 7 | `in pin 3 [3]` | `16'h8303` | Sample MISO one tick after the rise |
| 8 | `set pin 1, 0` | `16'h2062` | Falling SCLK |
| 9 | `jmp x--, bits` | `16'h0045` | Repeat for eight bits |
| 10 | `set pin 2, 0 [3]` | `16'h2364` | Final CS# hold; MOSI unchanged |
| 11 | `set pin 2, 1 [4]` | `16'h2465` | Deassert CS# and hold CS# high |
| 12 | `push` | `16'hA000` | Publish the raw ISR byte |
| 13 | `jmp wait_tx` | `16'h0002` | Next independent byte |

The program occupies 14 words. Addresses 14–31 are `jmp 0`.

The canonical source uses the 2.5 MHz delays. `program_for_sclk()` rewrites only the delay fields of the verified `out`, `in pin 3`, final CS# hold and CS# deassert instructions.

## Divider and scheduling

System clock 50 MHz, divider 2, instruction tick 40 ns. A scheduling instruction with delay `N` occupies `1+N` ticks. Divider values of at least 2 preview up to two instant instructions before the tick.

| SCLK | Half-period | Ticks per half | `out` / `in` delay | Final CS# hold delay | CS# high delay |
| --- | --- | --- | --- | --- | --- |
| 2.5 MHz | 200 ns | 5 | 3 | 3 | 4 |
| 1.25 MHz | 400 ns | 10 | 8 | 8 | 9 |

Divider remains 2 at both frequencies so the MISO sample stays one instruction tick after the rising edge.

## Cycle-level transaction timing

Relative to successful CS# assertion at 2.5 MHz:

| Tick | Event |
| --- | --- |
| 0 | Assert CS#. Preview has already taken `pull` and `set x, 7` |
| 1 | Present first MOSI bit |
| 5 | First rising edge |
| 6 | First `in pin 3` |
| 10 | First falling edge |
| 11 | Present second MOSI bit |
| 71 | Present final MOSI bit |
| 75 | Eighth rising edge |
| 76 | Final `in pin 3` |
| 80 | Eighth falling edge |
| 81–84 | Final CS# hold; last MOSI bit unchanged |
| 85 | Deassert CS# |
| 90 | `push`, then return to `pull` |
| 91 | Earliest next CS# assertion if the next TX byte is already waiting |

The eighth falling edge does not start a ninth clock or shift another bit. `jmp x--` falls through, and the next scheduling instruction holds CS# low without changing MOSI or SCLK.

Nominal 2.5 MHz intervals:

- CS# assertion to first rising edge: 200 ns
- SCLK high and low: 200 ns
- MOSI setup: 160 ns
- MOSI hold from a rising sample to the next MOSI change: 240 ns when adjacent bits differ
- Last falling edge to CS# deassertion: 200 ns
- CS# high between completed transactions: 240 ns when the next TX byte is already waiting

At 1.25 MHz the same structure uses 10-tick half-periods. First rise is tick 10, first `in` is tick 11, eighth fall is tick 160, CS# deasserts at tick 170, and `push` occurs at tick 180.

## Synchronizer compensation

The shell samples protocol inputs through:

```
pin_meta <= pin_pad
pin_sync <= pin_meta
```

The engine samples `pin_sync` on the `in` execution edge. Divider 2 places that `in` one instruction tick after the rising SCLK transition. On the system-clock edge that raises SCLK, `pin_meta` captures the current MISO level. The following clock updates `pin_sync`. The next instruction tick then consumes that synchronized value.

These events are distinct:

1. External Mode 0 sampling: the peripheral samples MOSI on the rising edge. MISO is already the current bit.
2. First synchronizer stage: `pin_meta` captures the pad.
3. Second synchronizer stage: `pin_sync` updates on the next clock.
4. `in` capture: the engine shifts `pin_sync` into the ISR.

The Python engine model samples `pin_in` directly and does not include the shell synchronizer. [sw/test_spi.py](../sw/test_spi.py) therefore models the two-flop delay in the test harness and leaves `Machine.tick()` unchanged. Shell tests observe only external Tiny Tapeout pins.

## CS# and host backpressure

`pull` stalls only while CS# is inactive. After eight bits the program deasserts CS# and only then `push`es. A blocked `push` therefore stalls while CS# is high and SCLK is low. Host backpressure does not stretch an active byte.

If the first received byte remains unread, a second TX byte can still complete a full CS# window. The second `push` then stalls. A further queued TX byte cannot start a new transaction until that `push` retires.

## Supported timing configurations

| SCLK | Divider | Image command |
| --- | --- | --- |
| 2.5 MHz | 2 | `python3 sw/spi_mode0.py --sclk 2500000` |
| 1.25 MHz | 2 | `python3 sw/spi_mode0.py --sclk 1250000` |

Both images are 66 bytes and start with divider bytes `02 00`. Drive the byte values, not the ASCII characters.

## Verification

Model checks in [sw/test_spi.py](../sw/test_spi.py) assemble the actual source, select both timing configurations, and generate expected wire bits independently of `reverse8()`.

Shell checks in [test/test.py](../test/test.py) use the Mode 0 peripheral in [test/host_interface/spi_peripheral.py](../test/host_interface/spi_peripheral.py) and the passive checker in [test/host_interface/spi_checker.py](../test/host_interface/spi_checker.py). Those tests load the assembled image through the four-phase interface and observe only external pins. The Python engine model is not the integrated SPI oracle.

```sh
make model
make verify
(cd test && make SIM=verilator EXTRA_ARGS=--timing)
```

Local results from 2026-12-27, run on this machine with Verilator 5.052:

| Check | Result |
| --- | --- |
| `make model` | 31 assembler/model unit tests passed, including SPI Mode 0 |
| SPI model | 14-word image, both frequency encodings, all 256 reversal inputs, all 256 TX values and all 256 RX values, directed pairs, consecutive bytes, blocked `push`, and model MISO delays of 0, 1, 3 and 5 clocks |
| Default cocotb RTL | 25 passing tests, including SPI S01–S15 |
| Icarus `(cd test && make)` | not run locally; `iverilog` is not installed on this machine |

S01–S15 cover initialization, TX starvation, CS# boundaries, eight clocks, timing, MOSI/MISO payloads, full duplex, Mode 0 edges, first and final bits, configured cocotb peripheral delays of 0/20/60/100 ns, consecutive transactions, RX backpressure, mid-transaction reset, and both SCLK frequencies. Existing UART, host-interface, engine, assembler and model regressions remained in the same run.

The cocotb SPI peripheral observes controller transitions on the falling system-clock edge. At 50 MHz that introduces a 10 ns observation offset. Configured delays of 0/20/60/100 ns therefore correspond to nominal RTL response delays of 10/30/70/110 ns relative to the controller output transition.

The Python model delay cases are separate. They use clock delays of 0, 1, 3 and 5 in the tick-model harness and do not include that cocotb falling-edge observation offset.

These local results are directed RTL and tick-model simulation. They do not demonstrate pad timing, board-level CS# pull-ups, gate-level SPI operation, or exhaustive peripheral timing.

## Known limitations

- This page describes Mode 0. Modes 1–3 are documented in [spi.md](spi.md).
- Each CS# assertion transfers exactly one byte.
- Multi-byte commands that require CS# to remain low are not supported.
- The controller does not implement SPI target/peripheral role.
- There is one TX byte and one RX byte of host-visible storage.
- Logical MSB-first order is a host software convention; the engine remains LSB first.
- Simulation does not prove physical setup/hold at the pads or compatibility with every Mode 0 peripheral.
- Gate-level SPI simulation has not been run for this program.
