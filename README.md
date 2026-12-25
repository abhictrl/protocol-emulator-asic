# Protocol Emulator ASIC

Programmable pin-engine ASIC for serial protocol emulation. A host loads a 66-byte program image containing a 16-bit divider and 32 16-bit instructions into a 32-word memory; the engine then drives and samples protocol pins under that programmable clock divider. UART transmission is demonstrated. SPI, I2C, and other protocol programs are not implemented.

This repository is a Jane Street ASIC competition entry targeting Tiny Tapeout IHP SG13CMOS5L, 8x4 tiles, 50 MHz.

## Current status

| Area | Status |
| --- | --- |
| Integrated chip | Pin engine in the Tiny Tapeout shell. Host load uses a write strobe and a `run` pin. Five protocol pins. |
| Demonstrated program | UART 8-N-1 transmit at divider 434, 50 MHz, 115207.4 baud |
| Standalone host path | Reset/CDC and four-phase load controller simulated. Not connected to the shell. |
| Physical implementation | Previous engine revision `754b74d` closed the 8x4 GDS, precheck, and gate-level flow. Latest programmable-engine RTL `27c06e0` has no new physical result. |

## Architecture

The diagram below is the currently integrated design. `uart_tx` is a separate Milestone 1 reference and is not instantiated by the shell. While `run` is low, `ui_in` carries load bytes. While `run` is high, `ui_in` carries the byte consumed by `pull`, and `uio[0]` is that byte's valid flag.

```mermaid
flowchart TB
  host["External host"]
  pads["Protocol pins uio[6:2]"]

  subgraph tt ["Tiny Tapeout shell"]
    load["Load bytes + strobe"]
    runpin["run"]
    sync["2-flop pin synchronizer"]
    mux["uo_out multiplexer"]

    subgraph engine ["Pin engine"]
      imem["32 × 16 instruction memory"]
      div["Clock divider"]
      exec["Preview / execute / commit"]
      regs["pins and pindirs"]
    end
  end

  host --> load
  host --> runpin
  host -->|"pull data + valid"| exec
  load --> imem
  load --> div
  imem --> exec
  runpin --> exec
  div --> exec
  exec --> regs
  regs --> pads
  pads --> sync
  sync --> exec
  regs --> mux
  exec --> mux
  mux --> host
```

Standalone host-interface blocks exist beside this integrated path:

- `host_cdc`: Asynchronous reset assertion, synchronized reset release, two-stage control synchronizers and startup qualification.
- `host_load_ctrl`: four-phase program-load handshake and automatic execution entry

Those blocks are independently simulated with `pio_sm`. They are not instantiated in the Tiny Tapeout shell. TX buffering, RX handshake, and the four-pin host map remain unimplemented.

## Hardware specifications

| Item | Value |
| --- | --- |
| Process / shuttle | IHP SG13CMOS5L, Tiny Tapeout |
| Tile allocation | 8x4 |
| Target clock | 50 MHz |
| Instruction width | 16 bits |
| Instruction memory | 32 words, flop-based |
| Load image | 66 bytes: 16-bit divider, then 32 little-endian instructions |
| Protocol pins, current shell | 5 (`uio[6:2]`) |
| Clock domains | One internal clock |

## Implemented capabilities

- Custom 16-bit instruction set with jumps, set, shift, pull, input sampling, push, and wait
- Reloadable instruction memory and programmable divider
- Instruction preview at divider ≥ 2, with tick-based commit and speculative rollback if `pull` has no byte; divider 1 and the divider-zero fallback execute directly without preview
- Programmable pin values and output enables
- Synchronized protocol-pin sampling and a directed receive/readback path
- UART transmit program loaded through the current shell
- Python assembler and cycle-level reference model
- Standalone fixed-function UART transmitter used as the Milestone 1 reference

Receive primitives exist. A UART receive program does not.

## Verification

Local simulation is directed and cycle-compared. Check counts are not coverage metrics, formal proof, or exhaustive verification.

| Check | Latest local result |
| --- | --- |
| `make verify` | Pass: UART, shell, engine, 4465 model/RTL clocks, assembler/model |
| Standalone CDC bench | 158 checks, 0 errors |
| Standalone load integration | 1714 checks, 0 errors; 66 strobes, 66 stores, 66 completed handshakes |
| Cocotb shell regression | 3 passing tests |

Mutation tests on scratch copies have rejected illegal post-run write strobes and premature final-acknowledge withdrawal. Details: [docs/verification.md](docs/verification.md).

## Physical implementation

The GDS images in `docs/img/` are historical renders of the fixed-function UART harden at `3177731`. They are not the current programmable-engine layout.

![Fixed-function UART floorplan from revision 3177731](docs/img/gds.png)

Revision `754b74d` later passed 8x4 GDS, precheck, gate-level simulation, and the layout viewer for the earlier pin engine. Those historical results do not cover the latest programmable-engine RTL at `27c06e0`. Timing, area, and power for `27c06e0` are unverified.

## Quick start

```sh
make lint
make sim
make verify
make lint-host-cdc && make sim-host-cdc
make lint-host-load && make sim-host-load
python3 sw/pio_model.py --assemble sw/uart_tx.asm --divider 434
```

`make verify` runs the default UART, shell, engine, and differential benches. The host CDC and load benches are isolated targets and are not part of `make verify`.

## Roadmap

1. Integrate the four-phase load path into the Tiny Tapeout shell
2. Add TX buffering
3. Add the RX handshake
4. Complete the host interface and pin-map migration
5. Extend verification
6. Physical implementation and sign-off for the finished interface

SPI and I2C programs remain planned work after the engine and host path are stable.

## Documentation

| Document | Contents |
| --- | --- |
| [docs/README.md](docs/README.md) | Documentation index |
| [docs/isa.md](docs/isa.md) | Instruction set, UART program, current host load |
| [docs/HOST_INTERFACE_SPEC.md](docs/HOST_INTERFACE_SPEC.md) | Selected host-interface direction |
| [docs/DESIGN_DECISIONS.md](docs/DESIGN_DECISIONS.md) | Host-interface design records |
| [docs/verification.md](docs/verification.md) | Benches, commands, and evidence |
| [docs/milestones.md](docs/milestones.md) | Milestone checklist and physical history |
| [docs/uart_tx.md](docs/uart_tx.md) | Fixed-function UART transmitter |
| [docs/competition.md](docs/competition.md) | Competition constraints |
| [docs/context/](docs/context/) | 2026-12-24 architectural audit |
