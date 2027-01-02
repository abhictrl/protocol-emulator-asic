# Verification

`make verify` runs Verilator lint, five self-checking SystemVerilog benches and the Python assembler/model checks.

Standalone host-interface benches are separate:

```sh
make lint-host-cdc && make sim-host-cdc
make lint-host-load && make sim-host-load
make lint-host-tx && make sim-host-tx
make lint-host-rx && make sim-host-rx
```

Those targets do not change the default `make verify` regression. Check counts are simulation results from directed tests and, in the load integration bench, randomized request timing. They are not functional coverage, formal proof, or exhaustive verification.

Tiny Tapeout cocotb ([test/test.py](../test/test.py), [test/tb.v](../test/tb.v)) exercises the integrated shell through external pins: reset enables, four-phase load, autonomous protocol execution, incomplete images, word 31, programmed holds, handshake isolation, pin sampling, reset/reload, TX accept without reload, UART frames on `uio[2]`, held-request single transmission, backpressure, divider 434 timing, reset during transmission, RX handshake readback, UART RX U01–U10, SPI Mode 0 S01–S15, and SPI Modes 1–3 directed cases. UART RX uses the independent pin driver in [test/host_interface/uart_rx_driver.py](../test/host_interface/uart_rx_driver.py) and the loadable image from [sw/uart_rx.asm](../sw/uart_rx.asm). Details: [uart_rx.md](uart_rx.md). SPI Modes 0–3 use the pin-level peripheral and checker in [test/host_interface/spi_peripheral.py](../test/host_interface/spi_peripheral.py) and [test/host_interface/spi_checker.py](../test/host_interface/spi_checker.py), and the loadable images from [sw/spi.py](../sw/spi.py). Details: [spi.md](spi.md). These tests are shared by GitHub Actions RTL (`test.yaml`) and post-PnR gate-level simulation. Pre-redesign receive-readback tests remain preserved in [test/test_legacy_runtime.py](../test/test_legacy_runtime.py). Directed host-interface tests live in [test/host_interface/](../test/host_interface/), including D09, D11, D13 and the RX cases. See [milestones.md](milestones.md) for revision-specific results.

Gate-level cocotb for commit `d7de6f3` passed 19/19 tests in [GitHub Actions run 52067725208](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/52067725208). The downloaded `gatelevel_test_results/results.xml` lists those 19 passing test cases, including UART RX U01–U10. A UART transmit waveform drawn from that run's `tb.fst` is [img/uart_tx_gls_d7de6f3.svg](img/uart_tx_gls_d7de6f3.svg).

This is directed and lightly random simulation. It is not formal verification. H7 adds simulation-only SystemVerilog assertions and conservation checkers, plus a separate randomized standalone-engine differential regression. Formal proof remains deferred. Randomized host-interface verification is a later work package.

## H7 simulation assertions and conservation checkers

Reusable checker modules live under `tb/` and are compiled only into RTL simulation targets. They are not listed in `info.yaml`, `src/config.json`, or the synthesizable source list. Gate-level cocotb defines `GL_TEST` and does not compile these files, because the integrated checkers use hierarchical probes that a netlist does not preserve.

`shell_h7_chk` instantiates the group checkers for the Tiny Tapeout shell. Standalone benches instantiate only the checkers that match the modules under test. Existing directed checks and the standalone load/TX/RX monitors remain in place; the new modules add continuous, reusable observation rather than replacing those benches.

| Module | Role |
| --- | --- |
| `tb/cdc_startup_chk.sv` | Independent fill and idle reconstruction; no capture before qualification |
| `tb/load_exec_chk.sv` | Storage accepts versus completed load handshakes; execution entry |
| `tb/tx_buf_chk.sv` | TX occupancy, consume event, `din_ready` delay, conservation |
| `tb/rx_path_chk.sv` | RX presentation, retirement, inferred-push conservation |
| `tb/pio_exec_chk.sv` | Divider, preview, hold, pause; no instruction decoder |
| `tb/shell_pin_chk.sv` | Shell pin ownership and reset `uio_oe = 8'h42` |
| `tb/shell_h7_chk.sv` | Integrated wrapper used by `tb/tt_um_tb.sv` and RTL `test/tb.v` |

### Sampling and reset conventions

The DUT samples asynchronous host controls and `run` on `posedge clk`. The CDC checker reconstructs synchronizer fill and idle qualification from those posedge samples. Consequence checks observe settled DUT outputs on `negedge clk`. The engine checker captures `run` on `posedge clk` so a same-negedge bench update cannot race the completed cycle. `tb/pio_trace_tb.sv` updates the next drive vector 1 ns after the negedge compare for the same reason.

Concurrent SVA properties are clocked on `negedge clk` and compiled only under Verilator. Asynchronous reset assertion clears checker history immediately. Reset-output consequences are checked on a later settled `negedge clk` sample so the check does not race nonblocking reset updates.

