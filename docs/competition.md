# Competition constraints

Organizer rules for the Jane Street protocol-emulator ASIC competition, updated from the November 9, 2026 announcement and [FAQ](https://blog.janestreet.com/protocol-emulator-asic-competition/#faq). This page records those rules. It is not a claim about simulated or hardened RTL. Status and evidence stay in [milestones.md](milestones.md).

Submissions close **18 January 2027**. The organizers aim to announce the selected designs in early February, ahead of the March 2027 CMOS5L shuttle. About four designs are planned for tapeout. Winners receive the chip mounted on the latest Tiny Tapeout ETR demo board.

## Area

The maximum area is **8x4 tiles (32 tiles)**, confirmed and final for the March 2027 CMOS5L shuttle. Tiny Tapeout does not plan floorplan, pin-position, or power-grid changes to 8x4 that would require re-hardening.

At roughly 202 µm × 155 µm per tile, 8x4 provides about **1.0 mm²** of nominal tile area, or roughly **1K logic cells per tile (~32K cells)** before clock-tree and routing overhead.

The `main` branch of [`TinyTapeout/ttihp-verilog-template`](https://github.com/TinyTapeout/ttihp-verilog-template) now targets CMOS5L directly (`pdk: ihp-sg13cmos5l`, `tiles: "8x4"` in `info.yaml`); the separate `cmos5l` branch is no longer needed.

## Pins

The Tiny Tapeout digital shell is the pin model (`tt_um_*`):

| Port | Count | Role |
| --- | --- | --- |
| `clk` | 1 | Clock |
| `rst_n` | 1 | Active-low reset |
| `ena` | 1 | Design enable (always 1 when selected) |
| `ui_in` | 8 | Dedicated inputs |
| `uo_out` | 8 | Dedicated outputs |
| `uio_in` / `uio_out` / `uio_oe` | 8 | Bidirectional pins with active-high output enable |

There are no analog pads. Analog or mixed-signal circuits inside the tile, such as a PLL, are allowed when they pass precheck. Demo-board I/O is 3.3 V.

I2C uses the bidirectional pins (`uio_out` / `uio_oe` for open-drain). Pull-ups, transceivers, level shifters, and any other off-chip parts go on a Pmod. Document whatever the design needs.

Tiny Tapeout estimates roughly **10 ns round-trip** through the pads and mux, and a **maximum output frequency around 66 MHz** (estimates only; no CMOS5L silicon has returned yet).

- [Pmods and the ETR demo board](https://tinytapeout.com/specs/pcb-etr/)
- [Pinouts](https://tinytapeout.com/specs/pinouts/)

## Clock

The competition sets no target frequency. Pick a clock that closes timing after place-and-route and meets the protocols in use. The RP2350 on the demo board generates `clk`, and Tiny Tapeout has confirmed **60 MHz is OK**.

Our Tiny Tapeout shell (`src/tt_um_abhictrl_protocol_emulator.sv`, `info.yaml`, `src/config.json`) targets **50 MHz** (`CLOCK_PERIOD = 20` ns, `CLKS_PER_BIT = 434` for 115200 baud, 64 ppm error). The standalone Milestone 1 bench (`tb/uart_tx_tb.sv`) remains at 100 MHz (`CLKS_PER_BIT = 868`, 64 ppm).

Protocol targets, with no fixed speed requirement beyond these common settings:

| Protocol | Target |
| --- | --- |
| UART | Common baud rates, including 115200 |
| SPI | Modes 0–3 |
| I2C | 100 kHz and 400 kHz |

## Reset and program load

The design uses `rst_n` to reach a known state. On an ASIC, flops do not power up at 0. On the demo board, reset comes from a button or from software. Both `uart_tx` and the Tiny Tapeout wrapper already use asynchronous active-low `rst_n`.

Deselecting the design powers it down and drops its state. The host reloads the program when the design is selected again. The microcontroller on the demo board (RP2350) is the natural host; another host is fine when the load sequence is documented.

How the program is loaded is part of the design. Milestone 2 includes that path: a host load, and a reload after reset.

[Moving from FPGA to ASIC](https://tinytapeout.com/hdl/fpga_vs_asic/)

## Protocols

Demonstrate UART, SPI, and I2C on the programmable engine. Controller role comes first. A target role, and running more than one protocol at a time, are bonuses.

The instruction set is general pin I/O (pin read and write, timed waits, branches) so a protocol the engine was not built around can still be a new program. UART transmission is the first program. SPI modes 0–3 and I2C at 100 kHz and 400 kHz are example programs after that engine simulates, and before the design is treated as submittable.

Low-speed USB and 10 Mbit Ethernet are stretch goals for after UART, SPI, I2C, and a passing 8x4 precheck + gate-level simulation. They count for more when the chip itself does the line coding, CRC, and clock recovery. Other candidate flexibility demos include JTAG, SWD, PS/2, or CAN.

## SRAM

IHP SRAM macros are allowed, including more than one, when they fit in the 8x4 tile allocation and pass the Tiny Tapeout precheck. Add a macro if the engine's memory does not fit comfortably in standard cells. Until then, keep memory in flops/latches and monitor synthesis cell counts early.

[Adding an IHP SRAM macro to a CMOS5L tile](https://kdp1965.github.io/ihp-um-janestreet-prism/ihp_sram_macro.html)

## Judging

Flexibility is the main criterion: the finished chip can be reprogrammed to support a protocol it was not designed for. The architecture does not have to be a traditional CPU (PIO-like engines, shared pipelines, eFPGA, etc. are all fine) as long as it includes the software side: an assembler or toolchain (or bitstream flow) and example programs.

Judges also look at which protocols are demonstrated, anything unique the architecture makes possible, how the design was built and verified, and the **write-up** (weighted heavily for readability and clear explanation of novel techniques or flows). There is no fixed weighting; a design with fewer protocols can still compete when the architecture and verification are strong.

AI tools are allowed. The write-up describes how they were used.

## Sign-off and submission

A public repository containing:

- RTL and tests (open-source runnable tests such as cocotb help judges run them)
- A passing GDS build and precheck from the Tiny Tapeout flow (gate-level simulation strongly recommended)
- Documentation of the architecture and the instruction set
- An assembler or toolchain, with example programs
- A verification write-up
- A note on how AI tools were used
- Notes for any Pmod or other external parts

A video or demo is optional. The repository can stay private until submission.

Use the Tiny Tapeout flow (`TinyTapeout/tt-gds-action@ttihp27a` with `pdk: ihp-sg13cmos5l`). That is how winning designs go onto the shuttle. GitHub Actions has a 6-hour limit; if a larger 8x4 run hits that limit, run the same flow locally ([local hardening](https://tinytapeout.com/guides/local-hardening/)) and submit via Tiny Tapeout's custom GDS action (still passing precheck).

The checklist below is open. Nothing on it is done yet.

| Item | Status |
| --- | --- |
| Public repository | not yet |
| Passing Tiny Tapeout 8x4 GDS precheck & GLS | not yet |
| Architecture and instruction-set doc | not yet |
| Assembler | not yet |
| UART, SPI, and I2C example programs | not yet |
| Verification write-up | not yet |
| AI-usage note | not yet |
| Pmod and external-parts notes | not yet |
