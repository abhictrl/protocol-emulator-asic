# Pin engine instruction set

One state machine that bit-bangs pins. The shape follows the RP2040 PIO: a program counter, a scratch register, an output shift register, an input shift register, and a clock divider. It is not a CPU. The SPI controller programs are described in [spi.md](spi.md). The I2C write controller is described in [i2c.md](i2c.md). The PS/2 device-to-host receiver is described in [ps2.md](ps2.md).

The UART transmit program below has passed in [src/pio_sm.sv](../src/pio_sm.sv) under [tb/pio_sm_tb.sv](../tb/pio_sm_tb.sv). The UART receive program is a separate loadable image described in [uart_rx.md](uart_rx.md). The SPI controller programs are separate loadable images described in [spi.md](spi.md). The I2C write controller and PS/2 device-to-host receiver are separate loadable images described in [i2c.md](i2c.md) and [ps2.md](ps2.md). The H6 shell in [src/tt_um_abhictrl_protocol_emulator.sv](../src/tt_um_abhictrl_protocol_emulator.sv) loads programs through the four-phase host port, accepts TX bytes into a one-byte buffer, presents received bytes through the four-phase RX handshake, and can execute autonomous pin programs and UART frames ([tb/tt_um_tb.sv](../tb/tt_um_tb.sv)). Pin sampling, `wait`, `in`, `push` and `rx_read` remain covered by the standalone engine benches. The assembler in [sw/pio_model.py](../sw/pio_model.py) matches the reset image and the directed frames.

## Registers

| Name | Width | Meaning |
| --- | --- | --- |
| `pc` | 5 | Instruction address, 0..31 |
| `x` | 8 | Scratch count. `set x` zero-extends a 5-bit immediate |
| `osr` | 8 | Output shift register. Bit 0 is the next bit shifted onto a pin |
| `isr` | 8 | Input shift register. `in` shifts a sampled pin into bit 7 |
| `pins` | 4 | Protocol pin values. Reset is `0001` so a UART line idles high |
| `pindirs` | 4 | Protocol output enables. 1 means drive |
| `rx_data` | 8 | Last byte accepted by `push` |
| `clk_div` | 16 | System clocks per instruction tick. Must be at least 1 |

Reset (`rst_n` low) clears `pc`, `x`, `osr`, `isr`, `pindirs`, delays, `rx_data`, the receive flag and the load counter, sets `pins` to `0001`, and restores the divider parameter (434). The shell uses a shared internal reset, clears instruction memory, releases protocol pins 0–3, and drives `uio_oe = 8'h42`. The standalone UART bench instead sets `LOAD_UART_IMAGE` to preload the program below.

## Tick

The machine counts system clocks. A tick happens every `clk_div` clocks. The UART program uses `clk_div = 434`, so one tick is one bit at 50 MHz: 115207.4 baud, 64 ppm above 115200.

At divider ≥ 2 the machine runs at most four instructions per tick: **instant** instructions first, then at most one **scheduling** instruction. Instant instructions are jumps, `set x`, `pull`, `push` and `wait`. They do not hold the pins. A scheduling instruction (`set pins`, `set pindirs`, `set pin`, `set pindir`, `out`, `in`) holds the result for `1 + delay` ticks. `pull` is instant when a byte is waiting, and it stalls on its own address when no byte is waiting. `push` stalls while a previous received byte is still waiting for `rx_read`. `wait` stalls until the selected pin matches. A stall holds the current pins and does not advance `pc`.

The core reads at most **two instructions per system clock**. Before a tick it previews up to two previewable instant steps from committed state. The tick finishes up to two steps and commits the result. No preview changes visible state. `pull` samples valid and data only on the tick edge. `wait`, `in` and `jmp pin` also execute only on the tick, and they sample the synchronized pin inputs there. If valid is low, steps before that `pull` still count; the machine discards any speculative steps after it. At most one byte is accepted per tick (`din_ready` pulses on the core); a second `pull` waits at its own address.

