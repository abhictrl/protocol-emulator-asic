# Architecture

This page describes the implemented Tiny Tapeout shell and pin engine in the current repository. The [root README](../README.md) has a simplified diagram. The 2026-12-24 audit in [context/ARCHITECTURE.md](context/ARCHITECTURE.md) is historical and still describes the earlier pin-input shell.

`uart_tx` is a standalone fixed-function reference. The hardened top level `tt_um_abhictrl_protocol_emulator` does not instantiate it.

## Top-level data flow

```mermaid
flowchart TB
  host["External host"]
  pads["Protocol pins uio[5:2]"]

  subgraph tt ["Tiny Tapeout shell"]
    cdc["host_cdc"]
    load["host_load_ctrl"]
    tx["host_tx_ctrl"]
    rx["host_rx_ctrl"]
    sync["2-flop protocol-pin synchronizer"]

    subgraph engine ["pio_sm pin engine"]
      imem["32 x 16 instruction memory"]
      div["16-bit clock divider"]
      exec["Preview / execute / commit"]
      regs["4-bit pins and pindirs"]
      store["One-byte RX store"]
    end
  end

  host -->|"ui_in load byte"| imem
  host -->|"ui_in load byte"| div
  host -->|"ui_in TX byte"| tx
  host -->|"uio[0] load_req / tx_req"| cdc
  host -->|"uio[7] rx_ack"| cdc
  cdc -->|"rst_n_int, req_sync, host_ready"| load
  cdc -->|"rst_n_int, req_sync, host_ready"| tx
  cdc -->|"rst_n_int, rx_ack_sync, host_ready"| rx
  cdc -->|"rst_n_int"| exec
  load -->|"load_wr_stb"| imem
  load -->|"load_wr_stb"| div
  engine -->|"load_complete after 66 bytes"| load
  load -->|"run"| exec
  load -->|"run"| tx
  load -->|"run"| rx
  tx -->|"tx_accept"| load
  tx -->|"tx_data, tx_full"| exec
  exec -->|"din_consume"| tx
  exec -->|"rx_data, rx_full, rx_read_accept"| rx
  rx -->|"rx_read"| exec
  exec --> store
  store -->|"uo_out = rx_data"| host
  rx -->|"uio[6] rx_valid"| host
  load -->|"uio[1] host_ack"| host
  imem --> exec
  div --> exec
  exec --> regs
  regs --> pads
  pads --> sync
  sync -->|"pin_in"| exec
```

## Shell responsibilities

| Block | Source | Role |
| --- | --- | --- |
| `host_cdc` | [src/host_cdc.sv](../src/host_cdc.sv) | Asynchronous assert and synchronous release of internal reset; two-flop synchronizers for the shared request and `rx_ack`; startup qualification |
| `host_load_ctrl` | [src/host_load_ctrl.sv](../src/host_load_ctrl.sv) | Four-phase program load, one write strobe per accepted byte, shared registered acknowledge, automatic `run` after the 66th completed handshake |
| `host_tx_ctrl` | [src/host_tx_ctrl.sv](../src/host_tx_ctrl.sv) | One-byte TX buffer. After `run`, a later request stores `ui_in` and raises the shared acknowledge. `pull` consumes the byte through `din_consume` |
| `host_rx_ctrl` | [src/host_rx_ctrl.sv](../src/host_rx_ctrl.sv) | Four-phase presentation of the existing engine RX byte. Registered `rx_valid`, synchronized `rx_ack`, and `rx_read` until the engine accepts retirement |
| `pio_sm` | [src/pio_sm.sv](../src/pio_sm.sv) | Instruction memory, divider, preview/execute pipeline, pin registers, TX consume, and RX store |
| Pin synchronizer | [src/tt_um_abhictrl_protocol_emulator.sv](../src/tt_um_abhictrl_protocol_emulator.sv) | Resolves driven versus released protocol pads, then samples `uio[5:2]` through two flops |

`ui_in` is bundled data. During load, `load_wr_stb` writes that byte into the divider or instruction memory. During execution it is the TX payload captured by `host_tx_ctrl`. The CDC block does not synchronize the 8-bit data bus.

## Pin contract

| Pin | Direction | Role |
| --- | --- | --- |
| `ui_in[7:0]` | Input | Load byte, then TX byte |
| `uo_out[7:0]` | Output | Engine RX data |
| `uio[0]` | Input | `load_req` / `tx_req`. Never driven |
| `uio[1]` | Output | Shared registered acknowledge |
| `uio[5:2]` | Bidirectional | Protocol pins 3..0 |
| `uio[6]` | Output | Registered `rx_valid` |
| `uio[7]` | Input | `rx_ack`. Never driven |

Reset drives `uio_oe = 8'h42`. Protocol output enables follow the four-bit `pindirs` register. A driven protocol pin reads back its own output. A released pin reads the external level.

## Engine execution

The shell instantiates `pio_sm` with `LOAD_UART_IMAGE = 0`. Instruction memory is empty until the host writes 66 bytes. The programmed divider is the number of `clk` cycles in one instruction tick. Divider values of at least 2 can preview instant instructions before the tick. Divider 1 and the divider-zero fallback execute without preview.

Internal `pins`, `pindirs`, and `pin_in` are four bits. UART transmit, UART receive, and SPI Modes 0–3 are programs, not dedicated protocol hardware.

## What this page does not claim

The CDC synchronizers have no preservation attributes in the RTL comments. Dedicated CDC and asynchronous-interface timing review remain pending. Physical measurements for commit `d7de6f3` are recorded in the [root README](../README.md) and [milestones.md](milestones.md).
