# PS/2 device-to-host receiver

Loadable PS/2 receiver program for the pin engine. There is no dedicated PS/2 hardware. The program is [sw/ps2_rx.asm](../sw/ps2_rx.asm). Host helpers are in [sw/ps2.py](../sw/ps2.py). Model checks are in [sw/test_ps2.py](../sw/test_ps2.py).

This page records model and integrated RTL simulation. It is not physical timing closure, silicon validation, gate-level verification, or a universal PS/2 compliance claim.

## Supported functionality

- Device-to-host reception only.
- 50 MHz system clock.
- Divider 250, instruction tick 5 us.
- Eleven-bit frames: start 0, eight data bits LSB first, odd parity, stop 1.
- Firmware parity and framing checks.
- One original payload byte published per valid frame.
- Open-drain CLK inhibition after every valid frame.
- Recovery after complete malformed frames without program reload.

Out of scope: host-to-device transmission, keyboard commands, scan-code interpretation, bidirectional PS/2, automatic timeout recovery of incomplete frames, physical electrical compliance, gate-level PS/2 simulation, and silicon validation.

## Pin mapping

| Protocol pin | Tiny Tapeout pin | Role | External connection |
| --- | --- | --- | --- |
| 0 | `uio[2]` | DATA, sampled as an input | Device DATA, pull-up required |
| 1 | `uio[3]` | CLK, sampled as an input and inhibited open-drain | Device CLK, pull-up required |
| 2 | `uio[4]` | Unused, remains released | None required |
| 3 | `uio[5]` | Unused, remains released | None required |

The firmware never drives DATA and never drives CLK HIGH. CLK is pulled LOW only by enabling the pin 1 output. Pin 1 output value is never written. Reset initializes `pins` to `0001`, so pin 1 is already 0. Enabling that output therefore drives CLK LOW. Releasing the output lets the external pull-up raise CLK.

During reset, loading, and ordinary reception, protocol pins remain released and `uio_oe` stays `0x42`. During CLK inhibition, `uio_oe` is `0x4A`.

## Clock, divider, and frame timing

The device owns the clock except while the ASIC inhibits CLK. Modeled legal windows:

| Parameter | Modeled range |
| --- | --- |
| CLK HIGH | 30–50 us |
| CLK LOW | 30–50 us |
| DATA transition after CLK rise | at least 5 us |
| DATA setup before CLK fall | 5–25 us |
| DATA stability | throughout CLK LOW |
| Continuous resolved CLK HIGH before a subsequent start DATA assertion | at least 50 us |

The ordinary 50 us maximum device LOW duration applies to device-generated clocks. It is not applied to a resolved LOW that the ASIC intentionally extends by inhibition.

The device must observe the resolved bus. If the ASIC holds CLK LOW, the device releases its own clock driver at the scheduled rise and waits. A new frame begins only after resolved CLK has remained HIGH continuously for 50 us. If CLK falls during that qualification interval, the interval restarts. Start DATA assertion and the first falling CLK edge are separate events: after 50 us HIGH, DATA is set up for at least 5 us before CLK falls.

## Instruction listing

```
 0  wait 1 pin 1            qualify CLK HIGH
 1  wait 0 pin 1            wait for the falling edge
 2  jmp pin 0, bad_start    start bit must be LOW
 3  set x, 8                eight data bits remain
 4  wait 1 pin 1            even-parity path
 5  wait 0 pin 1
 6  jmp x==0, even_parity
 7  in pin 0                sample DATA into ISR
 8  jmp pin 0, odd_count    DATA HIGH flips even to odd
 9  jmp x--, even_data
10  wait 1 pin 1            odd-parity path
11  wait 0 pin 1
12  jmp x==0, odd_parity
13  in pin 0
14  jmp pin 0, even_count   DATA HIGH flips odd to even
15  jmp x--, odd_data
16  jmp pin 0, check_stop   even data parity requires parity HIGH
17  jmp drain
18  jmp pin 0, drain        odd data parity requires parity LOW
19  wait 1 pin 1
20  wait 0 pin 1
21  jmp pin 0, accept       stop bit must be HIGH
22  jmp wait_idle_clk
23  set pindir 1, 1 [31]    inhibit CLK for 32 ticks
24  push
25  set pindir 1, 0         release CLK
26  jmp wait_idle_clk
27  set x, 9                invalid start: ten clocks remain
28  wait 1 pin 1            shared drain
29  wait 0 pin 1
30  jmp x--, drain
31  jmp wait_idle_clk
```

The assembled 66-byte image uses divider 250 and SHA-256 `ab29ce29d71eff7db0abb90407e3a75e2b6dbf3cea97bf54a5d7bff37018df6b`.

```sh
python3 sw/ps2.py
```

## Parity, X, ISR, and drain

Odd parity is computed by path, not by a stored parity bit. Address 4 is the even path: an even number of 1 data bits has been seen. Address 10 is the odd path. A HIGH data bit jumps to the opposite path's decrement. A LOW data bit stays on the current path. After eight samples, even data parity requires the received parity bit HIGH; odd data parity requires it LOW.

`X` counts remaining data bits on the receive paths. Invalid start sets `X` to 9 so the shared drain consumes the ten remaining clocks of a complete eleven-clock frame. Invalid parity enters the drain with `X` already 0, which consumes the stop clock and returns. There is no automatic timeout if those clocks never arrive.

