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

The shell loads and runs the UART transmit program, the UART receive program, and the SPI Modes 0–3 controller programs. I2C programs are not written.

| Item | Status | Evidence |
| --- | --- | --- |
| Instruction set | written | [isa.md](isa.md) |
| `pio_sm` UART program, divider 434 | simulated | [src/pio_sm.sv](../src/pio_sm.sv), `make verify` 2026-12-07: [tb/pio_sm_tb.sv](../tb/pio_sm_tb.sv) 11 frames, 0 errors |
| Assembler and tick model | simulated | [sw/uart_tx.asm](../sw/uart_tx.asm), [sw/pio_model.py](../sw/pio_model.py) |
| Host load and shell swap | simulated | [src/tt_um_abhictrl_protocol_emulator.sv](../src/tt_um_abhictrl_protocol_emulator.sv), [tb/tt_um_tb.sv](../tb/tt_um_tb.sv): load, frame `0xA5`, reset clears the program, reload, frame `0x55` |
| Split instruction path (plan step 1) | simulated; `754b74d` closed the later physical gate | `make verify`, 2026-12-14: UART regressions passed; 3565 model/RTL clocks and three detected scratch faults. Two reads per clock, four steps per tick at divider ≥ 2, two at divider 1. [Evidence](verification.md) |
| Assembler and host images (plan step 2) | verified locally for current ISA | `make verify`, 2026-12-14: six unit tests including rejected operands and exact load bytes. Cocotb/Verilator passed both shell tests, including delays, excess strobe and wrap. [CLI](isa.md#assembling-a-host-image) |
| Pin input and host contract (plan step 3) | simulated; later physical result recorded at `d7de6f3` | `make verify`, 2026-12-24: wait/in/push, synchronized pin sampling, host readback, and host pins left undriven. 4465 model/RTL clocks, seven unit tests, three cocotb tests. [ISA](isa.md) |

## Host-interface redesign

The selected host-interface replacement is specified in [HOST_INTERFACE_SPEC.md](HOST_INTERFACE_SPEC.md). Program loading, one-byte TX buffering, the RX handshake, and the four-bit protocol-pin datapath are implemented in the current shell. The labels below are historical step names.

| Step | Status | Evidence |
| --- | --- | --- |
| H3A — Load controller | simulated, standalone | [src/host_load_ctrl.sv](../src/host_load_ctrl.sv), [tb/host_load_ctrl_tb.sv](../tb/host_load_ctrl_tb.sv) |
| H3A.1 — Targeted verification corrections | simulated | `make sim-host-load`, 2026-12-25: 1714 checks, 0 errors; post-run strobe and premature-ack mutations detected |
| H3B — Shell loading integration | simulated | `make verify` and H3B directed tests, 2026-12-26: shell load/execute/reload passed; D09 deferred to H4 |
| H4 — TX buffering | simulated | `make verify`, `make sim-host-tx`, default cocotb and H4 directed tests, 2026-12-26: TX accept, UART frames, D09 and D12 passed |
| H5 — RX handshake | simulated | `make verify`, `make sim-host-rx`, default cocotb and H5 directed tests, 2026-12-27: RX presentation, divider-independent valid withdrawal, held-ack backpressure, same-tick replacement, aligned ACK-low tick retirement, `WAIT_ACK_LOW` and `RETIRE` reset abort, retirement without replacement, and TX accept during a stalled RX-only `push` passed |
| H6 — Complete interface and pin migration | simulated; four-bit pins implemented | `make verify`, host benches, default cocotb and directed tests, 2026-12-27: four-bit pins, assembler bounds, Section 8.3 raw encodings, handshake isolation, and preserved load/TX/RX behavior passed. UART RX is a loadable program on that path; see [uart_rx.md](uart_rx.md). |
| H7 — Extended verification | not started | — |
| H8 — Physical implementation and sign-off | GDS, precheck, and gate-level simulation passed on `d7de6f3`; complete sign-off not claimed | [Run 52067725208](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/52067725208): worst setup slack +0.5951 ns, worst hold slack +0.1844 ns, zero setup and hold violations, 6,523 standard cells, 103,265 µm² standard-cell area, 8.547% utilization, DRC/LVS/antenna/precheck pass, gate-level cocotb 19/19. Two max-fanout violations remain. Dedicated CDC review is pending. |

Host reset and CDC (`host_cdc`) remains independently simulated: `make sim-host-cdc`, 2026-12-26, 158 checks, 0 errors. The same module is instantiated by the current shell.

## Execution plan to 18 January 2027

Baseline, 2026-12-14: `2c30d96` passed local `make verify` (34 fixed UART frames, two shell loads, 11 pin-engine frames and the assembler/model). GitHub [RTL test](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/47771777679) passed. The [8x4 build](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/47771777729) **failed** after routing: `GDS_logs`, `55-openroad-stapostpnr/summary.rpt`, `nom_slow_1p08V_125C` reports −8.3675 ns setup slack, 36 register-to-register setup violations and 17 slew violations. `max.rpt` starts the worst path at `u_pio.pc[2]`. Precheck, GLS and viewer were skipped. The earlier fixed transmitter layout is not evidence for this engine.

`25fc088` passed [verify](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/49324065351) and [both cocotb RTL tests](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/49324065108). The [8x4 build](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/49324065155) recovered setup (+2.1318 ns worst slack) with no slew or capacitance violations, but failed one fast-corner hold check. In `55-openroad-stapostpnr/nom_fast_1p32V_m40C/min.rpt`, `u_pio.use_prep` → `_7874_/D` arrived at 0.687002 ns against 0.698330 ns required (−0.011328 ns). Precheck and GLS were skipped.

`754b74d` raised `PL_RESIZER_HOLD_SLACK_MARGIN` to 0.20 ns. The [8x4 build](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/50174602875) passed GDS, precheck, gate-level simulation and the viewer. Post-route `55-openroad-stapostpnr/summary.rpt` reports worst setup slack +1.8059 ns, worst hold slack +0.0901 ns, and zero setup, hold, slew and capacitance violations. Precheck DRC and pin checks passed. Gate-level cocotb passed both shell tests.

`d7de6f3` is the current programmable-engine physical record. The [8x4 build](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/52067725208) passed GDS, precheck, gate-level simulation and the viewer. Post-route `56-openroad-stapostpnr/summary.rpt` reports worst setup slack +0.5951 ns, worst hold slack +0.1844 ns, and zero setup, hold, slew and capacitance violations. `final/metrics.json` reports 6,523 standard cells, 103,265 µm² standard-cell area, 8.547% utilization, 1,208,170 µm² core area and 1,225,260 µm² die area. Magic DRC, LVS and antenna checks passed. Tiny Tapeout precheck passed. Gate-level cocotb passed 19/19 tests. Two max-fanout violations remain. Dedicated CDC and asynchronous-interface timing review remain pending. This is not complete physical sign-off, fabrication, or silicon validation.

**Next gate:** I2C programs, extended verification, max-fanout cleanup, and dedicated CDC review. SPI Modes 0–3 programs are implemented. Track physical results by RTL revision; do not count an in-progress build as a pass.

UART transmit, UART receive, the four-phase host path, and the four-bit protocol-pin datapath are implemented. The numbered list below is the original execution plan; completed items are retained as history.

Work in this order. Each change gets a focused test, `make verify`, a scratch mutation for a new checker, updated evidence, `git diff --check`, then a separate commit and push to `origin/main`. Confirm the remote SHA. Check `gh run list --commit "$(git rev-parse HEAD)"` and `gh run view RUN_ID --log-failed` for failures. Markdown-only pushes skip GDS. Track physical results by RTL revision; do not count an in-progress build as a pass.

1. **P0 — recover the 20 ns instruction path.** Split the four dependent reads across clocks; keep the 66-byte image, 434-clock UART bits and tick-edge input sampling. Define and test the instruction budget at divider 1, the four-step cutoff, delayed holds, stalls, back-to-back pulls, pause and reset. Compare model and RTL, including a byte presented only on the tick. Inspect the next `gds` post-route setup/hold and slew reports; require a passing build, `precheck` and `gl_test` before expanding hardware. Revisit the path if still red; don't waive timing or silently lower the clock.
2. **P0 — finish the existing toolchain and its tests.** Can proceed during hardening. Support the encoded 0–31 delays, model `pindirs`, reject malformed or out-of-range operands instead of truncating, and generate the host stream from assembly. Check exact bytes, word 31, PC wrap, ignored extra writes, reset/reload and pin traces with `make model`, `make sim-tt` and `make verify`. Use replayable model-vs-RTL vectors before growing the ISA.
3. **P1 — pin input and host contract** (after 1–2). Local simulation now covers synchronized pin sampling, `wait`/`in`/`push`/`jmp pin`, `set pin` so a clock can move without rewriting `out`'s data bit, host readback on `uo_out`, and host pins left undriven. Recheck 8x4 timing/area after this RTL change before treating the contract as hardened.
4. **P1 — protocol examples**, each using the same loader, assembler and independent pin-level checker. Run `make verify` and `(cd test && make)` with Icarus and `test/requirements.txt` installed. Add each checker to regression before moving on.
   - UART: retain 115200 TX and add RX; check idle/start, sample phase, LSB order, stop/framing errors and consecutive characters at common baud settings.
   - SPI controller: modes 0–3; verify CS boundaries, CPOL idle, CPHA launch/sample edges, eight clocks and known MOSI/MISO bytes against a peripheral model.
   - I2C controller: 100 and 400 kHz; check SCL periods and high/low widths at 50 MHz, START, address, data, ACK/NACK and STOP with a pull-up model. Check that SDA/SCL only drive low or release. Document external pull-ups and limitations.
   - Flexibility demo: choose a fourth program (e.g. PS/2) that fits the proven engine and check its wire trace without a dedicated protocol block.
5. **P1 — M3 and release regression.** Add assertions for reset, hold, divider, PC and handshakes; differential tests with logged seeds, bounded runs, stalled inputs and reloads. Exercise each protocol through the top-level pins, including the gate test. Require zero mismatches and demonstrate checker failures on scratch mutations. Report only formal properties actually proved; document scope, commands and gaps in [verification.md](verification.md).
6. **P1 — M4 and handoff.** Freeze a candidate, reproduce `make verify` and cocotb from a clean checkout, run `make docs` for changed waveforms, check the datasheet workflow and archive the exact SHA, constraints, utilization, timing reports and links to green 8x4 GDS, precheck, `gl_test` and viewer jobs. Local GLS: `(cd test && GATES=yes make)` with matching PDK and netlist. Finish the submission checklist below, including a runnable host example and AI-use disclosure; owner reviews and submits before the deadline.

**Scope limits:** controller roles first. A second state machine, target modes and concurrent protocols are bonuses subject to measured slack and area. SRAM and local hardening are fallbacks below. USB and Ethernet are stretch goals only after required protocols and green precheck + GLS; no silicon or board claims from simulation. See [competition.md](competition.md) for rules.

## Milestone 3 — Assertions, differential random tests, and gate-level verification

Directed instruction-stream differential testing started with `make sim-trace`. Random programs, SystemVerilog assertions and formal checks remain open. Gate-level cocotb passed on `3177731` for the bring-up shell, on `754b74d` for the earlier pin engine, and on `d7de6f3` for the current shell, including UART TX and UART RX.

## Milestone 4 — Final Tiny Tapeout 8x4 precheck & sign-off

Commit `d7de6f3` passed the CMOS5L 8x4 GDS, precheck, and gate-level flow (`TinyTapeout/tt-gds-action@ttihp27a`, `pdk: ihp-sg13cmos5l`) in [run 52067725208](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/52067725208). Complete physical sign-off is not claimed: two max-fanout violations remain, and dedicated CDC review is pending. The bring-up shell previously passed the same flow on `3177731`. Local hardening + custom GDS action remains the fallback if GitHub Actions hits the 6-hour limit. An IHP SRAM macro stays unused unless standard-cell memory does not fit comfortably within the 8x4 budget. Rules: [competition.md](competition.md).

## Submission

Deadline **18 January 2027**. Status here is for the final candidate, not bring-up.

| Item | Status |
| --- | --- |
| Public repository | public on 2026-12-14 (`gh repo view --json visibility`); recheck at release |
| Passing Tiny Tapeout 8x4 GDS precheck & GLS | passed on `d7de6f3` in run 52067725208; remaining fanout and CDC review items are recorded above |
| Architecture and instruction-set doc | TX/RX engine, pin map, loader, and [architecture.md](architecture.md) |
| Assembler | verified for the current ISA, including wait/in/push |
| UART, SPI, and I2C example programs | partial: UART TX, UART RX, and SPI Modes 0–3 programs |
| Verification write-up | partial: directed tests |
| AI-usage note | not yet |
| Pmod and external-parts notes | not yet |