Combinational events such as `din_consume`, `tx_accept` and `rx_read_accept` are sampled during the cycle in which they are true. Occupancy consequences appear on the following settled sample. `tick` is the combinational indication of the upcoming committing edge.

### Property inventory

| Group | Representative names | Spec mapping |
| --- | --- | --- |
| A. Reset and startup | `A_RESET_HOST_READY`, `A_FILL_READY`, `A_READY_EARLY`, `A_READY_LATE`, `A_QUAL_STICKY`, `A_STARTUP_LOAD` | HOST_INTERFACE_SPEC §§3.1–3.3, 10.2 |
| B. Load and entry | `B_STB_WIDTH`, `B_REQ_DUP`, `B_REQ_STROBE`, `B_STORAGE_REQ`, `B_ACK_HOLD`, `B_RUN_COUNT`, `B_ENTRY_TX`, `B_HELD_FINAL` | §§4.2–4.4, 10.2 |
| C. TX buffer | `C_ACCEPT_FULL`, `C_CONSUME_EVENT`, `C_PREVIEW_CONSUME`, `C_OCC_CLEAR`, `C_DIN_READY`, `C_REFILL`, `C_CONSERVE` | §§5.1–5.3, 10.2 |
| D. RX path | `D_VALID_HOLD`, `D_VALID_DROP`, `D_WAIT_ACK_PRESENT`, `D_RETIRE_ACK`, `D_REUSE`, `D_READ_ACCEPT`, `D_CONSERVE` | §§6.1–6.3, 10.2 |
| E. Engine | `E_DIV0`, `E_DIV_NORM`, `E_FIRST_TICK`, `E_DIV_TIMING`, `E_PREVIEW_COMMIT`, `E_HOLD_DEC`, `E_PAUSE_PREP` | ISA divider/preview rules; §4.4 |
| F. Shell pins | `F_OE_REQ`, `F_OE_ACK`, `F_RESET_OE`, `F_LOAD_PROTO`, `F_UO_RX` | pin contract and §3.1 |

The CDC checker independently requires two genuine fill samples and two consecutive idle observations, restarts idle counting after an interrupt, and requires DUT `host_ready` to rise at that independent qualification point and remain high until reset. It does not use DUT `host_ready` as the qualification reference.

The RX checker requires a valid presentation to remain valid until synchronized ACK, withdraws valid on the following settled sample independently of tick, holds presented data through ACK withdrawal, forbids retirement before ACK-high then ACK-low, forbids buffer reuse and new presentation while ACK is still high, and checks `rx_read_accept` in both directions. Same-tick replacement and retirement without replacement remain legal. Reset aborts these obligations.

RX push counts in `rx_path_chk` are inferred from occupancy rises, including same-tick replacement. That identity is not independent evidence that a `push` instruction executed. Internal consume and retirement counts use hierarchical probes; a pin-only monitor cannot observe them.

### Applicable simulation targets

| Target | Checkers executed |
| --- | --- |
| `make sim-host-cdc` | `cdc_startup_chk` |
| `make sim-host-load` | CDC, load, engine |
| `make sim-host-tx` | CDC, load, TX, engine |
| `make sim-host-rx` | CDC, load, TX, RX, engine |
| `make sim-pio`, `make sim-pins`, `make sim-trace` | `pio_exec_chk` |
| `make sim-rand-smoke`, `make sim-rand-ext`, `make sim-rand-replay` | `pio_exec_chk` |
| `make sim-tt` | `shell_h7_chk` and all group checkers |
| Isolated and default RTL cocotb | `shell_h7_chk` through `test/tb.v` |
| `make lint`, `make lint-host-*` | checkers absent; synthesizable RTL only |
| `make sim-uart` | checkers absent |
| Gate-level cocotb | checkers absent |

RTL Verilator cocotb compilation passes `--assert`. Icarus compilation keeps `-g2012` and does not receive `--assert`. Gate-level source lists exclude the checker files. Each checker prints `H7 checker enabled: <module>` at time 0.

### Checker-sensitivity results

Unmodified repository benches passed with the checkers enabled. Isolated scratch copies, not `src/`, were then mutated.

Earlier H7 demonstrations:

| Scratch fault | Detecting checker | Failure |
| --- | --- | --- |
| TX occupancy cleared whenever no accept occurs | `tx_buf_chk` `C_OCC_CLEAR` | `occupancy cleared without actual consumption` at 9820 ns in `host_tx_ctrl_tb` |
| `rx_valid` driven combinationally from occupancy | `rx_path_chk` `D_VALID_PREP` | `rx_valid rose before occupancy was visible` at 10440 ns in `host_rx_ctrl_tb` |
| Preview commits `pc` and `x` on non-tick cycles | `pio_exec_chk` `E_PREVIEW_COMMIT` | `architectural state changed on a non-committing cycle` at 13680 ns in `host_load_ctrl_tb` |

