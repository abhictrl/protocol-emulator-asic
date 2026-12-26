# Protocol Emulator ASIC

Programmable pin-engine ASIC for serial protocol emulation. A host loads a 66-byte program image: a two-byte divider stored in the divider register, then 64 instruction bytes stored in the 32-word memory. The engine then drives and samples protocol pins under that programmable clock divider. After execution starts, later host bytes enter a one-byte TX buffer. UART transmission is locally verified on the integrated shell and on the standalone engine. SPI, I2C, and other protocol programs are not implemented.

This repository is a Jane Street ASIC competition entry targeting Tiny Tapeout IHP SG13CMOS5L, 8x4 tiles, 50 MHz.

## Current status

| Area | Status |
| --- | --- |
| Integrated chip | Pin engine in the Tiny Tapeout shell. H4 four-phase program loading and one-byte TX buffering are integrated. The RX handshake is not. |
| Demonstrated program | UART 8-N-1 transmit at divider 434, 50 MHz, 115207.4 baud, locally verified on the integrated shell and on the standalone engine. |
| Host path | Shared reset/CDC, four-phase load handshake, automatic execution after the 66th completed handshake, and four-phase TX accept into a one-byte buffer. |
| Physical implementation | Previous engine revision `754b74d` closed the 8x4 GDS, precheck, and gate-level flow. The H4 working tree has no new physical result. |

## Architecture

The diagram below is the currently integrated H4 design. `uart_tx` is a separate Milestone 1 reference and is not instantiated by the shell. `ui_in` carries bundled program-load bytes during loading and bundled TX bytes during execution. `uo_out` and `uio[6]` stay reserved and inactive until the RX handshake.

```mermaid
flowchart TB
  host["External host"]
  pads["Protocol pins uio[5:2]"]

  subgraph tt ["Tiny Tapeout shell"]
    cdc["host_cdc"]
    load["host_load_ctrl"]
    tx["host_tx_ctrl"]
    sync["2-flop protocol-pin synchronizer"]

    subgraph engine ["Pin engine"]
      imem["32 × 16 instruction memory"]
      div["Clock divider"]
      exec["Preview / execute / commit"]
      regs["pins and pindirs"]
    end
  end

  host -->|"load_req / tx_req / rx_ack"| cdc
  host -->|"bundled ui_in data"| div
  host -->|"bundled ui_in data"| imem
  host -->|"bundled ui_in data"| tx
  cdc -->|"rst_n_int, req_sync, host_ready"| load
  cdc -->|"rst_n_int, req_sync, host_ready"| tx
  cdc -->|"rst_n_int"| exec
  load -->|"write strobe"| div
  load -->|"write strobe"| imem
  engine -->|"load_complete"| load
  load -->|"internal run"| exec
  load -->|"internal run"| tx
  tx -->|"tx_accept"| load
  tx -->|"tx_data, tx_full"| exec
  exec -->|"din_consume"| tx
  load -->|"host_ack"| host
  imem --> exec
  div --> exec
  exec --> regs
  regs --> pads
  pads --> sync
  sync --> exec
```

Internal `pio_sm` pins remain five bits until H6. The shell exposes only protocol pins 0–3. Internal pin 4 cannot drive a host handshake pin.

## Hardware specifications

| Item | Value |
| --- | --- |
| Process / shuttle | IHP SG13CMOS5L, Tiny Tapeout |
| Tile allocation | 8x4 |
| Target clock | 50 MHz |
| Instruction width | 16 bits |
| Instruction memory | 32 words, flop-based |
| Load image | 66 bytes: 16-bit divider, then 32 little-endian instructions |
| Protocol pins, H4 shell | 4 (`uio[5:2]`) |
| TX buffer | 1 byte |
| Clock domains | One internal clock |

## Implemented capabilities

- Custom 16-bit instruction set with jumps, set, shift, pull, input sampling, push, and wait
- Reloadable instruction memory and programmable divider
- Instruction preview at divider ≥ 2, with tick-based commit and speculative rollback if `pull` has no byte; divider 1 and the divider-zero fallback execute directly without preview
- Programmable pin values and output enables
- Synchronized protocol-pin sampling on the bonded pins 0–3
- Four-phase program loading and automatic execution after the 66th completed handshake
- One-byte TX buffer with four-phase accept, shared registered acknowledge, and engine consume on `pull`
- Python assembler and cycle-level reference model
- Standalone fixed-function UART transmitter used as the Milestone 1 reference
- Standalone `pio_sm` UART transmit and receive primitives

Receive primitives exist in the engine. Integrated RX handshake and UART receive programs do not. Integrated UART transmission through the shell is locally verified. Physical sign-off for the H4 working tree is pending.

## Verification

Local simulation is directed and cycle-compared. Check counts are not coverage metrics, formal proof, or exhaustive verification.

| Check | Latest local result |
| --- | --- |
| `make verify` | Pass: UART, H4 shell, engine, 4465 model/RTL clocks, assembler/model |
| Standalone CDC bench | 158 checks, 0 errors |
| Standalone load integration | 1714 checks, 0 errors; 66 strobes, 66 stores, 66 completed handshakes |
| H4 TX integration bench | 166 checks, 0 errors |
| Cocotb H4 shell regression | 8 passing tests |
| H4 directed host-interface tests | 10 passing tests, including D09 |

Details: [docs/verification.md](docs/verification.md).

## Physical implementation

The GDS images in `docs/img/` are historical renders of the fixed-function UART harden at `3177731`. They are not the current programmable-engine layout.

![Fixed-function UART floorplan from revision 3177731](docs/img/gds.png)

Revision `754b74d` later passed 8x4 GDS, precheck, gate-level simulation, and the layout viewer for the earlier pin engine. Those historical results do not cover the H4 working tree. Timing, area, and power for H4 are unverified. H4 GDS, timing closure, CDC sign-off and gate-level simulation remain pending.

## Quick start

```sh
make lint
make sim
make verify
make lint-host-cdc && make sim-host-cdc
make lint-host-load && make sim-host-load
make lint-host-tx && make sim-host-tx
python3 sw/pio_model.py --assemble sw/uart_tx.asm --divider 434
```

`make verify` runs the default UART, shell, engine, and differential benches. The host CDC, load, and TX benches are isolated targets and are not part of `make verify`.

## Roadmap

1. Add the RX handshake
2. Complete the host interface and pin-map migration
3. Extend verification
4. Physical implementation and sign-off for the finished interface

SPI and I2C programs remain planned work after the engine and host path are stable.

## Documentation

| Document | Contents |
| --- | --- |
| [docs/README.md](docs/README.md) | Documentation index |
| [docs/isa.md](docs/isa.md) | Instruction set, UART program, H4 host load and TX |
| [docs/HOST_INTERFACE_SPEC.md](docs/HOST_INTERFACE_SPEC.md) | Selected host-interface direction |
| [docs/DESIGN_DECISIONS.md](docs/DESIGN_DECISIONS.md) | Host-interface design records |
| [docs/verification.md](docs/verification.md) | Benches, commands, and evidence |
| [docs/milestones.md](docs/milestones.md) | Milestone checklist and physical history |
| [docs/uart_tx.md](docs/uart_tx.md) | Fixed-function UART transmitter |
| [docs/competition.md](docs/competition.md) | Competition constraints |
| [docs/context/](docs/context/) | 2026-12-24 architectural audit |
