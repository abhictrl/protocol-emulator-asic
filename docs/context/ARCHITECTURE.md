# Architecture

Audit date: 2026-12-24. This page describes the current working-tree design, including uncommitted pin-input changes. Status and test evidence are in [PROJECT_STATUS.md](PROJECT_STATUS.md).

The chip top is `tt_um_abhictrl_protocol_emulator`. `uart_tx` is a separate Milestone 1 reference and is not instantiated by the shell.

## System hierarchy

```mermaid
flowchart TD
  host[Host on Tiny Tapeout pins]
  shell[tt_um_abhictrl_protocol_emulator]
  sync[2-flop pin synchronizer]
  pio[pio_sm]
  imem[32 x 16 flop instruction memory]
  host --> shell
  shell --> sync
  sync --> pio
  pio --> imem
  pio --> shell
```

| Module | Role | Instantiated by |
| --- | --- | --- |
| `tt_um_abhictrl_protocol_emulator` | Tiny Tapeout pin shell, load/run mux, synchronizer, readback mux | Chip top ([info.yaml](../../info.yaml) line 14) |
| `pio_sm` | One pin state machine | Shell, `LOAD_UART_IMAGE=0` ([src/tt_um_abhictrl_protocol_emulator.sv](../../src/tt_um_abhictrl_protocol_emulator.sv) lines 52–70) |
| `uart_tx` | Fixed 8-N-1 transmitter | Standalone benches only |

Software around the RTL: assembler and tick model in [sw/pio_model.py](../../sw/pio_model.py), UART program in [sw/uart_tx.asm](../../sw/uart_tx.asm).

## Shell interface

Tiny Tapeout digital ports ([src/tt_um_abhictrl_protocol_emulator.sv](../../src/tt_um_abhictrl_protocol_emulator.sv) lines 17–26):

| Port | Dir | Width | Current use |
| --- | --- | --- | --- |
| `ui_in` | in | 8 | Load byte while `run=0`; `pull` data while `run=1` |
| `uo_out` | out | 8 | `{3'b0, pins}` if no pushed byte is pending; else `rx_data` |
| `uio_in` | in | 8 | Host controls and protocol inputs |
| `uio_out` | out | 8 | `{1'b0, pins, 2'b00}` |
| `uio_oe` | out | 8 | `{1'b0, pindirs, 2'b00}` |
| `ena` | in | 1 | Unused except in the unused-reduction ([line 76](../../src/tt_um_abhictrl_protocol_emulator.sv)) |
| `clk` | in | 1 | 50 MHz target |
| `rst_n` | in | 1 | Asynchronous, active low |

Pin assignment implemented by the shell:

| Chip pin | Function |
| --- | --- |
| `uio[0]` | Write strobe while `run=0`; `din_valid` while `run=1`. `uio_oe[0]=0` |
| `uio[1]` | `run`. `uio_oe[1]=0` |
| `uio[6:2]` | Protocol pins 0..4 |
| `uio[7]` | `rx_read` while `run=1`. `uio_oe[7]=0` |

Protocol pad readback is computed in the shell: a driven pin reads `uio_out`, a released pin reads `uio_in` ([lines 38–40](../../src/tt_um_abhictrl_protocol_emulator.sv)). That 5-bit value then passes through `pin_meta` / `pin_sync` ([lines 42–50](../../src/tt_um_abhictrl_protocol_emulator.sv)).

`din_ready` and `isr` are produced by `pio_sm` and are not brought to chip pins ([line 76](../../src/tt_um_abhictrl_protocol_emulator.sv)).

## `pio_sm` interface and parameters

[src/pio_sm.sv](../../src/pio_sm.sv) lines 11–30.

| Parameter | Default | Meaning |
| --- | --- | --- |
| `CLK_DIV` | 434 | Reset divider |
| `LOAD_UART_IMAGE` | 1 | If 1, reset loads the UART transmit image; the shell sets 0 |

| Port | Dir | Width |
| --- | --- | --- |
| `clk`, `rst_n`, `run`, `wr_stb`, `din_valid`, `rx_read` | in | 1 |
| `wr_data`, `din` | in | 8 |
| `pin_in` | in | 5 |
| `din_ready`, `rx_valid` | out | 1 |
| `pins`, `pindirs` | out | 5 |
| `isr`, `rx_data` | out | 8 |

Internal state includes `imem[0:31]`, `pc`, `x_reg`, `osr`, `isr_q`, `pins_q`, `dirs_q`, `hold`, `rx_q`, `rx_valid_q`, `div_cnt`, `div_reg`, `nwritten`, and preview registers `prep_*` / `stall_*` ([lines 32–52](../../src/pio_sm.sv)).