`IN` shifts each sampled DATA bit into ISR bit 7. After eight LSB-first samples, the first data bit is in ISR bit 0, so `PUSH` publishes the original payload. Parity and stop are checked with `JMP PIN` and are not shifted into the published byte.

## Inhibition, RX store, and host retirement

The program inhibits CLK after every valid frame, including when the host is immediately responsive. Address 23 holds CLK LOW for 32 ticks = 160 us. `PUSH` then publishes ISR. If the previous RX byte is still unread, `PUSH` stalls and inhibition continues past 160 us. Address 25 releases CLK only after `PUSH` completes.

RX-store acceptance is the engine `PUSH`. Host retirement is the later four-phase handshake. `rx_valid` falls after synchronized `rx_ack` rises; that acknowledge assertion alone is not full retirement. The engine store remains unavailable until `rx_ack` returns LOW.

A second valid frame may complete while the first byte is unread and stall at `PUSH` with CLK inhibited. A third frame must not start while resolved CLK remains LOW.

## Consecutive frames and incomplete recovery

After inhibition release, the device waits for 50 us of continuous resolved CLK HIGH, then asserts start DATA, then waits the DATA setup before the first falling edge. Complete malformed frames are drained and followed by a later valid frame without reload.

If a frame stops producing clocks, the firmware waits indefinitely in `WAIT`. There is no timeout recovery. Reset and reload are the recovery path for an interrupted or incomplete frame.

## Timing characterization

Internal sampling delays are characterized with the Python model and instruction scheduling. Integrated RTL tests observe only external pins and do not infer `IN` or `JMP PIN` timestamps from those pins.

From an external falling CLK, the model measured these divider-250 digital bounds with the harness convention that a tick samples the previously registered synchronized pin value:

| Event | Model measurement |
| --- | --- |
| Start validation | 5.02 us |
| Data capture | 10.02 us |
| Data-dependent parity branch | 15.02 us |
| Received parity validation | 10.02 us |
| Stop validation | 5.02 us |
| CLK inhibition assertion | 10.02 us |

A conservative nominal digital bound for arbitrary asynchronous arrival is 15.04 us for the latest data-dependent parity branch. The corresponding minimum modeled LOW margin against a 30 us CLK LOW is 14.96 us. The 15.02 us model result is the measured harness bound, not a substitute for that conservative figure.

These numbers are digital simulation bounds. They do not include pad delay, metastability, or analog rise time. The two-flop synchronizer is the implemented metastability treatment; MTBF is not calculated here.

## Model verification

`sw/test_ps2.py` wraps the unchanged `Machine.tick()` model with a system-clock harness, pad resolve, two-flop synchronizer, and an independent device. Expected payloads and odd parity are computed from the offered frame, not from the firmware even/odd path.

Covered cases include P01–P16: assembly and idle, legal clock timing, all 256 payloads, invalid start/parity/stop, recovery, mixed traffic, unread RX, model reinitialization, phase and setup boundaries, open-drain inhibition, 160 us OE duration, 50 us restart measured from resolved CLK rise to start DATA assertion, and queued backpressure with blocked `PUSH` held at least 2.5 ms beyond the mandatory 160 us.

The earlier model restart measurement of about 54.98 us from CLK release to the next falling edge included a one-clock early start DATA assertion. The device now waits a full 50 us of continuous HIGH before asserting start DATA, then applies the separate DATA setup.

## RTL shell verification

Cocotb tests load the 66-byte image from `sw/ps2.py` through the Tiny Tapeout host pins. An independent device drives DATA and CLK through `uio_in` by read-modify-write. A passive checker reconstructs frames from resolved falling CLK edges and DATA levels.

The checker samples on the falling system-clock edge. Timing comparisons use a 40 ns observation tolerance, equal to two system clocks, because both edges of an interval are observed on that grid. The 50 us restart requirement itself is not relaxed.

Local RTL results, Verilator 5.052 and cocotb 2.0.1:

| Test | Result |
| --- | --- |
| P01 reset, load, idle, no spurious RX | passed |
| P02/P03 representative payloads and legal clock timing | passed |
| P04–P08 malformed-frame rejection and recovery | passed |
| P09 mixed consecutive traffic | passed |
| P10/P16 unread RX, 2.5 ms blocked `PUSH`, prolonged ACK, ordered retirement | passed |
| P11 reset during reception, inhibition, and blocked `PUSH`, then reload | passed |
| P12 phase, minimum setup, and minimum CLK LOW | passed |
| P13–P15 open-drain inhibition, 160 us OE, 50 us restart | passed |
| Bypassed stop-validation mutation | rejected |
| Shortened inhibition mutation | rejected |

The complete local cocotb RTL regression passed 48/48 tests, including the existing UART, SPI, and I2C cases. Gate-level PS/2 simulation has not been run. The historical `d7de6f3` gate-level run remains UART-only evidence.

## Remaining physical work

- Gate-level simulation of the PS/2 program.
- Physical pull-up, rise-time, and pad timing checks.
- Confirmation that synchronized sampling still meets the intended setup margin on silicon.

Do not treat these RTL results as gate-level, physical, or bidirectional PS/2 compliance.
