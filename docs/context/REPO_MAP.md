# Repository map

Audit date: 2026-12-24. Generated artifacts, caches, and ignored build trees are omitted. Architecture is in [ARCHITECTURE.md](ARCHITECTURE.md). Test results are in [PROJECT_STATUS.md](PROJECT_STATUS.md).

## Directory tree

Tracked files from `git ls-files`, plus the empty untracked directories `fw/` and `syn/`:

```
.
├── .github/workflows/
│   ├── docs.yaml
│   ├── gds.yaml
│   ├── test.yaml
│   └── verify.yml
├── docs/
│   ├── img/{frame.svg,handshake.svg,gds.png,gds_logic.png}
│   ├── wavedrom/{frame.json,handshake.json}
│   ├── README.md
│   ├── competition.md
│   ├── info.md
│   ├── isa.md
│   ├── milestones.md
│   ├── uart_tx.md
│   └── verification.md
├── src/
│   ├── config.json
│   ├── pio_sm.sv
│   ├── tt_um_abhictrl_protocol_emulator.sv
│   └── uart_tx.sv
├── sw/
│   ├── pio_model.py
│   ├── test_pio_model.py
│   └── uart_tx.asm
├── tb/
│   ├── pio_sm_tb.sv
│   ├── pio_trace.py
│   ├── pio_trace_tb.sv
│   ├── tt_um_tb.sv
│   └── uart_tx_tb.sv
├── test/
│   ├── Makefile
│   ├── requirements.txt
│   ├── tb.v
│   └── test.py
├── fw/                  empty, untracked
├── syn/                 empty, untracked
├── info.yaml
├── Makefile
├── README.md
└── LICENSE
```

Ignored and omitted: `obj_dir/`, `runs/`, `tt/`, `tt_submission/`, `test/sim_build/`, `test/results.xml`, `*.vcd`, `*.fst`, `.cursor/`.

This audit adds `docs/context/` only.

## Source files

| File | Purpose |
| --- | --- |
| [src/uart_tx.sv](../../src/uart_tx.sv) | Milestone 1 fixed UART transmitter. Top for `uart_tx_tb`. Not in the chip source list. |
| [src/pio_sm.sv](../../src/pio_sm.sv) | Pin state machine, instruction memory, loader, tick pipeline. |
| [src/tt_um_abhictrl_protocol_emulator.sv](../../src/tt_um_abhictrl_protocol_emulator.sv) | Tiny Tapeout top. Instantiates `pio_sm`. |
| [src/config.json](../../src/config.json) | LibreLane / Tiny Tapeout harden settings: 20 ns clock, hold margin 0.20 ns, density 60. |
| [info.yaml](../../info.yaml) | Project metadata, 8x4 tiles, 50 MHz, source list, pin names. |
| [sw/uart_tx.asm](../../sw/uart_tx.asm) | UART transmit program. |
| [sw/pio_model.py](../../sw/pio_model.py) | Assembler, host-image packer, tick model, UART self-check. |
| [sw/test_pio_model.py](../../sw/test_pio_model.py) | Assembler and model unit tests. |

## Testbenches and checkers

| File | Purpose | Depends on |
| --- | --- | --- |
| [tb/uart_tx_tb.sv](../../tb/uart_tx_tb.sv) | M1 self-checking bench | `src/uart_tx.sv` |
| [tb/pio_sm_tb.sv](../../tb/pio_sm_tb.sv) | Standalone UART image bench | `src/pio_sm.sv` with `LOAD_UART_IMAGE=1` |
| [tb/tt_um_tb.sv](../../tb/tt_um_tb.sv) | Shell load, UART frames, receive readback | `pio_sm.sv`, shell |
| [tb/pio_trace.py](../../tb/pio_trace.py) | Emits per-clock drive/expect vectors | `sw/pio_model.py` |
| [tb/pio_trace_tb.sv](../../tb/pio_trace_tb.sv) | Compares RTL to those vectors | `src/pio_sm.sv`, `obj_dir/pio_trace.txt` |
| [test/tb.v](../../test/tb.v) | Cocotb wrapper around the chip top | shell + `pio_sm` |
| [test/test.py](../../test/test.py) | Cocotb tests | `sw/pio_model.py`, `test/tb.v` |
| [test/Makefile](../../test/Makefile) | Cocotb build; `PROJECT_SOURCES` must match `info.yaml` | |
| [test/requirements.txt](../../test/requirements.txt) | `pytest==8.4.2`, `cocotb==2.0.1` | |

## Documentation and configuration