Because `wait`, `push` and `jmp pin` are not previewed, a tick that begins with one of those instructions has a two-step budget. Later ticks resume the remaining chain.

**Compatibility:** divider 1 has no preview clock, so its budget is two instructions per tick. A programmed zero defensively behaves like 1. Longer chains resume on the next tick. Use divider ≥ 2 for the UART program's `pull`, `set pins` chain. Pausing `run` discards the preview and restarts the divider, not the program.

`delay` is 5 bits. Scheduling instructions ignore it when it is 0, so the hold is exactly one tick. Instant instructions ignore `delay`, except `jmp pin`, which stores the pin index in that field.

## Encoding

Each instruction is 16 bits.

```
15 14 13 | 12 11 10 9 8 | 7 6 5 | 4 3 2 1 0
opcode   | delay        | op-a  | op-b
```

| Opcode | Bits 15:13 | Class | op-a | op-b |
| --- | --- | --- | --- | --- |
| `jmp` | `000` | instant | condition | address |
| `set` | `001` | see dest | destination | immediate |
| `out` | `010` | scheduling | ignored | ignored |
| `pull` | `011` | instant, or stall | ignored | ignored |
| `in` | `100` | scheduling | ignored | pin 0..3 |
| `push` | `101` | instant, or stall | ignored | ignored |
| `wait` | `110` | instant, or stall | polarity | pin 0..3 |
| reserved | `111` | instant nop | ignored | ignored |

`jmp` conditions:

| op-a | Name | Effect |
| --- | --- | --- |
| `000` | always | `pc <= address` |
| `001` | `x==0` | branch if `x` is 0, else `pc + 1` |
| `010` | `x--` | if `x` is not 0, `x <= x - 1` and branch; if `x` is 0, `x` stays 0 and `pc + 1` |
| `011` | `pin` | branch if the pin in the delay field is high, else `pc + 1` |
| other | — | treated as always |

`set` destinations:

| op-a | Name | Class | Effect |
| --- | --- | --- | --- |
| `000` | `pins` | scheduling | `pins <= immediate` |
| `001` | `pindirs` | scheduling | `pindirs <= immediate` |
| `010` | `x` | instant | `x <= immediate` |
| `011` | `pin` | scheduling | `pins[op-b[4:1]] <= op-b[0]`; other pins stay |
| `100` | `pindir` | scheduling | `pindirs[op-b[4:1]] <= op-b[0]`; other directions stay |
| other | — | instant nop | `pc + 1` |

`out` shifts `osr` right by one. `pins[0]` becomes the bit that shifted out. `pins[3:1]` do not change, so a later `set pin` can raise a clock without rewriting the data bit. `pull`, when a byte is waiting, loads that byte into `osr` and consumes it. The byte is little-endian on the wire: bit 0 leaves first.

`in pin N` samples protocol pin `N` and shifts that bit into `isr[7]`. After eight samples of an LSB-first stream, the first bit is in `isr[0]`. `push` copies `isr` to `rx_data` and raises the receive flag. `wait 0 pin N` and `wait 1 pin N` stall until that pin is low or high.

## UART transmit program

Divider 434. One tick is one bit. The first tick drives pin 0. `pull` then stalls with the line high until the host presents a byte. The start bit is the scheduling instruction on that same tick, so a waiting byte does not insert an extra bit of idle.

| Addr | Instruction | Encoding | Why |
| --- | --- | --- | --- |
| 0 | `set pindirs, 1` | `16'h2021` | drive protocol pin 0 |
| 1 | `pull` | `16'h6000` | take the next byte, or stall |
| 2 | `set pins, 0` | `16'h2000` | start bit, one tick |
| 3 | `set x, 7` | `16'h2047` | eight data bits still to send after this setup |
| 4 | `out` | `16'h4000` | next data bit, one tick |
| 5 | `jmp x--, 4` | `16'h0044` | seven more data bits, then fall through |
| 6 | `set pins, 1` | `16'h2001` | stop bit, one tick |
| 7 | `jmp 1` | `16'h0001` | next byte |

