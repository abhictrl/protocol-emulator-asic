# UART receiver program

Loadable 8-N-1 receive program for the pin engine. The program is [sw/uart_rx.asm](../sw/uart_rx.asm). It uses the existing ISA, divider, `wait`/`in`/`push` path and four-phase host RX handshake. There is no dedicated UART receive hardware.

UART transmit and UART receive are separate loadable programs. A running image does not switch between them. Reload requires reset.

This page records simulated behavior, including the gate-level cocotb pass on commit `d7de6f3`. It is not complete physical sign-off, silicon validation, or an exhaustive baud-tolerance claim.

## Receiver architecture

The host loads a 66-byte image: divider, then the 12-word program padded to 32 instructions. After the 66th completed handshake the engine starts automatically.

Protocol pin 0 stays an input. The program waits for idle high, detects a falling start edge, validates the start midpoint, samples eight LSB-first data bits, validates the stop midpoint, and `push`es a valid byte. Malformed frames are discarded without publication. The program then rearms.

Received bytes leave through the existing one-byte engine store and the four-phase handshake on `uo_out[7:0]`, `uio[6]` (`rx_valid`) and `uio[7]` (`rx_ack`).

## External pin mapping

| Pin | Role during UART RX |
| --- | --- |
| `uio[2]` | Protocol pin 0, UART RX. Host or external source drives this input. Idle high. |
| `uio[5:3]` | Protocol pins 1–3. Unused. Remain inputs. |
| `uo_out[7:0]` | Received byte while the RX handshake is active |
| `uio[6]` | Registered `rx_valid` |
| `uio[7]` | Host `rx_ack` |
| `uio[1:0]` | Load/TX handshake. Unused by this program after load. |

Reset and this program both leave `pindirs = 0`, so `uio_oe[5:2] = 0`. The shell continues to drive only `uio[1]` and `uio[6]`.

The Tiny Tapeout shell samples `uio[5:2]` through a two-flop synchronizer. The Python tick model samples `pin_in` directly and does not include that synchronizer.

## Assembly program

```
arm:
    wait 1 pin 0
    wait 0 pin 0
    set pindirs, 0 [14]
    jmp pin 0, arm
    set pindirs, 0 [30]
    set x, 7
bits:
    in pin 0 [30]
    jmp x--, bits
    jmp pin 0, valid
    jmp arm
valid:
    push
    jmp arm
```

| Addr | Instruction | Encoding | Role |
| --- | --- | --- | --- |
| 0 | `wait 1 pin 0` | `16'hC020` | Require idle or stop high |
| 1 | `wait 0 pin 0` | `16'hC000` | Detect the start falling level |
| 2 | `set pindirs, 0 [14]` | `16'h2E20` | Keep pins released; wait 15 ticks |
| 3 | `jmp pin 0, arm` | `16'h0060` | Reject a start bit that has already returned high |
| 4 | `set pindirs, 0 [30]` | `16'h3E20` | Wait 31 ticks from start midpoint to D0 |
| 5 | `set x, 7` | `16'h2047` | Eight data samples |
| 6 | `in pin 0 [30]` | `16'h9E00` | Sample one data bit and wait 31 ticks |
| 7 | `jmp x--, bits` | `16'h0046` | Repeat for eight bits |
| 8 | `jmp pin 0, valid` | `16'h006A` | Accept a high stop bit |
| 9 | `jmp arm` | `16'h0000` | Discard a framing error |
| 10 | `push` | `16'hA000` | Publish the ISR byte |
| 11 | `jmp arm` | `16'h0000` | Rearm |

The program occupies 12 words. Addresses 12–31 are `jmp 0`. Addresses 9 and 11 also encode as `16'h0000` because `arm` is address 0.

`set pindirs, 0` is a scheduling no-op used as a timed wait. The ISA has no dedicated delay instruction. Delay 14 occupies 15 ticks. Delay 30 occupies 31 ticks.

## Divider derivation

The 50 MHz system clock and 31 ticks per bit give:

```
divider = round(50e6 / (baud * 31))
actual_baud = 50e6 / (divider * 31)
```