Corrective-pass demonstrations:

| Scratch fault | Detecting checker | Failure |
| --- | --- | --- |
| `rx_valid` withdrawal gated by `rx_read_accept` | `rx_path_chk` `D_VALID_DROP` | `synchronized ACK did not withdraw rx_valid independently of tick` at 10640 ns in `host_rx_ctrl_tb` |
| `rx_read` asserted while synchronized ACK is high | `rx_path_chk` `D_RETIRE_ACK` | `retirement before synchronized ACK-high then ACK-low` at 10620 ns in `host_rx_ctrl_tb` |
| `host_ready` asserted from `fill_seen` | `cdc_startup_chk` `A_READY_EARLY` | `host_ready asserted before independent qualification` at 140 ns in `host_cdc_tb` |
| Load write strobe held while the request remains high | `load_exec_chk` `B_STB_SVA` | `write strobe lasted more than one sample` at 520 ns in `host_load_ctrl_tb` |
| `use_prep` delayed by one divider count | `pio_exec_chk` `E_FIRST_TICK` | `missing or late first tick after 1 running samples` at 13640 ns in `host_load_ctrl_tb` |

Final uniqueness and tick-only withdrawal demonstrations:

| Scratch fault | Detecting checker | Failure |
| --- | --- | --- |
| Second single-cycle load strobe while L04 holds the same request | `load_exec_chk` `B_REQ_STROBE` | `another write strobe while the same request remains outstanding` at 860 ns in `host_load_ctrl_tb` |
| `rx_valid` withdrawal requires synchronized ACK and engine tick, divider 434, ACK away from tick | `rx_path_chk` `D_VALID_DROP` | `synchronized ACK did not withdraw rx_valid independently of tick` at 87640 ns in a scratch R05-focused `host_rx_ctrl_tb` |

Each mutated design compiled. Production `src/` was not modified. The held-strobe case demonstrates width detection. The L04 duplicate-strobe case demonstrates transaction uniqueness. The divider-434 tick-only withdrawal case matches the Section 10.4 item “drop `rx_valid` only on a tick”. The remaining Section 10.4 items stay in the later mutation campaign unless separately reproduced.

### Known limitations and deferred properties

- Checkers are simulation-only and are not a formal proof.
- Icarus is not installed on this machine. Configuration inspection shows Icarus would compile the procedural checkers with `-g2012` and without `--assert`. Actual Icarus compilation was not run.
- Gate-level simulation does not execute the internal checkers.
- Instant-instruction preview is checked only as “no architectural commit on a non-tick cycle”; the Python decoder is not duplicated in SystemVerilog.
- Legal earlier instant steps before a stalled instruction remain allowed; the checkers do not require PC or X to freeze whenever any instruction stalls.
- Committed OSR is not required to equal the accepted TX byte.
- Pin-visible TX conservation of completed handshakes remains the existing monitor/scoreboard responsibility.
- Randomized host-interface verification and the remaining Section 10.4 mutation campaign remain later H7 tasks.
- Randomized engine coverage of executed instruction variants is derived from a passive model-side observer. RTL evidence is limited to compared clocks, `din_ready`, `din_consume`, `rx_read_accept` and sampled PC transitions.

## Randomized standalone-engine differential verification

`tb/pio_rand.py` generates bounded programs and clock-level stimulus. `tb/pio_rand_tb.sv` compares the standalone `pio_sm` against the existing tick-level `Machine` in `sw/pio_model.py`. The deterministic 7574-clock `make sim-trace` regression is unchanged. These randomized targets are not part of `make verify` or GitHub Actions.

The harness derives committing ticks from the programmed divider and the reset/run history. It does not read internal RTL divider or preview state to choose expected ticks. `pio_exec_chk` remains enabled.

Programs contain 1–32 instruction words. Generation mixes structured families with constrained-random words: branch-heavy, scheduling chains, TX pull/shift, RX sample/push, mixed TX/RX, stalls, long instant chains, delay scheduling, PC wraparound, preview rollback, and constrained raw encodings. Required instruction classes, reserved and undefined SET NOPs, and Section 8.3 invalid pin fields are included. Boundary immediates, delays, addresses and pins are injected deliberately.

Stimulus randomizes TX data and `din_valid`, protocol pin inputs, `rx_read`, run pauses, reset/reload and divider. Divider 0 is loaded as a raw zero. Large dividers, including 434 and 65535, are confined to dedicated bounded cases. Preview/tick data and pin interactions, consecutive pulls, occupied pushes, same-tick RX replacement, pause before a committing tick, and reset during execution are generated as standalone engine stress. Those pin and `rx_read` patterns are not the integrated host-interface protocol.

A permanently stalled program is legal when the model predicts the same stall. Each program is bounded by a tick budget.