A programmed divider of 0 is treated as 1 ([line 74](../../src/pio_sm.sv)).

## Instruction encoding

16-bit word ([docs/isa.md](../isa.md) lines 40–54; decode in [src/pio_sm.sv](../../src/pio_sm.sv) lines 110–214):

```
15:13 opcode | 12:8 delay | 7:5 op-a | 4:0 op-b
```

| Opcode | Name | Class in RTL |
| --- | --- | --- |
| `000` | `jmp` | Instant. `op-a=011` is `jmp pin` and is tick-only |
| `001` | `set` | `x` instant; `pins`/`pindirs`/`pin`/`pindir` scheduling |
| `010` | `out` | Scheduling. Shifts `osr[0]` onto `pins[0]` only |
| `011` | `pull` | Instant if data is taken; otherwise stall |
| `100` | `in` | Scheduling. Shifts sampled pin into `isr[7]` |
| `101` | `push` | Tick-only. Copies `isr` to `rx_data` or stalls if `rx_valid` |
| `110` | `wait` | Tick-only. Stalls until `pin_in[pin] == polarity` |
| `111` | reserved | Instant nop, `pc+1` |

`jmp` `op-a` values other than `001`, `010`, and `011` are treated as always-taken ([lines 128–129](../../src/pio_sm.sv)). `set` destinations other than `000`..`100` are nops ([lines 158–159](../../src/pio_sm.sv)).

`set pin` / `set pindir` pack pin index in `op-b[4:1]` and value in `op-b[0]`. Indexes above 4 are ignored ([lines 146–154](../../src/pio_sm.sv)).

## Clocking, reset, and tick pipeline

All sequential logic uses `posedge clk` with asynchronous `negedge rst_n`.

Reset clears program state, sets `pins=00001`, `pindirs=0`, divider=`CLK_DIV`, and optionally loads the UART image ([lines 221–254](../../src/pio_sm.sv)). The shell also clears the two synchronizer flops ([src/tt_um_abhictrl_protocol_emulator.sv](../../src/tt_um_abhictrl_protocol_emulator.sv) lines 42–46).

While `run=0` and `wr_stb=1`, the core accepts up to 66 bytes: divider low, divider high, then 32 little-endian instruction words ([src/pio_sm.sv](../../src/pio_sm.sv) lines 259–269). Further writes are ignored. Writes are ignored while `run=1`.

Tick generation:

- `div_lim = max(div_reg, 1)`.
- `tick = use_prep || (div_lim == 1)` ([line 76](../../src/pio_sm.sv)).
- `use_prep` is registered from `run && !tick && (div_cnt == div_lim-2)` ([line 258](../../src/pio_sm.sv)).

At divider ≥ 2, the clock before the tick previews up to two steps and stores `prep_pc`, `prep_x`, and `prep_pull`. The tick starts from that preview if `use_prep` is set, then executes up to two more steps and commits. Each clock still performs at most two instruction reads ([lines 107–108](../../src/pio_sm.sv)).

At divider 1 there is no preview clock, so the budget is two steps per tick.

`wait`, `push`, and `jmp pin` refuse to execute when `tick=0` ([lines 114–116, 190–192, 200–202](../../src/pio_sm.sv)). A tick that begins with one of those instructions therefore has a two-step budget.

If a hold count is nonzero, the tick only decrements `hold` ([lines 100–102](../../src/pio_sm.sv)). Scheduling instructions set `hold` from the delay field and end the tick.

Pausing `run` clears `div_cnt` and does not clear `pc` ([lines 294–296](../../src/pio_sm.sv)).

```mermaid
stateDiagram-v2
  [*] --> Load: rst_n released, run=0
  Load --> Load: wr_stb accepts byte, nwritten < 66
  Load --> Run: run=1
  Run --> Tick: divider reaches limit
  Tick --> Hold: hold != 0
  Hold --> Tick: next divider tick
  Tick --> Stall: pull/push/wait not ready
  Stall --> Tick: next divider tick
  Tick --> Run: commit pc, pins, isr, rx
  Run --> Load: run=0, divider count cleared
  Load --> [*]: rst_n
  Run --> [*]: rst_n
```

This is a control sketch, not a separately encoded FSM. The RTL uses counters, enables, and instruction decode rather than named states.

## Datapath and control

Transmit path: `pull` fills `osr`; `out` shifts bit 0 onto `pins[0]`; `set pins` / `set pin` write pin values; `set pindirs` / `set pindir` write output enables. Pin registers update only on the tick ([lines 271–283](../../src/pio_sm.sv)).