| Target baud | Divider | Actual baud | Error |
| --- | --- | --- | --- |
| 115200 | 14 | 115207.37 | +64 ppm |
| 57600 | 28 | 57603.69 | +64 ppm |
| 9600 | 168 | 9600.61 | +64 ppm |

The same instruction words are used at every tested baud. Only the divider changes. 64 ppm is the programmed rate error against the nominal baud. It is not a measured tolerance limit.

## Bit period and start validation

One UART bit is 31 instruction ticks. After a successful start detection, tick 0 is the tick on which `wait 0 pin 0` completes.

That same tick also executes `set pindirs, 0 [14]`, because a tick that begins with `wait` still has a two-step budget. The delay then occupies ticks 1–14. Tick 15 executes `jmp pin 0, arm`. If pin 0 is still low, the jump falls through and `set pindirs, 0 [30]` runs on the same tick.

The 15-tick half-bit wait places start validation near the middle of the start bit, subject to the phase of the falling edge relative to the instruction tick and, on the shell, the two-flop synchronizer.

## Sampling schedule

Tick model observations for a start detected on tick 0:

| Event | Tick |
| --- | --- |
| Start detection | 0 |
| Start validation | 15 |
| D0 | 46 |
| D1 | 77 |
| D2 | 108 |
| D3 | 139 |
| D4 | 170 |
| D5 | 201 |
| D6 | 232 |
| D7 | 263 |
| Stop validation | 294 |

D0 is 31 ticks after start validation. Each later data sample is 31 ticks after the previous one. Stop validation is 31 ticks after D7.

A successful `push` can occur on tick 294 when RX storage is free. External `rx_valid` rises later, after the host RX controller observes the engine byte and holds `uo_out` stable for one ASIC clock.

Shell tests treat publication before 9.25 wire bits from the observed start edge as too early. The stop bit begins at wire bit 9.0, and nominal stop-bit validation occurs near 9.5. The 9.25 value is a conservative early-publication guard for the currently tested ±2% transmitter baud offsets. It is not the actual sampling instant.

## Preview and tick execution

Divider values used here are at least 14, so the engine can preview up to two instant instructions before a tick and then finish up to two steps on the tick.

- `wait`, `jmp pin` and `push` execute only on the tick and sample pins there.
- `set x` and `jmp x--` are instant and previewable.
- `in` and `set pindirs` are scheduling instructions. They execute on the tick and then hold for `delay` further ticks.

After the D0–D7 hold expires, the next tick begins with `jmp x--, bits`. Preview takes that jump, then stops at `in`. The tick executes `in`. That is why consecutive data samples stay 31 ticks apart.

On the stop-validation tick, preview executes `jmp x--` after the eighth sample, then stops at `jmp pin 0`. The tick evaluates the stop bit. If the pin is high, `push` can run on the same tick. If RX storage is occupied, `push` stalls and the pins remain unchanged.

## LSB-first ISR behavior

`in pin 0` shifts the sampled bit into ISR bit 7 and shifts the previous ISR right. The first UART data bit is the least-significant bit. After eight samples that first bit sits in ISR bit 0 and the last bit sits in ISR bit 7. `push` copies that ISR byte to the RX store.

## False-start and framing-error rejection

A low pulse that returns high before start validation takes `jmp pin 0, arm`. No byte is published.

If the stop midpoint is low, the program jumps to `arm` without `push`. The sampled ISR value is discarded. There is no framing-error status bit and no host-visible error code. Invalid frames are silently discarded.

Sampling is single-point. There is no majority vote and no additional start-bit filter beyond the midpoint check.

## Consecutive reception

After `push`, `jmp arm` returns to `wait 1 pin 0`. A normal stop bit is still high at that point, so the program can rearm during the stop bit and catch the next start edge. Back-to-back frames with one stop bit and no extra idle gap are supported when the host retires each published byte promptly.

## Supported and tested baud rates

Local simulation covered 9600, 57600 and 115200 baud with the divider values above. Other rates are not claimed. Exhaustive tolerance across frequency error, duty-cycle error, noise and synchronizer phase is not claimed.

The Python model additionally exercised all 256 byte values at those three rates, plus transmitter offsets of −2%, nominal and +2% with deterministic start-phase offsets.

