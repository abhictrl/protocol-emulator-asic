# Documentation

Design notes, diagrams, and verification evidence for the protocol emulator. The [root README](../README.md) is the short public summary. These pages describe the current working tree unless a page is marked as a historical audit.

## Index

| Document | What it covers |
| --- | --- |
| [isa.md](isa.md) | Pin-engine instruction set, UART program, and H6 shell load, TX, RX and four-bit pins |
| [HOST_INTERFACE_SPEC.md](HOST_INTERFACE_SPEC.md) | Selected host-interface direction. H6 implements the load path, TX buffering, RX handshake and four-bit pins. |
| [DESIGN_DECISIONS.md](DESIGN_DECISIONS.md) | Host-interface design records and selected direction |
| [verification.md](verification.md) | Benches, commands, and latest local evidence |
| [milestones.md](milestones.md) | Milestone checklist, physical history, and host-interface roadmap |
| [uart_tx.md](uart_tx.md) | Milestone 1 fixed-function transmitter |
| [uart_rx.md](uart_rx.md) | Loadable UART 8-N-1 receive program |
| [competition.md](competition.md) | Organizer rules. Not a claim about the RTL. |
| [info.md](info.md) | Tiny Tapeout datasheet text for the current shell |
| [context/](context/) | Architectural audit dated 2026-12-24. Historical evidence, not the current status page. |

## Current implementation versus the audit

The [context audit](context/PROJECT_STATUS.md) records the repository as it stood on 2026-12-24, including the pin-input engine and the then-current shell. Later work added `host_cdc`, `host_load_ctrl`, `host_tx_ctrl`, and `host_rx_ctrl` and integrated them into the Tiny Tapeout shell for H5 program loading, TX buffering, and the RX handshake. H6 then narrowed the internal pin datapath to four bits. The audit pages are preserved with their original date.

## Diagrams

- **Mermaid** in the markdown files for architecture, state machines, and flows. GitHub renders these directly.
- **WaveDrom** timing sources live in [wavedrom/](wavedrom/). `make docs` writes SVG into [img/](img/). The UART frame and handshake figures belong to [uart_tx.md](uart_tx.md).
- **GDS renders** [img/gds.png](img/gds.png) and [img/gds_logic.png](img/gds_logic.png) come from the Tiny Tapeout `gds_render` artifact for commit `3177731`, the fixed-function UART harden. They are historical. `make docs` does not regenerate them.

Do not hand-edit the SVG files. The next `make docs` overwrites them.

## Verify first, then update the docs

A behavior claim is allowed only after the implementing code has passed:

```sh
make verify
make sim-host-cdc
make sim-host-load
make sim-host-tx
make sim-host-rx
```

H6 shell loading, TX, RX, and four-bit pins are also checked by the default cocotb regression and by `(cd test/host_interface && make)`.

If a command fails, leave the docs unchanged and report the failure. Work that has not been simulated is labeled **not yet verified**. Physical results are recorded by RTL revision. The current H6 working tree has no new GDS, precheck, or gate-level result.
