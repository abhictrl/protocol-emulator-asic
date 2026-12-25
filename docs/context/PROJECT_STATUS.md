# Project status

Audit date: 2026-12-24. Tests below were run in this audit and were not used to change source. Architecture is in [ARCHITECTURE.md](ARCHITECTURE.md). Reproduction commands are in [REPO_MAP.md](REPO_MAP.md).

## Git state

| Item | Value |
| --- | --- |
| Branch | `main` |
| Latest commit | `754b74dd36f04d1462691f22b84da92b378a701f` |
| Commit subject | Raise the post-CTS hold margin after the fast corner missed by 11 ps. |
| GitHub `origin/main` | `754b74dd36f04d1462691f22b84da92b378a701f` |
| Local `origin/main` tracking ref | stale at `25fc0886fb12c6a0eb47b5117ff833e8d69bb810` |
| Working tree | dirty; pin-input work is uncommitted |

Uncommitted modified files:

- `README.md`, `docs/info.md`, `docs/isa.md`, `docs/milestones.md`, `docs/verification.md`, `info.yaml`
- `src/pio_sm.sv`, `src/tt_um_abhictrl_protocol_emulator.sv`
- `sw/pio_model.py`, `sw/test_pio_model.py`, `sw/uart_tx.asm`
- `tb/pio_sm_tb.sv`, `tb/pio_trace.py`, `tb/pio_trace_tb.sv`, `tb/tt_um_tb.sv`
- `test/test.py`

Untracked generated files: `sw/__pycache__/`. Not part of the design.

`git status` reports `main` ahead of `origin/main` by 1 because the local tracking ref was not updated. `git ls-remote` shows GitHub `main` already at `754b74d`.

## Completed milestones

From source, passing runs, and recorded GitHub jobs:

| Milestone | Status | Evidence |
| --- | --- | --- |
| M1 fixed UART TX | Verified in local simulation | `uart_tx` plus `tb/uart_tx_tb.sv`; this audit's `make verify` |
| TT 8x4 bring-up of the earlier fixed shell | Verified on GitHub for `3177731` | Recorded in [docs/milestones.md](../milestones.md) lines 19–24 |
| Reloadable UART TX engine | Verified locally; `754b74d` hardened | Local benches; GitHub GDS/precheck/GLS success on `754b74d` |
| Pin input and host contract | Implemented and locally simulated in the working tree | This audit's `make verify` and cocotb; not committed; not hardened |

GitHub jobs for committed `754b74d`, confirmed in this audit:

- [gds](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/50174602875): success, including precheck, `gl_test`, viewer
- [verify](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/50174602604): success
- [test](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/50174602864): success
- [docs](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/50174603518): success

Those GitHub jobs ran the committed `754b74d` tree, which still had the older two-test cocotb suite and the pre-pin-input shell.

## Feature inventory

### Fully implemented and locally verified in the working tree

- Fixed `uart_tx` 8-N-1 transmitter.
- `pio_sm` instruction engine: load, divider, hold, pull, out, set, jmp, wait, in, push, pin/pindir updates.
- Host load/reload through the Tiny Tapeout shell.
- UART transmit program at divider 434.
- Assembler, host-image packer, and tick model.
- Synchronized protocol inputs and host readback of a pushed byte.
- Host pins `uio[1:0]` and `uio[7]` held as inputs.

### Partially implemented

- Receive path: primitives and a directed sample/push/readback test exist. There is no UART RX program, start-bit search, mid-bit sample, or framing check.
- Verification: directed benches and a cycle-by-cycle model compare exist. Assertions, constrained-random programs, coverage metrics, and formal proofs do not.
- Physical flow: configured and previously passing on `754b74d`. The current pin-input RTL has no GDS, precheck, or GLS result.
- Documentation: ISA, pinout, and verification pages describe the working tree. README layout pictures are still the `3177731` fixed-transmitter harden ([README.md](../../README.md) lines 3–9).

### Planned and unimplemented

From [docs/milestones.md](../milestones.md) lines 56–67:

- UART RX protocol program and checker.
- SPI modes 0–3.
- I2C 100/400 kHz with open-drain and pull-up model.
- Flexibility demo program.
- M3 assertions / random differential tests / final GLS.
- M4 freeze, clean-checkout reproduction, submission package, AI-use note, Pmod notes.

`fw/` and `syn/` exist as empty directories and are not in `git ls-files`.

## Verification methodology

Directed, self-checking simulation. Stimulus changes on `negedge clk`; outputs are sampled on `negedge clk` ([docs/verification.md](../verification.md) lines 9–11). The tick model is compared with `pio_sm` every clock by `tb/pio_trace.py` / `tb/pio_trace_tb.sv`. This is not formal verification and no coverage database is produced.

Scratch mutation checks are recorded in [docs/verification.md](../verification.md) lines 79–86. This audit did not re-run those mutations.

## Test cases

| Bench | What it checks |
| --- | --- |
| `tb/uart_tx_tb.sv` | Reset/idle, directed bytes, back-to-back frames, ignored start while busy, async mid-frame reset, 20 random frames |
| `tb/pio_sm_tb.sv` | Hardcoded UART image, 11 frames, mid-frame reset |
| `tb/tt_um_tb.sv` | Host load, `0xA5`, reset/reload `0x55`, then divider-5 sample pin 1, push `0xFF`, `rx_read` |
| `tb/pio_trace_tb.sv` | 4465 clocks of model/RTL compare across dividers 0/1/2/5 and an RX wait/in/push program |
| `sw/pio_model.py` | UART frames and reset-image match |
| `sw/test_pio_model.py` | Seven unit tests: image bytes, encodings, rejects, delays, wait/in/push/`set pin` |
| `test/test.py` | Cocotb: UART `0xA5`, delays/wrap, pin input and readback |

Coverage gaps visible from the tests:

- No SPI, I2C, or UART RX protocol checker.
- Cocotb UART test sends one byte and does not repeat the Verilator reset/reload sequence.
- `pio_sm_tb` ties `pin_in=0` and does not exercise receive.
- No gate-level run of the working tree.
- GitHub `test.yaml` uses Icarus; this machine has no `iverilog`, so local cocotb used Verilator.

## Latest reproducible simulation results

Commands run in this audit, working tree as found:

```sh
make verify
```

Result: exit 0.

- Verilator 5.052 `-Wall` lint clean for `uart_tx`, `pio_sm`, and the shell.
- `uart_tx_tb`: `TEST PASSED`, 34 frames, 0 errors, `$finish` at 3 ms.
- `tt_um_tb`: `TEST PASSED`, `$finish` at 235 us.
- `pio_sm_tb`: `TEST PASSED`, 11 frames, 0 errors, `$finish` at 1 ms.
- `pio_trace_tb`: `TEST PASSED: 4465 model/RTL clocks`.
- `python3 sw/pio_model.py`: 7 directed bytes, 3 back-to-back frames, assembler matches reset image.
- `python3 -B -m unittest discover -s sw`: 7 tests, OK.

```sh
source obj_dir/cocotb-env/bin/activate
cd test && make SIM=verilator EXTRA_ARGS=--timing
python -m cocotb_tools.check_results results.xml
```

Result: exit 0. `TESTS=3 PASS=3 FAIL=0 SKIP=0`.

- `test_uart_program`: PASS, 106910 ns
- `test_delays_and_wrap`: PASS, 4170 ns
- `test_pin_input_and_readback`: PASS, 3970 ns

Not run: Icarus cocotb, `GATES=yes` simulation, local harden, local precheck, `make docs`.

## Synthesis and implementation results

No local synthesis was run in this audit. Docker, LibreLane, the PDK, and Icarus are not installed on this machine.

Recorded physical results for committed `754b74d`, from [docs/milestones.md](../milestones.md) lines 46–47 and the successful GitHub GDS run:

- Worst setup slack +1.8059 ns
- Worst hold slack +0.0901 ns
- Zero setup, hold, slew, and capacitance violations
- Precheck passed
- Gate-level cocotb passed the then-current two shell tests

