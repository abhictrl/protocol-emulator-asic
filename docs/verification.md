# Verification

`make verify` runs Verilator lint, four self-checking SystemVerilog benches and the Python assembler/model checks.

Standalone host-interface benches are separate:

```sh
make lint-host-cdc && make sim-host-cdc
make lint-host-load && make sim-host-load
```

Those targets do not change the default `make verify` regression. Check counts are simulation results from directed tests and, in the load integration bench, randomized request timing. They are not functional coverage, formal proof, or exhaustive verification.

Tiny Tapeout cocotb ([test/test.py](../test/test.py), [test/tb.v](../test/tb.v)) loads the assembled UART image and checks `0xA5` at the pins. A second program checks holds, output enables, word 31 wrap and an excess load byte using only the shell pins. A third program samples protocol pin 1, pushes `0xFF`, and requires `rx_read` before the pin view returns. These tests are shared by GitHub Actions RTL (`test.yaml`) and post-PnR gate-level simulation (`gds.yaml` / `gl_test`). See [milestones.md](milestones.md) for revision-specific results.

This is directed and lightly random simulation. It is not formal verification. Assertions and formal checks are Milestone 3.

## What the benches check

The UART, shell, engine, and differential benches change synchronous stimulus on `negedge clk`. The DUT samples on `posedge clk`. Those benches read outputs on `negedge clk` to keep stimulus and checks away from the sampling edge. Asynchronous host stimulus in the standalone CDC and load benches deliberately uses non-clock-aligned offsets.

The golden frame is `{stop, data[7:0], start}` = `{1, data, 0}`, sent from index 0:

- `tb/uart_tx_tb.sv` (100 MHz, `CLKS_PER_BIT = 868`): checks every one of the 8680 clocks that `tx` equals the expected bit and `tx_busy` is 1, then checks `tx == 1` and `tx_busy == 0` on the following clock.
- `tb/tt_um_tb.sv` (50 MHz, divider 434): drives the shell's 66-byte host load, checks `0xA5` over all 4340 frame clocks including unused outputs, resets, checks idle before reload, then reloads and checks `0x55`. A later divider-5 program samples pin 1, checks the pushed `0xFF` on `uo_out`, and checks that `rx_read` returns the pin view. Host pins `uio[1:0]` and `uio[7]` stay released.
- `tb/pio_sm_tb.sv` (50 MHz, divider 434): standalone UART image; seven directed bytes, three back-to-back frames and a fresh frame after asynchronous mid-frame reset.
- `tb/pio_trace.py` and `tb/pio_trace_tb.sv`: compare `pc`, `x`, OSR, ISR, hold, pins, directions, receive state and byte acceptance after every clock with the tick model. Exercise dividers 0 (fallback), 1, 2 and 5; pause/restart, tick-only valid, speculative rollback, consecutive pulls, instruction budget, delayed holds, excess load strobe, word 31 wrap, `wait`, `in`, `push` and `rx_read`. This bench observes internal RTL state, not a gate netlist.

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

## Standalone host-interface benches

`tb/host_cdc_tb.sv` checks reset release, synchronizer latency, startup qualification, held controls, and repeated reset. `tb/host_load_ctrl_tb.sv` instantiates `host_cdc`, `host_load_ctrl`, and `pio_sm` with `LOAD_UART_IMAGE=0`. Directed tests cover reset, handshake protocol, and execution entry. The same bench also applies randomized request hold times and non-clock-aligned request offsets. A continuous monitor samples on `negedge clk` and counts write strobes, storage operations, and completed handshakes independently of the stimulus tasks.

On 2026-12-25 the load bench rejected two scratch mutations of `host_load_ctrl.sv`: an illegal post-run write strobe, and premature withdrawal of the final acknowledge while the synchronized request remained high. Both failed protocol checks rather than a timeout. The repository RTL was not modified.

Helper tests in `test/test_host_helpers.py` and `test/host_interface/test_directed_helpers.py` cover the future pin-level driver, monitor, and scoreboard. `test/host_smoke/` is an isolated cocotb fixture for those helpers. The future directed suite in `test/host_interface/` still targets the unimplemented shell contract and is expected to fail against the current shell.

## Last verified

| | |
| --- | --- |
| Date | 2026-12-25 |
| Command | `make verify`; `make sim-host-cdc`; `make sim-host-load` |
| Lint | Verilator 5.052, `-Wall`, clean (`uart_tx`, `pio_sm`, shell, `host_cdc`, `host_load_ctrl`) |
| `uart_tx_tb` (100 MHz, `CLKS_PER_BIT=868`) | `TEST PASSED`, 34 frames, 0 errors, 8680 clocks/frame, `$finish` at 3 ms |
| `tt_um_tb`, `pio_sm_tb` (50 MHz, divider 434) | `TEST PASSED`, two shell loads, one receive readback and 11 standalone engine frames |
| `pio_trace_tb` | `TEST PASSED`, 4465 model/RTL clocks |
| Python model | seven directed bytes and three consecutive frames; reset image matched; seven unit tests passed |
| Local cocotb RTL | Verilator 5.052, Python 3.13, cocotb 2.0.1: UART, delay/wrap and pin-input/readback tests passed; results XML checked |
| `host_cdc_tb` | `TEST PASSED`, 158 checks, 0 errors |
| `host_load_ctrl_tb` | `TEST PASSED`, 1714 checks, 0 errors; 66 strobes, 66 storage operations, 66 completed handshakes |
| Host helper / directed helper / smoke | 35, 6, and 1 passing tests |
| GDS / Precheck / GLS | **not yet verified** for `27c06e0` or the current working tree. `754b74d` passed those jobs on 2026-12-17 |