Registered architectural state, `din_ready` and `load_complete` are compared on `negedge clk`. Combinational `din_consume` and `rx_read_accept` are sampled after stimulus is stable and before the next `posedge clk`. Speculative preview registers are not compared.

Each seed/program pair uses an independent RNG, so replaying one program does not depend on earlier programs.

```sh
make sim-rand-smoke
make sim-rand-ext
make sim-rand-replay MODE=smoke SEED=1 PROGRAM=1 TICKS=128
make sim-rand-replay MODE=extended SEED=37 PROGRAM=6 TICKS=256
make sim-rand-replay DEDICATED=2
```

Smoke uses 5 seeds, 5 programs per seed and 128 ticks per program, plus four dedicated divider cases. Extended uses 100 seeds, 10 programs per seed and 256 ticks per program, plus the same dedicated cases. Extended mode uses the extended divider table, including divider 32. Replay must pass the original mode, tick budget and dedicated-case identity.

### Counter definitions

Coverage includes every generated program, the four dedicated divider cases, reset/reload episodes and program-boundary clocks.

| Counter | Definition | Sample point | Scope |
| --- | --- | --- | --- |
| `model_pull_consume` | `Machine.tick()` returned true | committing tick | all executed programs |
| `model_pull_success` / `model_pull_stall` | committed pull outcome from the passive observer | committing tick | once per committed pull attempt |
| RTL `din_consume` | pre-edge combinational consume | before committing `posedge clk` | every compared clock |
| RTL `din_ready` | registered consume pulse | following `negedge clk` | every compared clock |
| `model_rx_push_empty` | push into an empty buffer | after `Machine.tick()` | occupancy rose from empty |
| `model_rx_replace` | push after same-tick retirement | after `Machine.tick()` | retirement and new occupancy on one tick |
| `model_rx_replace_identical` | replacement whose new byte equals the retired byte | after `Machine.tick()` | subset of replacement |
| `model_push_stall` | push while the buffer remained occupied | committing tick | once per committed stall |
| `model_rx_accept` / RTL `rx_read_accept` | `rx_read` while occupied | model: tick start; RTL: pre-edge | every retiring tick |
| `rx_discard_reset` | occupied entry cleared by reset | reset insertion | once per discarded entry |
| `rx_remain_end` | occupied entry still present at case end | last clock of the epoch | once per terminal entry |
| `model_sampled_pc_wrap` | committed PC changed from 31 to 0 | after `Machine.tick()` | running ticks only |
| RTL `wrap_running` | sampled PC changed from 31 to 0 while `rst_n` stayed high | `negedge clk` | every compared clock |
| RTL `wrap_reset` | sampled PC changed from 31 to 0 on a reset clock | `negedge clk` | reset and program-boundary clocks |
| `model_instr_seq_wrap` | one executed instruction advanced PC from 31 to 0 | observer step | instruction transitions, not sampled PC |
| `model_exec_*` | instruction completed successfully | committing tick | blocked preview instructions and terminal stalls are excluded |
| `model_preview_rollback` | preview reached a pull that stalled, and no earlier pull succeeded on that tick | committing tick | genuine failed speculative preview pull |
| `model_pull_stall_tick_only` | pull stall first encountered on the committing tick | committing tick | preview never reached that pull |
| `model_pull_second_blocked` | later pull stalled after an earlier successful pull on the same tick | committing tick | not a preview rollback |
| `model_budget_*_attempt` | full instruction budget was attempted | committing tick | terminal stall counts as an attempt |
| `model_budget_*_complete` | full instruction budget completed successfully | committing tick | stall or blocked preview does not complete the budget |

`rx_read_accept` is a retirement count, not a push count. Instruction-transition wrap counts are not required to equal sampled architectural wrap counts. A single tick can execute several instructions, and an explicit `jmp 0` from PC 31 is not sequential wraparound.

An execution epoch starts when a program first runs after load or reload and ends at reset or case termination. For each initially empty epoch:

`successful pushes = accepted retirements + occupied entries discarded at reset + occupied entries remaining at epoch end`

Each terminal occupied entry is counted once. Replacement is one successful push, not two.

On 2027-01-01, Verilator 5.052, after the final observer and replay correction:

| Target | Result |
| --- | --- |
| Smoke | `RAND PASSED`, 29 programs, 150544 clocks, 0.64 s wall including compile, trace 3,613,056 bytes; byte-identical to the previous smoke corpus |
| Extended | `RAND PASSED`, 1004 programs, 2,353,640 clocks, 8.46 s wall, trace 56,487,360 bytes |
| Replay | smoke 1/1, smoke 1/2, extended 37/6, and all four dedicated cases matched the suite slice byte for byte |

