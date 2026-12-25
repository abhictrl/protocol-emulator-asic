# Project context

Audit date: 2026-12-24. This page records purpose, requirements, and constraints. Architecture is in [ARCHITECTURE.md](ARCHITECTURE.md). Current evidence is in [PROJECT_STATUS.md](PROJECT_STATUS.md). File roles are in [REPO_MAP.md](REPO_MAP.md).

Labels used below:

- **Documented**: stated in repository docs or comments.
- **Implemented**: present in the current working-tree source.
- **Unknown**: not established by the repository.

## Purpose and motivation

**Documented.** This repository is a Jane Street Protocol Emulator ASIC competition entry. The stated product is a small programmable pin engine that can be reloaded to run UART, SPI, and I2C, rather than a fixed-function UART alone ([README.md](../../README.md) lines 19–21; [docs/competition.md](../competition.md) lines 61–65).

**Documented motivation from the competition notes:** flexibility is the main judging criterion. The finished chip should be reprogrammable for a protocol it was not built around, and the entry needs a software toolchain plus example programs ([docs/competition.md](../competition.md) lines 75–79).

**Unknown.** No separate personal or product motivation is recorded beyond the competition entry.

## Intended functionality and applications

**Documented intended applications:**

- Controller-role UART, including 115200 baud.
- Controller-role SPI modes 0–3.
- Controller-role I2C at 100 kHz and 400 kHz.
- One extra flexibility program, with PS/2, JTAG, SWD, or CAN named as candidates.
- Stretch goals, only after the required protocols and a green 8x4 precheck plus gate-level simulation: low-speed USB and 10 Mbit Ethernet.

Sources: [docs/competition.md](../competition.md) lines 43–49 and 61–67; [docs/milestones.md](../milestones.md) lines 56–63.

**Implemented today:** UART 8-N-1 transmit from a loaded program, plus pin read, wait, shift-in, and host readback primitives. SPI, I2C, UART receive as a protocol program, and the flexibility demo are not written. See [PROJECT_STATUS.md](PROJECT_STATUS.md).

The Milestone 1 block `uart_tx` is a fixed 100 MHz UART transmitter used as a verified reference. It is not the Tiny Tapeout top ([src/uart_tx.sv](../../src/uart_tx.sv) lines 1–3; [info.yaml](../../info.yaml) lines 19–21).

## Original project goals

**Documented goals, in the order the repository presents them:**

1. Milestone 1: cycle-accurate 8-N-1 UART transmitter.
2. Tiny Tapeout 8x4 CMOS5L bring-up of a 50 MHz shell.
3. Milestone 2: one reloadable pin state machine, host load after reset, assembler, and a UART transmit program.
4. Protocol example programs.
5. Stronger verification.
6. Final 8x4 precheck and submission before 18 January 2027.

Sources: [README.md](../../README.md) lines 42–58; [docs/milestones.md](../milestones.md) lines 5–86.

## Competition requirements

These are recorded organizer rules in [docs/competition.md](../competition.md). That file states it is not a claim about the RTL (line 3). The original organizer pages were not re-fetched for this audit.

| Topic | Documented rule | Source |
| --- | --- | --- |
| Deadline | 18 January 2027 | [docs/competition.md](../competition.md) line 5 |
| Area | 8x4 tiles, about 1.0 mm² / ~32K cells before overhead | lines 7–11 |
| Pins | `clk`, `rst_n`, `ena`, 8+8+8 digital pins; no analog pads required | lines 15–28 |
| Clock | No required frequency; 50 MHz chosen; 60 MHz confirmed OK by Tiny Tapeout | lines 37–41 |
| Protocols | UART, SPI, I2C; controller first | lines 61–65 |
| Load path | Program load is part of the design; reload after reset | lines 52–57 |
| SRAM | Allowed if standard-cell memory does not fit | lines 69–71 |
| Submission | Public repo, passing GDS and precheck, ISA docs, assembler, examples, verification write-up, AI-use note, Pmod notes | lines 83–92 |
| Flow | `TinyTapeout/tt-gds-action@ttihp27a`, `pdk: ihp-sg13cmos5l` | line 97 |

## Target hardware and fabrication platform

**Documented and configured:**

- Process: IHP SG13CMOS5L ([info.yaml](../../info.yaml); [`.github/workflows/gds.yaml`](../../.github/workflows/gds.yaml) lines 21–23).
- Tile allocation: `8x4` ([info.yaml](../../info.yaml) line 11).
- Top module: `tt_um_abhictrl_protocol_emulator` ([info.yaml](../../info.yaml) line 14).
- Demo board host: RP2350 is named as the natural host ([docs/competition.md](../competition.md) line 55).
- Board I/O: 3.3 V ([docs/competition.md](../competition.md) line 28).