## Host servicing requirements

Continuous reception requires the host to complete the four-phase RX handshake while the program is receiving later frames. After `push`, the program can collect the next frame into the ISR and then stall on the following `push` if the previous byte is still unread.

The host must:

- drive UART idle high on `uio[2]`
- load the 66-byte image through the existing four-phase interface
- wait for `rx_valid`, sample `uo_out[7:0]`, raise `rx_ack`, wait for `rx_valid` to fall, then drop `rx_ack`
- keep protocol output enables released; this program never drives `uio[5:2]`

The default host-driver timeout is shorter than a complete slow UART frame. UART RX tests use a local timeout derived from the baud rate.

## Backpressure limitations

There is one RX byte of host-visible storage. An unread byte is not overwritten. A second completed frame can wait in the ISR while `push` is stalled. A later frame that arrives while the program is stalled on `push` can be lost.

Arbitrary or unlimited host stalls are not required to be lossless. This program does not add a second RX buffer.

## Reset and recovery

Reset clears instruction memory, the engine RX flag and the host RX handshake. A partial frame is not published across reset. Recovery requires the normal startup wait and a complete 66-byte reload. The UART line should be returned to idle high before or during that reload.

## Example assembler commands

```sh
python3 sw/pio_model.py --assemble sw/uart_rx.asm --divider 14
python3 sw/pio_model.py --assemble sw/uart_rx.asm --divider 28
python3 sw/pio_model.py --assemble sw/uart_rx.asm --divider 168
```

Divider 14 produces the 66-byte stream starting `0e 00 20 c0 00 c0 20 2e`. Drive the byte values, not the ASCII characters.

## Verification

Model checks live in [sw/test_uart_rx.py](../sw/test_uart_rx.py). They assemble the actual `sw/uart_rx.asm` source and generate UART edges from the requested wire baud and the 50 MHz clock. They do not take bit periods from the receiver divider.

Shell checks live in [test/test.py](../test/test.py) and use [test/host_interface/uart_rx_driver.py](../test/host_interface/uart_rx_driver.py). Those tests load the assembled image through the four-phase interface, drive `uio_in[2]`, read `uo_out[7:0]`, observe `uio_out[6]`, and complete `rx_ack` on `uio_in[7]`. The Python engine model is not the oracle for those integrated tests.

```sh
make model
make verify
(cd test && make SIM=verilator EXTRA_ARGS=--timing)
```

Local results from 2026-12-27, run on this machine with Verilator 5.052:

| Check | Result |
| --- | --- |
| `make model` | UART TX model checks passed; 20 assembler/model unit tests passed, including UART RX |
| UART RX model | 12-word image, divider encodings, sampling schedule, all 256 values at 9600/57600/115200, consecutive frames, idle, false start, invalid stop, extended low, blocked `push`, −2%/nominal/+2% baud with phase offsets |
| Default cocotb RTL | 19 passing tests, including U01–U10, with the original 8.5-bit publication guard |
| Default cocotb RTL after the 9.25-bit guard | 19 passing tests, including U01–U10 |
| Icarus `(cd test && make)` | not run locally; `iverilog` is not installed on this machine |

U01–U10 cover idle, valid payloads, false start, framing error, extended low, back-to-back frames, asynchronous phase and ±2% baud at 115200, the three baud rates, RX backpressure, and reset during reception.

Independent review on 2026-12-27, executed separately from the local Verilator runs:

| Check | Result |
| --- | --- |
| Simulator | Icarus Verilog 12.0, cocotb 2.0.1 |
| Default cocotb regression | 19/19 passed |
| Isolated host-interface regression | 18/18 passed |
| Python assembler/model tests | 20/20 passed |
| Host helper unit tests | 41/41 passed |
| Strengthened 9.25-bit UART RX publication guard | 10/10 UART RX tests passed in a scratch copy |

These local results are directed RTL and tick-model simulation. They do not by themselves demonstrate board timing or exhaustive baud tolerance.

Gate-level cocotb for commit `d7de6f3` passed the same default suite, including UART RX U01–U10, in [GitHub Actions run 52067725208](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/52067725208). That result is gate-level simulation of the hardened netlist. It is not silicon validation.