The previous extended run used the smoke divider table because `main()` treated a missing `--ticks` value as a short budget. Correcting that selection changes extended stimulus. The previous extended trace was preserved for comparison. With that unchanged stimulus, the observer correction reproduces the independently established scheduling and budget totals: scheduling executions 48849, `set pins` 16596, `out` 16779, `in` 10512, two-step attempts 32548, two-step completions 30874, four-step attempts 44220, four-step completions 43712.

Failed speculative preview pulls on that unchanged stimulus are 19385. The previous counter reported 23005 because every divider ≥ 2 pull stall was labeled rollback. The remaining difference from the independent 19876 figure is reported, not forced.

Corrected extended results after the divider-table fix:

| Metric | Previous extended | Corrected extended |
| --- | --- | --- |
| Scheduling executions | over-counted preview blocks | 48830 |
| `set pins` / `out` / `in` | 26095 / 27383 / 18260 | 16620 / 16782 / 10470 |
| Preview rollback | 23005 | 19486 |
| Two-step attempt / complete | 32548 / not separated | 32548 / 30874 |
| Four-step attempt / complete | 44220 / not separated | 44269 / 43762 |
| Model / RTL successful pulls | 24560 / 24560 | 24448 / 24448 |
| RX pushes | 10507 = 10360+62+85 | 10428 = 10285+56+87 |
| RX epochs conserved | 1713 / 1713 | 1713 / 1713 |
| Running wrap | 3740 | 3740 |

Generation now fails if an RX epoch does not conserve, if observer pull or push success disagrees with `Machine.tick()`, or if a program does not complete its tick budget. Focused self-checks cover the scheduling preview case, the three pull-stall classes, attempted versus completed budgets, conservation failure and incomplete budgets.

Scratch mutations of `pio_sm.sv`, detected by the randomized smoke comparison independently of the directed benches:

| Scratch fault | First smoke failure | Replay |
| --- | --- | --- |
| Failed-pull rollback keeps speculative `prep_pc`/`prep_x` | clock 2904, field `pc`, expected 1 actual 2, seed 1 program 1 family `tx` divider 4 | replay clock 528, same expected/actual; good RTL replay passed |
| Tick instruction loop runs 3 steps instead of 2 | clock 3098, field `pc`, expected 2 actual 3, seed 1 program 2 family `rx` divider 1 | replay clock 69, same expected/actual; good RTL replay passed |
| `in` shifts `{isr[6:0], pin}` instead of `{pin, isr[7:1]}` | clock 3099, field `isr`, expected `0x80` actual `0x01`, seed 1 program 2 family `rx` divider 1 | replay clock 70, same expected/actual |

In all three cases the differential comparison detected the fault. `pio_exec_chk` did not fire first. Production `src/` was not modified.

Limitations: this is standalone `pio_sm` stress, not integrated host-interface randomized verification. Coverage of executed instruction variants is model-derived. Large-divider execution is intentionally sparse. The extended trace is about 50 MB and is written under `obj_dir/`.

## What the benches check

The UART, shell, engine, and differential benches change synchronous stimulus on `negedge clk`. The DUT samples on `posedge clk`. Those benches read outputs on `negedge clk` to keep stimulus and checks away from the sampling edge. Asynchronous host stimulus in the standalone CDC and load benches deliberately uses non-clock-aligned offsets.

The golden frame is `{stop, data[7:0], start}` = `{1, data, 0}`, sent from index 0:

- `tb/uart_tx_tb.sv` (100 MHz, `CLKS_PER_BIT = 868`): checks every one of the 8680 clocks that `tx` equals the expected bit and `tx_busy` is 1, then checks `tx == 1` and `tx_busy == 0` on the following clock.
- `tb/tt_um_tb.sv` (50 MHz): drives the H6 four-phase 66-byte host load, checks reset `uio_oe = 8'h42`, rejects a 65-byte image, executes an autonomous protocol-pin pattern, accepts a post-load TX byte without reloading, resets and reloads, executes word 31, checks handshake isolation while protocol pins 0–3 are driven, checks raw oversized pin masks, samples protocol pin 1, checks UART frames, identical payloads, a held TX request, delayed-pull backpressure, reset during transmission, and the external RX handshake including preparation, delayed acknowledge, held-ack backpressure, replacement, divider 434 valid withdrawal, reset abort, and TX/RX independence. The standalone engine benches still cover receive instruction behavior.
- `tb/pio_sm_tb.sv` (50 MHz, divider 434): standalone UART image; seven directed bytes, three back-to-back frames and a fresh frame after asynchronous mid-frame reset.
- `tb/pio_pins_tb.sv`: standalone four-bit pin checks with independent expected values. Covers legal pins 0–3, independent sampling from high physical inputs, ignored single-pin writes with retained delay, invalid `in`/`wait`/`jmp pin`, raw oversized masks, `out` preservation of pins 1–3, `set x, 31`, and reset/reload.
- `tb/pio_trace.py` and `tb/pio_trace_tb.sv`: compare `pc`, `x`, OSR, ISR, hold, pins, directions, receive state and byte acceptance after every clock with the tick model. Exercise dividers 0 (fallback), 1, 2 and 5; pause/restart, tick-only valid, speculative rollback, consecutive pulls, instruction budget, delayed holds, excess load strobe, word 31 wrap, `wait`, `in`, `push`, `rx_read`, four-bit pin programs, raw Section 8.3 encodings, and previewable instant NOPs for reserved opcode `111` and SET destinations `101`/`110`/`111`. This bench observes internal RTL state, not a gate netlist.

