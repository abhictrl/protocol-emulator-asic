# Milestones

Checked items have evidence from a run. Anything not checked is not done, even if a later milestone's name appears in the roadmap or a CI workflow file has been committed.

## Milestone 1 — Fixed-function UART transmitter

| Item | Status | Evidence |
| --- | --- | --- |
| RTL: 4-state FSMD, 8-N-1, `CLKS_PER_BIT = 868` | done | [src/uart_tx.sv](../src/uart_tx.sv), [uart_tx.md](uart_tx.md) |
| Lint clean | done | `make lint`, 2026-11-29, Verilator 5.052 `-Wall` |
| Self-checking testbench | done | [tb/uart_tx_tb.sv](../tb/uart_tx_tb.sv), [verification.md](verification.md) |
| Simulation | done | `make verify`, 2026-11-29: 34 frames, 0 errors, `TEST PASSED` |
| Mutation check (bit order) | done | Scratch RTL only. `>> 1` changed to `<< 1` failed on frame `0xFF` bit 2, 2026-09-30 |

## Tiny Tapeout 8x4 CMOS5L bring-up (pipeline scaffolding)

Pulled ahead of Milestone 2 after the November 9, 2026 announcement confirming 8x4 tiles on the `main` branch of `ttihp-verilog-template`, so synthesis, area, precheck, and gate-level simulation run continuously as the engine is built.

| Item | Status | Evidence |
| --- | --- | --- |
| `tt_um_abhictrl_protocol_emulator` 50 MHz bring-up shell (registered `tx`, `tx_busy`) | done | [src/tt_um_abhictrl_protocol_emulator.sv](../src/tt_um_abhictrl_protocol_emulator.sv) |
| Wrapper lint & self-checking Verilator bench (`CLKS_PER_BIT = 434`) | done | `make verify`, 2026-11-29: Verilator 5.052 `-Wall` clean; 22 frames, 0 errors, `TEST PASSED` |
| Tiny Tapeout 8x4 config & CI workflows (`info.yaml`, `src/config.json`, `docs/info.md`, `test/*`, `.github/workflows/{gds,test,docs}.yaml`) | added (not yet verified in CI) | Files committed; `config.json` & `test/test.py` syntax-checked 2026-11-29. Awaiting GitHub Actions run |
| Cocotb RTL test (`test.yaml`), 8x4 GDS + precheck + gate-level sim (`gds.yaml`) | not yet | Not yet run in GitHub Actions. No netlist, cell count, timing report, or GDS exists yet |

## Milestone 2 — Reloadable I/O engine

Not started. No instruction set, program counter, instruction memory, host loader, or assembler in this repo yet.

Exit criteria: a reloadable programmable I/O engine inside `tt_um_abhictrl_protocol_emulator` at 50–60 MHz, a documented host program load/reload path after `rst_n`, an assembler (plus cycle-accurate reference model), and a verified UART transmit program. The instruction set is general pin I/O so SPI modes 0–3, I2C (100 kHz / 400 kHz), and additional protocols land as firmware programs on the same engine. Rules: [competition.md](competition.md).

## Milestone 3 — Assertions, differential random tests, and gate-level verification

Not started. Current verification is self-checking simulation (directed + constrained-random bytes). No SystemVerilog assertions, formal checks, instruction-stream differential tests, or gate-level simulation results exist yet.

## Milestone 4 — Final Tiny Tapeout 8x4 precheck & sign-off

Not started. Target is the final **8x4** CMOS5L flow (`TinyTapeout/tt-gds-action@ttihp27a`, `pdk: ihp-sg13cmos5l`) with passing precheck and gate-level simulation (`gl_test`). Local hardening + custom GDS action is the fallback if GitHub Actions hits the 6-hour limit. An IHP SRAM macro stays unused unless standard-cell memory does not fit comfortably within the 8x4 budget. Rules: [competition.md](competition.md).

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