| File | Purpose |
| --- | --- |
| [README.md](../../README.md) | Overview, quick start, roadmap |
| [docs/README.md](../README.md) | Doc index and verify-then-document rule |
| [docs/uart_tx.md](../uart_tx.md) | M1 transmitter notes |
| [docs/isa.md](../isa.md) | Instruction set, UART program, host contract |
| [docs/verification.md](../verification.md) | Bench descriptions and last recorded results |
| [docs/milestones.md](../milestones.md) | Evidence checklist and execution plan |
| [docs/competition.md](../competition.md) | Organizer constraints, not RTL claims |
| [docs/info.md](../info.md) | Tiny Tapeout datasheet text |
| [docs/wavedrom/*.json](../wavedrom/frame.json) | WaveDrom sources for README waveforms |
| [docs/img/*](../img/frame.svg) | Generated or exported figures |
| [LICENSE](../../LICENSE) | Apache license text |
| [.gitignore](../../.gitignore) | Ignores simulator, harden, and editor products |

## CI entry points

| Workflow | Trigger | What it runs |
| --- | --- | --- |
| [verify.yml](../../.github/workflows/verify.yml) | push, pull_request | `make verify` on Ubuntu with Verilator |
| [test.yaml](../../.github/workflows/test.yaml) | push | Icarus + cocotb, then `cocotb_tools.check_results` |
| [gds.yaml](../../.github/workflows/gds.yaml) | push except markdown/images | `tt-gds-action@ttihp27a`, PDK `ihp-sg13cmos5l`; then precheck, GLS, viewer |
| [docs.yaml](../../.github/workflows/docs.yaml) | push | Tiny Tapeout datasheet action |

Markdown-only pushes skip GDS because of `paths-ignore` in `gds.yaml` lines 4–7.

## Toolchain observed on this machine

| Tool | Version / status |
| --- | --- |
| Verilator | 5.052 2026-09-05 |
| Python | 3.13.7 system; cocotb venv reports 3.13.9 |
| cocotb | 2.0.1 in `obj_dir/cocotb-env` |
| Git | present |
| GitHub CLI | present |
| Icarus Verilog | missing |
| Docker, LibreLane, IHP PDK, KLayout, Magic, OpenROAD | missing |

GitHub `gds.yaml` uses action tag `ttihp27a`. The action file at that tag defaults LibreLane to `3.1.0` for this PDK. That version was not re-installed locally.

## Build, lint, simulation, synthesis commands

From the repository root:

```sh
make lint
make sim
make sim-uart
make sim-tt
make sim-pio
make sim-trace
make model
make verify
make docs
python3 sw/pio_model.py --assemble sw/uart_tx.asm --divider 434
```

`make verify` is lint, then the four Verilator benches, then the Python model and unit tests ([Makefile](../../Makefile) lines 42–74).

Cocotb, GitHub default:

```sh
cd test
make
python -m cocotb_tools.check_results results.xml
```

Cocotb on this machine, because Icarus is absent:

```sh
source obj_dir/cocotb-env/bin/activate
cd test
make SIM=verilator EXTRA_ARGS=--timing
python -m cocotb_tools.check_results results.xml
```

Gate-level cocotb, documented but not runnable here without PDK and netlist:

```sh
cd test
GATES=yes make
```

Chip synthesis/hardening is the GitHub `gds` workflow, or Tiny Tapeout local hardening. There is no in-repo synthesis Makefile. `src/config.json` is the harden configuration consumed by that flow.

XSIM commands for M1 are listed in the [Makefile](../../Makefile) header. They were not run.

## Top-level modules

| Use | Top |
| --- | --- |
| Chip / GDS / cocotb | `tt_um_abhictrl_protocol_emulator` |
| Standalone engine | `pio_sm` |
| M1 reference | `uart_tx` |
| Verilator benches | `uart_tx_tb`, `tt_um_tb`, `pio_sm_tb`, `pio_trace_tb` |
| Cocotb | `tb` in `test/tb.v` |

## Reproduce the current working state

The current working state is commit `754b74d` plus the uncommitted pin-input edits listed in [PROJECT_STATUS.md](PROJECT_STATUS.md). A clean checkout of `origin/main` reproduces the hardened `754b74d` engine, not the working-tree pin-input design.

To reproduce this audit's local results on the dirty tree:

1. Use Verilator 5.052 or another version that accepts the same `-Wall` benches.
2. From the repo root, run `make verify`. Expect the pass counts in [PROJECT_STATUS.md](PROJECT_STATUS.md).
3. For cocotb, use the existing `obj_dir/cocotb-env` or install [test/requirements.txt](../../test/requirements.txt). Run the Verilator cocotb command above if `iverilog` is missing.
4. Do not treat those results as GDS, precheck, or gate-level evidence for the pin-input revision.

To reproduce the last official physical result, check out `754b74d` and inspect [GDS run 50174602875](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/50174602875).