## Standalone M1 UART checker

```mermaid
flowchart TD
    tests[six test groups] --> send[send_and_check]
    send --> pulse[one-cycle tx_start pulse]
    pulse --> dut[uart_tx]
    golden[golden 8-N-1 frame] --> sample[sample tx and tx_busy every clock]
    dut --> sample
    sample --> errors[error counter]
    errors --> verdict["TEST PASSED, or TEST FAILED via fatal"]
```

A watchdog `$fatal`s if the run exceeds 20 ms, so a stuck FSM cannot spin forever. The first 40 mismatches print time, expected, and actual. Further prints are suppressed. The run stops after 200 errors.

### M1 test groups

| # | Group | What a failure means |
| --- | --- | --- |
| 1 | Reset, then idle hold (2000 clocks) | Line not high, `tx_busy` stuck, or a spontaneous frame |
| 2 | `00 FF 55 AA 01 80 A5` | Wrong level, wrong bit order, or wrong bit width. `01` vs `80` separates LSB-first from MSB-first |
| 3 | Five back-to-back frames with no extra bench wait | Counter, `bit_idx`, `shift_reg`, or output register not restarting cleanly |
| 4 | `tx_start` and scrambled data while busy, in START, mid-DATA, and STOP | A second frame, or the captured byte overwritten |
| 5 | `rst_n` low mid-frame, off the clock edge, then a fresh byte | Reset not asynchronous, or state/output registers not cleared |
| 6 | 20 constrained-random bytes, gaps of 0 to 50 clocks | Same checker on data the directed tests did not pick |

`tx_start` held high across frames is not a test. The M1 RTL treats it as level-sensitive in IDLE; the bench uses a one-cycle pulse.

## How to run

Verilator:

```sh
make lint
make sim       # sim-uart, sim-tt, sim-pio and sim-trace
make sim-trace # regenerate the trace, then compare RTL every clock
make verify    # lint, sim and model
make sim-rand-smoke
make sim-rand-ext
make sim-rand-replay SEED=1 PROGRAM=1 TICKS=128
make sim DUMP_VCD=1
```

Xilinx XSIM (M1 `uart_tx`):

```sh
xvlog -sv src/uart_tx.sv tb/uart_tx_tb.sv
xelab uart_tx_tb -timescale 1ns/1ps
xsim  uart_tx_tb -R
```

Add `-d DUMP_VCD` to `xvlog` for a waveform. `obj_dir/` and `*.vcd` are gitignored.

Tiny Tapeout cocotb (runs in GitHub Actions `test.yaml` and `gds.yaml` `gl_test`, requires Icarus Verilog + `test/requirements.txt`):

```sh
(cd test && make)           # RTL simulation
(cd test && make SIM=verilator EXTRA_ARGS=--timing && python -m cocotb_tools.check_results results.xml)
(cd test && GATES=yes make) # Gate-level simulation (requires PDK + gate_level_netlist.v)
```

## Mutation check

On 2026-09-30 a scratch copy of `src/uart_tx.sv` (not the file in `src/`) changed `shift_reg >> 1` to `shift_reg << 1`. The bench failed: first mismatch was frame `0xFF` bit 2, `tx` was 0 and the golden value was 1, then `$fatal` after too many errors (exit code 1). The repo RTL was not modified. This only shows the bench can see a bit-order bug. It is not a coverage metric.

On 2026-12-14 the differential bench rejected three separate scratch copies of `pio_sm.sv`: keeping speculative `x` on a stalled pull, moving the divider comparison one clock late, and dropping the high byte of instruction 31. All failed with a trace mismatch.

The same day, forcing all assembled delays to zero in memory failed three independent unit tests: instruction fields, last-address image and pin timing.

On 2026-12-24 the differential bench rejected scratch copies that shifted `isr` toward bit 0 and that inverted `wait` polarity. The shell bench rejected a scratch copy that drove `uio_oe` from the old `pindirs[4:0]` mapping, which would enable a host pin.

On 2026-12-27 three scratch copies of H6 `pio_sm.sv` were rejected. Truncated `jmp pin` validation failed `pio_pins_tb` and `pio_trace_tb`. Invalid single-pin writes that aliased pin 0 failed `pio_pins_tb` and `pio_trace_tb`. Ignored single-pin writes that dropped delay failed `pio_pins_tb` and `pio_trace_tb`. The UART `pio_sm_tb` still passed those scratch copies. The repository RTL was not modified.

