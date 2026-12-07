# Pin engine instruction set

One state machine that bit-bangs pins. The shape follows the RP2040 PIO: a program counter, a scratch register, an output shift register, and a clock divider. It is not a CPU. A second machine is a later addition. SPI and I2C are later programs on this encoding, not new opcodes.

The UART transmit program below has passed in [src/pio_sm.sv](../src/pio_sm.sv) under [tb/pio_sm_tb.sv](../tb/pio_sm_tb.sv), and the shell in [src/tt_um_abhictrl_protocol_emulator.sv](../src/tt_um_abhictrl_protocol_emulator.sv) loads that same program through the host port ([tb/tt_um_tb.sv](../tb/tt_um_tb.sv)). Both passed `make verify` on 2026-12-07. The assembler in [sw/pio_model.py](../sw/pio_model.py) matches the reset image and the directed frames.

## Registers

| Name | Width | Meaning |
| --- | --- | --- |
| `pc` | 5 | Instruction address, 0..31 |
| `x` | 8 | Scratch count. `set x` zero-extends a 5-bit immediate |
| `osr` | 8 | Output shift register. Bit 0 is the next bit shifted onto a pin |
| `pins` | 5 | Value driven onto `uo_out[4:0]`. `uo_out[7:5]` stays 0 |
| `pindirs` | 5 | Output enables for `uio_oe[4:0]`. 1 means drive |
| `clk_div` | 16 | System clocks per instruction tick. Must be at least 1 |

Reset (`rst_n` low) clears `pc`, `x`, `osr`, and `pindirs`, sets `pins` to `00001` so a UART line idles high, and clears instruction memory. The host loads the program again after every reset. Until the load path exists, a bench may power up with the UART program below already in memory. That power-up image is not the chip's reset behavior once the host port is wired.

## Tick

The machine counts system clocks. A tick happens every `clk_div` clocks. The UART program uses `clk_div = 434`, so one tick is one bit at 50 MHz: 115207.4 baud, 64 ppm above 115200.

On a tick the machine runs at most four instructions: **instant** instructions first, then at most one **scheduling** instruction. Instant instructions are jumps and `set x`. They do not hold the pins. A scheduling instruction (`set pins`, `set pindirs`, `out`) holds the pin result for `1 + delay` ticks. `pull` is instant when a byte is waiting, and it stalls on its own address when no byte is waiting. A stall holds the current pins and does not advance `pc`.

Four is the whole chain, and it is one cycle of logic. A longer chain stops after four instructions and resumes on the next tick. The UART program's longest chain is three: `jmp`, `pull`, then `set pins`.

`delay` is 5 bits. Scheduling instructions ignore it when it is 0, so the hold is exactly one tick. Instant instructions ignore `delay`.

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
| reserved | `100`..`111` | instant nop | ignored | ignored |

`jmp` conditions:

| op-a | Name | Effect |
| --- | --- | --- |
| `000` | always | `pc <= address` |
| `001` | `x==0` | branch if `x` is 0, else `pc + 1` |
| `010` | `x--` | if `x` is not 0, `x <= x - 1` and branch; if `x` is 0, `x` stays 0 and `pc + 1` |
| other | — | treated as always |

`set` destinations:

| op-a | Name | Class | Effect |
| --- | --- | --- | --- |
| `000` | `pins` | scheduling | `pins <= immediate` |
| `001` | `pindirs` | scheduling | `pindirs <= immediate` |
| `010` | `x` | instant | `x <= immediate` |
| other | — | instant nop | `pc + 1` |

`out` shifts `osr` right by one. `pins[0]` becomes the bit that shifted out. `pins[4:1]` do not change. `pull`, when a byte is waiting, loads that byte into `osr` and consumes it. The byte is little-endian on the wire: bit 0 leaves first.

## UART transmit program

Divider 434. One tick is one bit. `pull` stalls with the line high until the host presents a byte. The start bit is the scheduling instruction on that same tick, so a waiting byte does not insert an extra bit of idle.

| Addr | Instruction | Encoding | Why |
| --- | --- | --- | --- |
| 0 | `pull` | `16'h6000` | take the next byte, or stall |
| 1 | `set pins, 0` | `16'h2000` | start bit, one tick |
| 2 | `set x, 7` | `16'h2047` | eight data bits still to send after this setup |
| 3 | `out` | `16'h4000` | next data bit, one tick |
| 4 | `jmp x--, 3` | `16'h0043` | seven more data bits, then fall through |
| 5 | `set pins, 1` | `16'h2001` | stop bit, one tick |
| 6 | `jmp 0` | `16'h0000` | next byte |

`set x, 7` is instant, and so is `jmp x--`. The eight `out` instructions are the eight data bits. A frame on `pins[0]` is therefore 10 ticks: start, eight data bits LSB first, stop. If the next byte is already waiting, the next start bit is the tick after the stop bit. If it is not, the line stays 1 while `pull` stalls.

Addresses 7..31 are `16'h0000` (`jmp 0`) in the hand-written image. They are not reached.

## Host load

`rst_n` low clears the 32 instruction words, the divider, and the registers above. The machine stays halted until the host loads it and raises `run`.

On the Tiny Tapeout shell, `run` is `uio_in[1]`. While `run` is low, `ui_in[7:0]` is a write byte and a one-clock pulse on `uio_in[0]` accepts it. The stream is little-endian:

1. Two bytes of `clk_div` (low byte first). For this UART program, `8'hB2`, then `8'h01` (434).
2. 64 bytes of instructions, low byte of word 0 first, through word 31.

That is 66 bytes. Further strobes are ignored until the next reset. Writes are ignored while `run` is high.

While `run` is high, `ui_in[7:0]` is the byte `pull` loads, and `uio_in[0]` is `pull`'s valid flag instead of a write strobe. `uo_out[4:0]` follows `pins`. `uio_oe[4:0]` follows `pindirs`.
