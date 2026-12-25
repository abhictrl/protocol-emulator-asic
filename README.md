# Protocol Emulator ASIC

![8x4 CMOS5L floorplan. The UART standard cells are the colored block in the top-left corner.](docs/img/gds.png)

8x4 CMOS5L floorplan, 1724 µm × 711 µm. This picture is the fixed-transmitter harden from `3177731`. The shell in this revision is the pin engine, and the GDS workflow rebuilds the layout from that netlist.

![UART standard cells inside the 8x4 floorplan.](docs/img/gds_logic.png)

The same block, enlarged. Routing stops at metal 4.

![8-N-1 frame for byte 0xA5](docs/img/frame.svg)

8-N-1 frame for byte `0xA5` on the 100 MHz transmitter. One cell in the drawing is one bit, 868 clocks.

![Start-bit handshake](docs/img/handshake.svg)

Start-bit handshake. `tx_start` is accepted in IDLE, and `tx_busy` rises with the start bit on the next clock.

Cycle-accurate 8-N-1 UART transmitter in SystemVerilog, and a pin state machine that runs the same kind of frame from a loaded program. This is Milestone 2 of a Jane Street ASIC-competition entry: a small programmable I/O engine for UART, SPI, and I2C on the IHP 130nm CMOS5L shuttle. SPI and I2C programs are not written yet.

The November 9, 2026 shuttle update made 8x4 final and put the demo-board clock in the 50–60 MHz range. The original transmitter still runs at 100 MHz in its own bench. The chip shell is the pin engine at 50 MHz. After reset the host writes a divider of 434 and the UART program, then sets `run`. `uo_out[0]` is the transmitted bit.

- Tiny Tapeout shell (`tt_um_abhictrl_protocol_emulator`): host load on `ui_in` and `uio_in[1:0]`, UART program at divider 434, 115207.4 baud (64 ppm). Protocol pins are `uio[6:2]`; a pushed receive byte appears on `uo_out`
- Standalone M1 transmitter (`uart_tx`): 100 MHz bench, 115200 baud, divider 868, 8680 clocks/frame (86.8 µs)
- Pin engine with its reset image (`pio_sm`): same UART program, checked at divider 434
- Last local run: `make verify`, 2026-12-24: 34 fixed UART frames, two shell loads plus a receive readback, 11 pin-engine frames, 4465 differential clocks and matching UART model. Pin input and host readback are simulated. The 8x4 build of this revision is not yet verified. The previous engine revision `754b74d` closed timing, precheck and gate-level simulation.

Design notes: [docs/README.md](docs/README.md). [Execution plan and milestone evidence](docs/milestones.md). Competition constraints: [docs/competition.md](docs/competition.md).

## Quick start

```sh
make lint      # Verilator -Wall on uart_tx, pio_sm and the shell
make sim       # four self-checking benches including model/RTL traces
make verify    # lint, simulation and assembler/model checks
python3 sw/pio_model.py --assemble sw/uart_tx.asm --divider 434  # 66 load bytes in hex
make docs      # render WaveDrom JSON in docs/wavedrom/ to docs/img/
```

XSIM commands are in the [Makefile](Makefile) header. The recorded local results are Verilator. Tiny Tapeout cocotb, GDS, precheck, gate-level simulation, and the layout preview run from `.github/workflows/{test,gds,docs}.yaml`. On `754b74d` those four GDS jobs passed for the previous engine revision. The pin-input revision still needs that rebuild.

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
- **Milestone 2: Reloadable I/O engine.** One 16-bit pin state machine inside `tt_um_abhictrl_protocol_emulator`. The host loads the divider and the program after `rst_n`. The UART transmit program is verified. Pin sampling, wait/in/push and host readback are simulated. Assembler and tick model: [sw/pio_model.py](sw/pio_model.py). Spec: [docs/isa.md](docs/isa.md).
- **Protocols before submission.** Example programs for UART (TX/RX), SPI modes 0–3, and I2C at 100 kHz and 400 kHz, plus a flexibility demo protocol (e.g., JTAG/SWD or PS/2). Low-speed USB and 10 Mbit Ethernet are stretch goals only after a green 8x4 precheck + GLS.
- **Milestone 3: Stronger verification.** Directed model/RTL checks run under `make sim-trace`. Remaining: assertions, constrained-random differential tests, formal checks where proved, and gate-level simulation (`gl_test`) for the finished engine.
- **Milestone 4: Final Tiny Tapeout 8x4 precheck & submission.** Clean CMOS5L 8x4 GDS, precheck, GLS, write-up, and public repo before **18 January 2027**. Local hardening + custom GDS action if GitHub Actions hits the 6-hour limit. An IHP SRAM macro stays unused unless standard-cell memory does not fit comfortably in 8x4. Not started.