## Standalone host-interface benches

`tb/host_cdc_tb.sv` checks reset release, synchronizer latency, startup qualification, held controls, and repeated reset. `tb/host_load_ctrl_tb.sv` instantiates `host_cdc`, `host_load_ctrl`, and `pio_sm` with `LOAD_UART_IMAGE=0` and ties `tx_accept` inactive so L11 still checks that a post-load request cannot write another program byte or raise a standalone load acknowledge. Directed tests cover reset, handshake protocol, and execution entry. The same bench also applies randomized request hold times and non-clock-aligned request offsets. A continuous monitor samples on `negedge clk` and counts write strobes, storage operations, and completed handshakes independently of the stimulus tasks.

`tb/host_tx_ctrl_tb.sv` instantiates the real `host_cdc`, `host_load_ctrl`, `host_tx_ctrl`, and `pio_sm` path. An independent scoreboard counts accepted bytes from a rising shared acknowledge during run, counts every asserted `din_ready` cycle as a consume observation, checks payload order against the committed OSR byte of the current directed programs, and checks that accepted minus consumed equals occupancy. Registered `tx_full` is compared with scoreboard occupancy on every settled sample, including samples where `din_ready` is asserted. Those directed programs leave the pulled byte in OSR; that comparison is not a universal OSR invariant for arbitrary programs that may immediately shift after `pull`. Directed cases cover empty-buffer accept, held request beyond consume, pull stall, full-buffer backpressure, first permitted refill edge, identical payloads, divider-1 consecutive pulls, divider >1 preview, late data between preview and tick, registered `din_ready` timing, reset during TX states, and no TX capture on the final load handshake. The late-arrival case waits until the preceding delay hold has completed, then checks an empty-buffer speculative pull, later TX acceptance, and consumption on the following tick. Load completion raises `run` on the same edge that `host_ack` falls; the engine observes `run` on the following edge.

`tb/host_rx_ctrl_tb.sv` instantiates the real `host_cdc`, `host_load_ctrl`, `host_tx_ctrl`, `host_rx_ctrl`, and `pio_sm` path. Hierarchical probes check `rx_read_accept`, engine occupancy, and same-tick replacement. The scoreboard counts pushes, retirements, presentations and completed handshakes, and requires occupancy to equal pushes minus retires. Directed cases cover reset outputs, RX inactivity before execution, full-clock preparation, delayed acknowledge, divider 434 valid withdrawal, held-high acknowledge, blocked consecutive pushes, same-tick replacement, identical consecutive payloads, reset abort in reachable handshake phases including `WAIT_ACK_LOW` and `RETIRE`, TX accept while RX is blocked, TX accept while an RX-only program is stalled on a subsequent `push`, divider 1, and divider 0 normalization. A timing case aligns the first observation of synchronized ACK low with an eligible tick while a later `push` is stalled, and checks that `rx_read` is already asserted before that committing edge. The same bench also covers ACK low between ticks and retirement without replacement, including cleared occupancy and external `rx_valid` after that retirement.

On 2026-12-25 the load bench rejected two scratch mutations of `host_load_ctrl.sv`: an illegal post-run write strobe, and premature withdrawal of the final acknowledge while the synchronized request remained high. Both failed protocol checks rather than a timeout. The repository RTL was not modified.

Helper tests in `test/test_host_helpers.py` and `test/host_interface/test_directed_helpers.py` cover the pin-level driver, monitor, and scoreboard. Reset-epoch checks keep completed or accepted payload mismatches visible after `begin_epoch()`, while unfinished planned transactions may still be cancelled by reset. An explicitly registered empty plan rejects any accepted payload at epoch close. An unregistered plan still allows unplanned observations to be discarded at reset. `test/host_smoke/` is an isolated cocotb fixture for those helpers. The H6 directed suite in `test/host_interface/` runs against the integrated shell, including D09, D11, D13 and the RX cases.

Shell-level UART transmit, UART receive, the RX handshake, and SPI Modes 0–3 are locally verified. `tb/pio_sm_tb.sv` and `tb/pio_trace_tb.sv` continue to check UART frames, `pull`, `push`, and `rx_read` on the standalone engine. UART RX model checks assemble [sw/uart_rx.asm](../sw/uart_rx.asm) and generate wire timing from the requested baud, not from the receiver divider. SPI model checks assemble the Mode 0 and CPHA=1 sources through [sw/spi.py](../sw/spi.py) and reconstruct MSB-first wire order independently of the host-side byte-reversal helper.

## Last verified

