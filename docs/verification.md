# Verification

Self-checking simulation of [src/uart_tx.sv](../src/uart_tx.sv) by [tb/uart_tx_tb.sv](../tb/uart_tx_tb.sv) and of the Tiny Tapeout 8x4 bring-up shell [src/tt_um_abhictrl_protocol_emulator.sv](../src/tt_um_abhictrl_protocol_emulator.sv) by [tb/tt_um_tb.sv](../tb/tt_um_tb.sv). No UVM, no classes, no simulator-specific constructs. Both benches are standard SystemVerilog written to run under Verilator and Xilinx XSIM. The recorded results below are Verilator.

A Tiny Tapeout cocotb testbench ([test/test.py](../test/test.py), [test/tb.v](../test/tb.v)) is also staged for GitHub Actions RTL (`test.yaml`) and post-PnR gate-level simulation (`gds.yaml` / `gl_test`). It is **not yet verified** until GitHub Actions runs it.

This is directed and lightly random simulation. It is not formal verification. Assertions and formal checks are Milestone 3.

## What the benches check

Stimulus changes on `negedge clk`. The DUT samples on `posedge clk`. Outputs are read on `negedge clk`, so the bench never races the DUT.

The golden frame is `{stop, data[7:0], start}` = `{1, data, 0}`, sent from index 0:

- `tb/uart_tx_tb.sv` (100 MHz, `CLKS_PER_BIT = 868`): checks every one of the 8680 clocks that `tx` equals the expected bit and `tx_busy` is 1, then checks `tx == 1` and `tx_busy == 0` on the following clock.
- `tb/tt_um_tb.sv` (50 MHz, `CLKS_PER_BIT = 434`): checks the Tiny Tapeout pin shell (`ui_in`, `uo_out`, `uio_in`, `uio_out`, `uio_oe`, `ena`, `clk`, `rst_n`), including the 1-cycle pipeline latency of the registered `tx`/`tx_busy` outputs, every one of the 4340 frame clocks, and that unused outputs (`uo_out[7:2]`, `uio_out`, `uio_oe`) stay 0 at all times.

```mermaid
flowchart TD
    tests[six test groups] --> send[send_and_check]
    send --> pulse[one-cycle tx_start pulse]
    pulse --> dut[uart_tx / tt_um shell]
    golden[golden 8-N-1 frame] --> sample[sample tx and tx_busy every clock]
    dut --> sample
    sample --> errors[error counter]
    errors --> verdict["TEST PASSED, or TEST FAILED via fatal"]
```

A watchdog `$fatal`s if the run exceeds 20 ms, so a stuck FSM cannot spin forever. The first 40 mismatches print time, expected, and actual. Further prints are suppressed. The run stops after 200 errors.

## Tests

| # | Group | What a failure means |
| --- | --- | --- |
| 1 | Reset, then idle hold (2000 clocks in `uart_tx_tb`, 1000 clocks in `tt_um_tb`) | Line not high, `tx_busy` stuck, unused pins non-zero, or a spontaneous frame |
| 2 | `00 FF 55 AA 01 80 A5` | Wrong level, wrong bit order, or wrong bit width. `01` vs `80` separates LSB-first from MSB-first |
| 3 | Back-to-back frames (5 in `uart_tx_tb`, 3 in `tt_um_tb`) with no extra bench wait | Counter, `bit_idx`, `shift_reg`, or output register not restarting cleanly |
| 4 | `tx_start` and scrambled data (plus `uio_in[7:1]` in `tt_um_tb`) while busy, in START, mid-DATA, and STOP | A second frame, or the captured byte overwritten |
| 5 | `rst_n` low mid-frame, off the clock edge, then a fresh byte | Reset not asynchronous, or state/output registers not cleared |
| 6 | Constrained-random bytes (20 in `uart_tx_tb`, 10 in `tt_um_tb`), gaps of 0 to 50 clocks | Same checker on data the directed tests did not pick |

`tx_start` held high across frames is not a test. The RTL treats it as level-sensitive in IDLE; both benches document that and always use a one-cycle pulse.

## How to run

Verilator:

```sh
make lint
make sim       # runs both sim-uart and sim-tt
make verify    # lint, then sim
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
cd test && make          # RTL simulation (not yet run locally)
cd test && GATES=yes make  # Gate-level simulation (requires PDK + gate_level_netlist.v)
```

## Mutation check

On 2026-09-30 a scratch copy of `src/uart_tx.sv` (not the file in `src/`) changed `shift_reg >> 1` to `shift_reg << 1`. The bench failed: first mismatch was frame `0xFF` bit 2, `tx` was 0 and the golden value was 1, then `$fatal` after too many errors (exit code 1). The repo RTL was not modified. This only shows the bench can see a bit-order bug. It is not a coverage metric.

## Last verified

| | |
| --- | --- |
| Date | 2026-11-29 |
| Command | `make verify` |
| Lint | Verilator 5.052, `-Wall`, clean (`uart_tx` and `tt_um_abhictrl_protocol_emulator`) |
| `uart_tx_tb` (100 MHz, `CLKS_PER_BIT=868`) | `TEST PASSED`, 34 frames, 0 errors, 8680 clocks/frame, `$finish` at 3 ms |
| `tt_um_tb` (50 MHz, `CLKS_PER_BIT=434`) | `TEST PASSED`, 22 frames, 0 errors, 4340 clocks/frame, `$finish` at 2 ms |
| Cocotb / GDS / Precheck / GLS | **not yet verified** (workflows staged for GitHub Actions) |