`set x, 7` is instant, and so is `jmp x--`. The eight `out` instructions are the eight data bits. A frame on `pins[0]` is therefore 10 ticks: start, eight data bits LSB first, stop. If the next byte is already waiting, the next start bit is the tick after the stop bit. If it is not, the line stays 1 while `pull` stalls.

Addresses 8..31 are `16'h0000` (`jmp 0`) in the hand-written image. They are not reached.

## Assembling a host image

From the repository root:

```sh
python3 sw/pio_model.py --assemble sw/uart_tx.asm --divider 434
python3 sw/pio_model.py --assemble sw/uart_rx.asm --divider 14
python3 sw/spi_mode0.py --sclk 2500000
python3 sw/spi.py --mode 1 --sclk 2500000
python3 sw/i2c.py --scl 100000
python3 sw/ps2.py
```

The output is 66 space-separated hex bytes in write order, starting `b2 01 21 20 00 60`. Drive the **byte values**, not the ASCII characters. Python callers can use `load_stream(assemble(source), divider)` to get `bytes`. The divider must be 1–65535; this command does not communicate with a board.

Write one instruction per line, labels on their own lines (`loop:`), and comments after `;`. Use `jmp loop`, `jmp x--, loop`, `jmp x==0, loop` or `jmp pin 1, loop`. Addresses are 0–31. `set x` immediates are 0–31. Pin indexes are 0–3. `set pins` and `set pindirs` masks are 0–15. A program occupies 1–32 words; unused words are `jmp 0`. The optional `[delay]` suffix is valid only on scheduling instructions: `set pins, 4 [1]` lasts two ticks, `set pindirs, 8 [2]` three, `out [31]` 32, and `in pin 1 [2]` three. Invalid operands, duplicate labels and oversized programs are errors. Raw machine words may still contain out-of-range pin fields; hardware behavior for those encodings is defined in [HOST_INTERFACE_SPEC.md](HOST_INTERFACE_SPEC.md) Section 8.3.

## Host contract

This section describes the current H6 shell.

`rst_n` low clears the shell's 32 instruction words. There is no external `run` pin. Execution starts only after 66 load handshakes have completed.

| Pin | Role |
| --- | --- |
| `ui_in[7:0]` | Bundled program-load or TX data |
| `uio[0]` | Asynchronous load/TX request. Never driven |
| `uio[1]` | Registered shared load/TX acknowledge |
| `uio[5:2]` | Protocol pins 3..0. `uio_out[5:2]` follows `pins[3:0]`; `uio_oe[5:2]` follows `pindirs[3:0]` |
| `uio[6]` | Registered RX valid |
| `uio[7]` | Asynchronous RX acknowledge. Never driven |
| `uo_out[7:0]` | Registered engine RX data |

Reset drives `uio_oe = 8'h42`. Protocol output enables stay low during reset and loading. The stream is little-endian:

1. Two bytes of `clk_div` (low byte first). For the UART program, `8'hB2`, then `8'h01` (434).
2. 64 bytes of instructions, low byte of word 0 first, through word 31.

That is 66 bytes. Each byte uses one four-phase handshake. A held request stores the byte once. After the 66th handshake completes, further requests are TX transactions into the one-byte buffer. Reload requires reset. Byte 66 never enters TX storage.

Internal `pio_sm` `pins`, `pindirs`, and `pin_in` are four bits. Protocol inputs on `uio[5:2]` pass through a two-flop synchronizer that uses the shared internal reset. A driven protocol pin reads back its own output. The shell presents registered TX data and occupancy to `pull`. A pushed byte is presented on `uo_out` and retired through the four-phase RX handshake after synchronized `rx_ack`. UART transmit is observable on `uio[2]` and on the standalone engine benches. UART receive drives `uio[2]` as an input and publishes bytes through the RX handshake. See [uart_rx.md](uart_rx.md).