Those numbers are not evidence for the uncommitted pin-input RTL.

Earlier recorded failures, kept for history: `2c30d96` setup fail; `25fc088` one fast-corner hold miss of −0.011328 ns ([docs/milestones.md](../milestones.md) lines 42–44).

## Known issues, TODOs, and technical debt

- Current pin-input work is uncommitted and unhardened.
- `din_ready` is internal only ([src/tt_um_abhictrl_protocol_emulator.sv](../../src/tt_um_abhictrl_protocol_emulator.sv) line 76).
- `uo_out` switches from pin view to `rx_data` while `rx_valid` is set, so UART TX is not visible on `uo_out[0]` during a pending receive byte ([lines 72](../../src/tt_um_abhictrl_protocol_emulator.sv)).
- Host `din_valid` and `rx_read` are not synchronized; protocol pins are.
- No partial-load interlock ([docs/isa.md](../isa.md) line 114).
- `uart_tx` `tx` is still a Moore decode, with documented glitch risk ([src/uart_tx.sv](../../src/uart_tx.sv) lines 34–39).
- GitHub Actions `test.yaml` expects Icarus ([`.github/workflows/test.yaml`](../../.github/workflows/test.yaml) lines 12–14).
- Local `origin/main` tracking ref is stale.
- Empty `fw/` and `syn/` directories.
- Submission items still open: AI-use note, Pmod notes, protocol examples, final GDS of the finished engine ([docs/milestones.md](../milestones.md) lines 76–86).

## Correctness and synthesizability concerns

These are observations, not confirmed silicon bugs.

- The pin-input revision adds synchronizers, `isr`, receive flag, and extra decode. Timing closure on `754b74d` does not prove this revision meets 20 ns.
- `pio_sm` instruction memory is inferred as flops. That matched the earlier area result on `754b74d` (about 7.8% utilization in that run's metrics), but the new revision has not been synthesized here.
- Preview of `in` can compute a next `isr` on a non-tick clock, but `isr` commits only on the tick ([src/pio_sm.sv](../../src/pio_sm.sv) lines 182–188, 271–277). The tick model treats `in` as tick-side scheduling. The 4465-clock compare passed, so the committed behavior matched in the directed traces.
- Shell pad equation relies on Verilog `&` binding tighter than `|` ([src/tt_um_abhictrl_protocol_emulator.sv](../../src/tt_um_abhictrl_protocol_emulator.sv) line 40). The current tests passed with that expression.
- Cocotb `tb.v` does not loop `uio_out` back to `uio_in`. The shell computes pad readback itself, so a driven pin can still be sampled. External open-drain behavior is untested.

## Documentation versus implementation

| Item | Observation |
| --- | --- |
| Working tree vs `754b74d` | Docs in the working tree describe pin input; GitHub `main` does not contain that RTL |
| README GDS pictures | Still `3177731` fixed-transmitter layout ([README.md](../../README.md) lines 3–9) |
| [docs/README.md](../README.md) line 35 | Still says precheck, area, and timing closure are Milestone 4 and not claimed; [docs/milestones.md](../milestones.md) lines 46–47 records a passing `754b74d` harden |
| [docs/milestones.md](../milestones.md) line 21 | Bring-up row still describes the old registered `tx`/`tx_busy` shell; current top is the pin engine |
| [docs/milestones.md](../milestones.md) line 67 | M3 text says final engine GLS remains open; `754b74d` GLS passed for that older engine, not for the working tree |
| ISA vs RTL | Working-tree [docs/isa.md](../isa.md) matches the inspected encodings and host map |
| `info.yaml` pin names | Working tree matches the shell mapping |

## Outstanding engineering decisions

These are open in the repository; this audit does not choose among them.

- Whether the uncommitted pin-input tree is the baseline to commit and harden.
- UART RX divider and sample point.
- Whether `din_ready` or `rx_valid` should occupy a dedicated pin.
- Whether `uo_out` should keep muxing pin view and receive byte.
- Flexibility-demo protocol.
- Whether a second state machine or target role is in scope before 18 January 2027.
- When to write the AI-use and Pmod notes.