**Unknown.** No board-level schematic, Pmod design, or silicon result exists in this repository.

## Clock, timing, area, pin, and resource constraints

| Constraint | Value in the current tree | Source |
| --- | --- | --- |
| Chip clock target | 50 MHz, `CLOCK_PERIOD = 20` ns | [info.yaml](../../info.yaml) line 8; [src/config.json](../../src/config.json) line 20 |
| M1 bench clock | 100 MHz | [tb/uart_tx_tb.sv](../../tb/uart_tx_tb.sv) lines 51–52 |
| UART divider, chip | 434 clocks/bit | [src/pio_sm.sv](../../src/pio_sm.sv) line 12; [sw/uart_tx.asm](../../sw/uart_tx.asm) |
| UART divider, M1 | 868 clocks/bit | [src/uart_tx.sv](../../src/uart_tx.sv) line 42 |
| Hold repair margin | `PL_RESIZER_HOLD_SLACK_MARGIN = 0.2` | [src/config.json](../../src/config.json) line 23 |
| Placement density | 60% | [src/config.json](../../src/config.json) line 16 |
| Instruction memory | 32 × 16-bit words in flops | [src/pio_sm.sv](../../src/pio_sm.sv) line 32 |
| Protocol pins | 5 | [src/pio_sm.sv](../../src/pio_sm.sv) lines 25–26 |
| Tiny Tapeout pad estimate | ~10 ns round trip, ~66 MHz output, marked as estimates | [docs/competition.md](../competition.md) line 32 |

Last hardened revision with recorded physical numbers is `754b74d`, not the current uncommitted pin-input tree. See [PROJECT_STATUS.md](PROJECT_STATUS.md).

## Functional requirements

**Documented and implemented in the current tree:**

- Asynchronous active-low reset to a known state ([src/uart_tx.sv](../../src/uart_tx.sv) lines 45, 76–81; [src/pio_sm.sv](../../src/pio_sm.sv) lines 221–254).
- Host load of divider plus 32 instructions after reset, then `run` ([src/tt_um_abhictrl_protocol_emulator.sv](../../src/tt_um_abhictrl_protocol_emulator.sv) lines 8–15, 57–63).
- UART transmit program that emits 8-N-1, LSB first ([sw/uart_tx.asm](../../sw/uart_tx.asm); [src/pio_sm.sv](../../src/pio_sm.sv) lines 245–253).
- Pin direction control, synchronized protocol inputs, wait/branch on pins, shift-in, and host readback of a pushed byte ([src/pio_sm.sv](../../src/pio_sm.sv); [src/tt_um_abhictrl_protocol_emulator.sv](../../src/tt_um_abhictrl_protocol_emulator.sv) lines 38–74).

**Documented and not implemented:**

- UART receive program with start-bit detect, sample phase, framing checks.
- SPI controller modes 0–3.
- I2C controller at 100/400 kHz with open-drain behavior.
- Flexibility demo program.
- Assertions, constrained-random programs, formal proofs.
- Gate-level simulation of the current pin-input revision.

Sources: [docs/milestones.md](../milestones.md) lines 56–67 and 76–86.

## Nonfunctional requirements

**Documented:**

- Keep the 20 ns clock; do not silently lower it to close timing ([docs/milestones.md](../milestones.md) line 52).
- Prefer standard-cell memory until area requires SRAM ([docs/competition.md](../competition.md) lines 69–71).
- Docs may claim behavior only after a passing run ([docs/README.md](../README.md) lines 25–35).
- Competition write-up, AI-use note, and external-parts notes are submission items ([docs/competition.md](../competition.md) lines 83–92).

**Unknown.** No power, ESD, or board-level timing budget is recorded beyond the Tiny Tapeout estimates.

## Milestones and long-term vision

The repository roadmap is M1 UART TX, M2 reloadable engine, protocol programs, M3 verification, M4 final precheck and submission ([README.md](../../README.md) lines 46–58).

**Documented long-term vision:** a reprogrammable pin engine that can run protocols it was not built around. A second state machine, target roles, and concurrent protocols are bonuses subject to slack and area. USB and Ethernet remain stretch goals ([docs/milestones.md](../milestones.md) line 63).

This audit does not change that roadmap.
