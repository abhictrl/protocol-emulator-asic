# Protocol Emulator ASIC

![8x4 CMOS5L floorplan. The UART standard cells are the colored block in the top-left corner.](docs/img/gds.png)

8x4 CMOS5L floorplan, 1724 µm × 711 µm, from the GDS that passed precheck on `3177731`. The colored block in the top-left is the UART. The rest of the tile is the power grid, left open for the programmable engine.

![UART standard cells inside the 8x4 floorplan.](docs/img/gds_logic.png)

The same block, enlarged. Routing stops at metal 4.

![8-N-1 frame for byte 0xA5](docs/img/frame.svg)

8-N-1 frame for byte `0xA5` on the 100 MHz transmitter. One cell in the drawing is one bit, 868 clocks.

![Start-bit handshake](docs/img/handshake.svg)

Start-bit handshake. `tx_start` is accepted in IDLE, and `tx_busy` rises with the start bit on the next clock.

Cycle-accurate 8-N-1 UART transmitter in SystemVerilog, wrapped in a Tiny Tapeout 8x4 pin shell. This is the bring-up stage of a Jane Street ASIC-competition entry: a small programmable I/O engine for UART, SPI, and I2C on the IHP 130nm CMOS5L shuttle. The fixed-function transmitter and its pin shell are implemented. The programmable engine is not started.

The November 9, 2026 shuttle update made 8x4 final and put the demo-board clock in the 50–60 MHz range. The original transmitter is unchanged and still runs at 100 MHz in its own bench. The chip shell uses that same transmitter at 50 MHz.

- Tiny Tapeout shell (`tt_um_abhictrl_protocol_emulator`): 50 MHz (`CLOCK_PERIOD = 20` ns), 115200 baud, divider 434, actual 115207.4 Hz (0.0064%, 64 ppm), registered `tx`/`tx_busy` outputs, 4340 clocks/frame (86.8 µs)
- Standalone M1 transmitter (`uart_tx`): 100 MHz bench, 115200 baud, divider 868, 8680 clocks/frame (86.8 µs)
- Last local run: `make verify`, 2026-11-30: `uart_tx_tb` 34 frames / 0 errors; `tt_um_tb` 22 frames / 0 errors; Verilator 5.052 `-Wall` clean
- Hardening on `3177731`: GDS, precheck, gate-level test, and the layout preview all passed

Design notes: [docs/README.md](docs/README.md). Milestone evidence: [docs/milestones.md](docs/milestones.md). Competition constraints: [docs/competition.md](docs/competition.md).

## Quick start

```sh
make lint      # Verilator -Wall on uart_tx and tt_um_abhictrl_protocol_emulator
make sim       # build and run both self-checking testbenches
make verify    # lint, then sim
make docs      # render WaveDrom JSON in docs/wavedrom/ to docs/img/
```

XSIM commands are in the [Makefile](Makefile) header. The recorded local results are Verilator. Tiny Tapeout cocotb, GDS, precheck, gate-level simulation, and the layout preview run from `.github/workflows/{test,gds,docs}.yaml`. On `3177731` those four GDS jobs passed, and `verify` passed.

## Roadmap

Each step is verified before the next one adds architecture. With 8x4 tiles confirmed on `ttihp-verilog-template`'s `main` branch, Tiny Tapeout flow bring-up runs early so Milestone 2 and protocols harden continuously against the final 8x4 CMOS5L flow. Rules are in [docs/competition.md](docs/competition.md).

```mermaid
flowchart LR
    m1[M1 UART TX + TT 8x4 shell] --> m2[M2 reloadable I/O engine]
    m2 --> proto[UART / SPI / I2C programs]
    proto --> m3[M3 assertions, random tests, GLS]
    m3 --> m4[M4 final 8x4 precheck & submit]
```

- **Milestone 1 + Tiny Tapeout 8x4 bring-up:** Fixed-function 8-N-1 UART transmitter ([src/uart_tx.sv](src/uart_tx.sv)) + 50 MHz Tiny Tapeout shell ([src/tt_um_abhictrl_protocol_emulator.sv](src/tt_um_abhictrl_protocol_emulator.sv)). Verilator benches pass. The 8x4 CMOS5L GDS, precheck, gate-level test, and layout preview passed on `3177731`. Spec: [docs/uart_tx.md](docs/uart_tx.md).
- **Milestone 2: Reloadable I/O engine.** General-purpose programmable pin I/O engine inside `tt_um_abhictrl_protocol_emulator` (50–60 MHz, 8x4 tile budget), a documented host load/reload path after `rst_n`, an assembler + reference model, and a UART transmit program. Not started.
- **Protocols before submission.** Example programs for UART (TX/RX), SPI modes 0–3, and I2C at 100 kHz and 400 kHz, plus a flexibility demo protocol (e.g., JTAG/SWD or PS/2). Low-speed USB and 10 Mbit Ethernet are stretch goals only after a green 8x4 precheck + GLS.
- **Milestone 3: Stronger verification.** SystemVerilog assertions, constrained-random differential tests against the reference model, formal checks where proved, and gate-level simulation (`gl_test`). Not started.
- **Milestone 4: Final Tiny Tapeout 8x4 precheck & submission.** Clean CMOS5L 8x4 GDS, precheck, GLS, write-up, and public repo before **18 January 2027**. Local hardening + custom GDS action if GitHub Actions hits the 6-hour limit. An IHP SRAM macro stays unused unless standard-cell memory does not fit comfortably in 8x4. Not started.
