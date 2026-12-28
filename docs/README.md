# Documentation

Design notes, diagrams, and verification evidence for the protocol emulator. The [root README](../README.md) is the short public summary. These pages describe the current repository unless a page is marked as a historical audit.

## Index

| Document | What it covers |
| --- | --- |
| [architecture.md](architecture.md) | Implemented shell, pin engine, and data flow |
| [isa.md](isa.md) | Pin-engine instruction set, UART transmit program, and host load, TX, RX, and four-bit pins |
| [HOST_INTERFACE_SPEC.md](HOST_INTERFACE_SPEC.md) | Host-interface specification. The current shell implements the load path, TX buffering, RX handshake, and four-bit pins. |
| [DESIGN_DECISIONS.md](DESIGN_DECISIONS.md) | Host-interface design records and selected direction |
| [verification.md](verification.md) | Benches, commands, and latest evidence |
| [milestones.md](milestones.md) | Milestone checklist, physical history, and remaining work |
| [uart_tx.md](uart_tx.md) | Milestone 1 fixed-function transmitter |
| [uart_rx.md](uart_rx.md) | Loadable UART 8-N-1 receive program |
| [spi.md](spi.md) | Loadable SPI controller programs for Modes 0–3 |
| [spi_mode0.md](spi_mode0.md) | Loadable SPI Mode 0 controller program |
| [competition.md](competition.md) | Organizer rules. Not a claim about the RTL. |
| [info.md](info.md) | Tiny Tapeout datasheet text for the current shell |
| [context/](context/) | Architectural audit dated 2026-12-24. Historical evidence, not the current status page. |

## Current implementation versus the audit

The [context audit](context/PROJECT_STATUS.md) records the repository as it stood on 2026-12-24, including the pin-input engine and the then-current shell. Later work added `host_cdc`, `host_load_ctrl`, `host_tx_ctrl`, and `host_rx_ctrl`, integrated them into the Tiny Tapeout shell, narrowed the internal pin datapath to four bits, and added the loadable UART receive program. Commit `d7de6f3` then completed 8x4 GDS, precheck, and gate-level simulation of that UART-capable hardware. The loadable SPI Mode 0 controller program was implemented afterwards on the same unchanged hardware. SPI Modes 1–3 were then added as software programs on that same engine. The audit pages are preserved with their original date and need a separate refresh.

## Diagrams

- **Mermaid** in the markdown files for architecture, state machines, and flows. GitHub renders these directly. The current implementation diagram is in [architecture.md](architecture.md).
- **WaveDrom** timing sources live in [wavedrom/](wavedrom/). `make docs` writes SVG into [img/](img/). The UART frame and handshake figures belong to [uart_tx.md](uart_tx.md).
- **Current GDS renders** [img/gds_d7de6f3_8x4_full.png](img/gds_d7de6f3_8x4_full.png) and [img/gds_d7de6f3_8x4_logic.png](img/gds_d7de6f3_8x4_logic.png) come from the Tiny Tapeout `gds_render` artifact for commit `d7de6f3`, GitHub Actions run 52067725208.
- **Historical GDS renders** [img/gds.png](img/gds.png) and [img/gds_logic.png](img/gds_logic.png) come from commit `3177731`, the fixed-function UART harden.
- **Gate-level UART waveform** [img/uart_tx_gls_d7de6f3.svg](img/uart_tx_gls_d7de6f3.svg) is drawn from `uio_out[2]` samples in the `d7de6f3` gate-level dump.

Do not hand-edit the WaveDrom SVG files. The next `make docs` overwrites them.

## Verify first, then update the docs

A behavior claim is allowed only after the implementing code has passed:

```sh
make verify
make sim-host-cdc
make sim-host-load
make sim-host-tx
make sim-host-rx
```

Shell loading, TX, RX, four-bit pins, and UART receive are also checked by the default cocotb regression and by `(cd test/host_interface && make)`.

If a command fails, leave the docs unchanged and report the failure. Work that has not been simulated is labeled **not yet verified**. Physical results are recorded by RTL revision. Commit `d7de6f3` has a passing 8x4 GDS, precheck, and gate-level result in [GitHub Actions run 52067725208](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/52067725208). Dedicated CDC review, max-fanout cleanup, and silicon validation remain open.