| | |
| --- | --- |
| Date | 2027-01-01 |
| Command | H7 randomized-engine final corrective pass: `python3 -B tb/pio_rand.py --self-check`; `make sim-rand-smoke`; `make sim-rand-ext`; replay equivalence for smoke 1/1, 1/2, extended 37/6 and four dedicated cases; `make sim-trace`; `make verify`. |
| Lint | Verilator 5.052, `-Wall`, clean (`uart_tx`, `pio_sm`, H6 shell, and the four host-controller lint targets). Checker files are excluded from those lint targets. |
| `uart_tx_tb` (100 MHz, `CLKS_PER_BIT=868`) | `TEST PASSED`, 34 frames, 0 errors, 8680 clocks/frame, `$finish` at 3 ms |
| `tt_um_tb` | `TEST PASSED`, 10474 checks, 0 errors; H6 load, execute, TX accept, UART frames, backpressure, reset/reload, word 31, handshake isolation, raw oversized masks, pin sampling and RX handshake. `shell_h7_chk` executed. |
| `pio_sm_tb` (50 MHz, divider 434) | `TEST PASSED`, 11 standalone engine frames |
| `pio_pins_tb` | `TEST PASSED`, 134 checks, 0 errors |
| `pio_trace_tb` | `TEST PASSED`, 7574 model/RTL clocks |
| Randomized engine smoke | `RAND PASSED`, 29 programs, 150544 clocks; pulls 439/439; RX epochs 43/43 conserved; running wrap 42 |
| Randomized engine extended | `RAND PASSED`, 1004 programs, 2353640 clocks; pulls 24448/24448; RX pushes 10428 = 10285+56+87; epochs 1713/1713; running wrap 3740 |
| Python model | seven directed TX bytes and three consecutive TX frames; reset image matched; 71 unit tests passed |
| Local cocotb RTL | Verilator 5.052, Python 3.13, cocotb 2.0.1: 48 shell tests passed, including UART RX, SPI, I2C and PS/2. `results.xml` listed 48 tests and 0 failures. `shell_h7_chk` executed. |
| H6 directed host-interface | 18 passing tests: D01, D02, D05, D06, D07, D08, D09, D10, D11, D12, D13, and RX R01, R02, R03/R04/R09, R05, R06/R07, R10, R11. `results.xml` listed 18 tests and 0 failures. `shell_h7_chk` executed. |
| `host_cdc_tb` | `TEST PASSED`, 158 checks, 0 errors |
| `host_load_ctrl_tb` | `TEST PASSED`, 1714 checks, 0 errors; 66 strobes, 66 storage operations, 66 completed handshakes |
| `host_tx_ctrl_tb` | `TEST PASSED`, 185 checks, 0 errors |
| `host_rx_ctrl_tb` | `TEST PASSED`, 364 checks, 0 errors; aligned ACK-low tick retirement at divider 1 and 434; `RETIRE` reset; TX accept during a stalled RX-only `push` |
| Host helper / directed helper | 50 host helper tests and 6 directed helper tests passed |
| UART RX shell cases | U01 idle, U02 valid frames, U03 false start, U04 framing error, U05 extended low, U06 back-to-back, U07 phase and ±2% baud at 115200, U08 9600/57600/115200, U09 backpressure, U10 reset during reception |
| SPI Mode 0 shell cases | S01 initialization, S02 TX starvation, S03–S10 directed Mode 0 payloads and timing, S11 peripheral delays, S12 consecutive transactions, S13 RX backpressure, S14 mid-transaction reset, S15 2.5 MHz and 1.25 MHz |
| SPI Modes 1–3 shell cases | directed payloads at 2.5 MHz and 1.25 MHz, configured delays, backpressure, and mid-transfer reset |
| Icarus cocotb | not run locally; `iverilog` is not installed on this machine. Dry-run inspection: Icarus compile uses `-g2012` and does not pass `--assert`; Verilator compile passes `--assert`. |
| Independent review, 2026-12-27 | Separate from the local Verilator runs. Icarus Verilog 12.0, cocotb 2.0.1: default cocotb 19/19, isolated host-interface 18/18, Python assembler/model 20/20, host helper unit tests 41/41. Strengthened 9.25-bit UART RX publication guard: 10/10 UART RX tests passed in a scratch copy. |
| Yosys synthesis sanity | not run; `yosys` is not installed on this machine |
| GDS / Precheck / GLS | Commit `d7de6f3` passed `gds`, `precheck`, `gl_test`, and `viewer` in [run 52067725208](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/52067725208). Worst setup slack +0.5951 ns, worst hold slack +0.1844 ns, zero setup and hold violations, 6,523 standard cells, 103,265 µm² standard-cell area, 8.547% utilization, Magic DRC/LVS/antenna pass, precheck pass, gate-level cocotb 19/19. Two max-fanout violations remain. Dedicated CDC and asynchronous-interface timing review remain pending. `754b74d` remains the previous pin-engine physical record. |