Receive path: `in` samples `pin_in` and shifts into `isr`; `push` copies `isr` to `rx_data` and sets `rx_valid`. A tick with `rx_read` clears `rx_valid` before instruction execute ([lines 96–98](../../src/pio_sm.sv)). The shell qualifies `rx_read` with `run` ([src/tt_um_abhictrl_protocol_emulator.sv](../../src/tt_um_abhictrl_protocol_emulator.sv) line 63).

`pull` speculation: preview may assume a byte is present, save the pre-pull `pc`/`x`, and take `din`. If the tick finds `din_valid=0`, the core restores the stall point and keeps any earlier instant steps ([lines 103–105, 169–179](../../src/pio_sm.sv)). The speculative byte is never committed without `din_valid`.

`din_ready` pulses for one clock on a tick that consumed a byte ([line 283](../../src/pio_sm.sv)).

## Cycle-level UART transmit program

Hardcoded / assembled image ([src/pio_sm.sv](../../src/pio_sm.sv) lines 245–253; [sw/uart_tx.asm](../../sw/uart_tx.asm)):

| Addr | Instruction | Encoding |
| --- | --- | --- |
| 0 | `set pindirs, 1` | `0x2021` |
| 1 | `pull` | `0x6000` |
| 2 | `set pins, 0` | `0x2000` |
| 3 | `set x, 7` | `0x2047` |
| 4 | `out` | `0x4000` |
| 5 | `jmp x--, 4` | `0x0044` |
| 6 | `set pins, 1` | `0x2001` |
| 7 | `jmp 1` | `0x0001` |

At divider 434, one tick is one UART bit. After `run` rises, the first tick drives pin 0. `pull` then stalls with the line high until a byte is presented. A waiting byte is consumed on the same tick as the start bit, because `pull` is instant and `set pins, 0` is the scheduling instruction that ends that tick.

## Protocol timing calculations

**Documented and used by the benches:**

- Chip UART TX: 50e6 / 434 ≈ 115207.4 baud, 64 ppm above 115200. One frame is 10 × 434 = 4340 clocks.
- M1 UART TX: 100e6 / 868 ≈ 115207.4 baud. One frame is 8680 clocks.

Sources: [src/uart_tx.sv](../../src/uart_tx.sv) lines 6–13; [docs/isa.md](../isa.md) lines 22–24.

**Not implemented:** UART RX sample-point math, SPI mode timing, I2C SCL high/low widths.

## `uart_tx` reference block

Four-state Moore FSMD: IDLE, START, DATA, STOP ([src/uart_tx.sv](../../src/uart_tx.sv) lines 57–62, 120–154). `tx_start` is honored only in IDLE. The byte is captured on that accept edge. `tx` and `tx_busy` are combinational decodes of registered state. The source comment records possible `tx` glitches on START→DATA and STOP→IDLE and states that registering `tx` is not done in this milestone ([lines 34–39](../../src/uart_tx.sv)).

```mermaid
stateDiagram-v2
  [*] --> IDLE
  IDLE --> START: tx_start
  START --> DATA: bit_done
  DATA --> DATA: bit_done and bit_idx != 7
  DATA --> STOP: bit_done and bit_idx == 7
  STOP --> IDLE: bit_done
```

## Documented architectural decisions

These rationales are written in source or docs. This audit does not add new ones.

- Split instruction reads across clocks so the engine can meet 20 ns after the first engine harden failed setup ([src/pio_sm.sv](../../src/pio_sm.sv) lines 6–8; [docs/milestones.md](../milestones.md) lines 42–47).
- Register the divider compare so it is not in front of both reads ([src/pio_sm.sv](../../src/pio_sm.sv) line 257).
- Keep `out` limited to pin 0, and add `set pin` so another pin can change without rewriting the data bit ([docs/isa.md](../isa.md) line 77).
- Keep host pins undriven; map protocol pins to `uio[6:2]` ([src/tt_um_abhictrl_protocol_emulator.sv](../../src/tt_um_abhictrl_protocol_emulator.sv) lines 13–15, 73–74).
- Use flop instruction memory; SRAM is unused ([docs/competition.md](../competition.md) lines 69–71).
- Raise post-CTS hold margin to 0.20 ns after a 11 ps fast-corner miss on `754b74d` ([src/config.json](../../src/config.json) lines 22–23).

## Dependencies

```mermaid
flowchart LR
  asm[sw/uart_tx.asm] --> model[sw/pio_model.py]
  model --> load[66-byte host image]
  load --> shell
  pio[src/pio_sm.sv] --> shell[src/tt_um_abhictrl_protocol_emulator.sv]
  uart[src/uart_tx.sv] --> m1[tb/uart_tx_tb.sv]
```

The assembler image is checked against the `LOAD_UART_IMAGE` reset words in `pio_sm.sv` ([sw/pio_model.py](../../sw/pio_model.py) lines 304–339).
