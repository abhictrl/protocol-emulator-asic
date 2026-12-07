# Milestones

Checked items have evidence from a run. Anything not checked is not done, even if a later milestone's name appears in the roadmap or a CI workflow file has been committed.

## Milestone 1 — Fixed-function UART transmitter

| Item | Status | Evidence |
| --- | --- | --- |
| RTL: 4-state FSMD, 8-N-1, `CLKS_PER_BIT = 868` | done | [src/uart_tx.sv](../src/uart_tx.sv), [uart_tx.md](uart_tx.md) |
| Lint clean | done | `make lint`, 2026-11-30, Verilator 5.052 `-Wall` |
| Self-checking testbench | done | [tb/uart_tx_tb.sv](../tb/uart_tx_tb.sv), [verification.md](verification.md) |
| Simulation | done | `make verify`, 2026-11-30: 34 frames, 0 errors, `TEST PASSED` |
| Mutation check (bit order) | done | Scratch RTL only. `>> 1` changed to `<< 1` failed on frame `0xFF` bit 2, 2026-09-30 |

## Tiny Tapeout 8x4 CMOS5L bring-up (pipeline scaffolding)

Pulled ahead of Milestone 2 after the November 9, 2026 announcement confirming 8x4 tiles on the `main` branch of `ttihp-verilog-template`, so synthesis, area, precheck, and gate-level simulation run continuously as the engine is built.

| Item | Status | Evidence |
| --- | --- | --- |
| `tt_um_abhictrl_protocol_emulator` 50 MHz bring-up shell (registered `tx`, `tx_busy`) | done | [src/tt_um_abhictrl_protocol_emulator.sv](../src/tt_um_abhictrl_protocol_emulator.sv) |
| Wrapper lint & self-checking Verilator bench (`CLKS_PER_BIT = 434`) | done | `make verify`, 2026-11-30: Verilator 5.052 `-Wall` clean; 22 frames, 0 errors, `TEST PASSED` |
| Tiny Tapeout 8x4 config & CI workflows (`info.yaml`, `src/config.json`, `docs/info.md`, `test/*`, `.github/workflows/{gds,test,docs}.yaml`) | done | GitHub Actions on `3177731`, 2026-11-30 |
| Cocotb RTL test, 8x4 GDS, precheck, gate-level sim, layout preview | done | `test`, `gds`, `precheck`, `gl_test`, and `viewer` passed on `3177731`. Layout pictures: [gds.png](img/gds.png), [gds_logic.png](img/gds_logic.png). Floorplan measured in precheck: 1724.16 µm × 710.64 µm |

## Milestone 2 — Reloadable I/O engine

The state machine runs the UART transmit program from a reset image. The assembler and tick model match that image. The host loader is not in the RTL yet, and the Tiny Tapeout shell still instantiates `uart_tx`.

| Item | Status | Evidence |
| --- | --- | --- |
| Instruction set | written | [isa.md](isa.md) |
| `pio_sm` UART program, divider 434 | simulated | [src/pio_sm.sv](../src/pio_sm.sv), `make verify` 2026-12-07: [tb/pio_sm_tb.sv](../tb/pio_sm_tb.sv) 11 frames, 0 errors |
| Assembler and tick model | simulated | [sw/uart_tx.asm](../sw/uart_tx.asm), [sw/pio_model.py](../sw/pio_model.py). `make model` matches the reset image and the directed frames |
| Host load and shell swap | not yet | Reset image only. [info.yaml](../info.yaml) does not list `pio_sm.sv` |

Exit criteria remain: the engine inside `tt_um_abhictrl_protocol_emulator`, a host reload after `rst_n`, an assembler plus a cycle-accurate model, and the UART program loaded that way. SPI and I2C are later programs on this encoding. Rules: [competition.md](competition.md).

## Milestone 3 — Assertions, differential random tests, and gate-level verification

Not started as a methodology milestone. The bring-up shell's gate-level test passed on `3177731`. There are still no SystemVerilog assertions, formal checks, or instruction-stream differential tests.

## Milestone 4 — Final Tiny Tapeout 8x4 precheck & sign-off

Not started for the finished engine. The bring-up shell already has a passing 8x4 GDS, precheck, and gate-level test on `3177731`. This milestone is that same CMOS5L flow (`TinyTapeout/tt-gds-action@ttihp27a`, `pdk: ihp-sg13cmos5l`) run again on the completed design. Local hardening + custom GDS action is the fallback if GitHub Actions hits the 6-hour limit. An IHP SRAM macro stays unused unless standard-cell memory does not fit comfortably within the 8x4 budget. Rules: [competition.md](competition.md).

## Submission

All open. Deadline **18 January 2027**. The same list is in [competition.md](competition.md).

| Item | Status |
| --- | --- |
| Public repository | not yet |
| Passing Tiny Tapeout 8x4 GDS precheck & GLS | not yet |
| Architecture and instruction-set doc | not yet |
| Assembler | not yet |
| UART, SPI, and I2C example programs | not yet |
| Verification write-up | not yet |
| AI-usage note | not yet |
| Pmod and external-parts notes | not yet |
