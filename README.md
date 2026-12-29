# Protocol Emulator ASIC

A programmable pin-engine ASIC for serial protocol emulation. One hardware engine executes a loaded 16-bit instruction program, drives or samples four protocol pins, and exchanges bytes with a host through an asynchronous four-phase interface. UART transmit, UART receive, SPI Modes 0–3, a single-byte I2C write controller, and a PS/2 device-to-host receiver run as separate programs on the same unchanged hardware.

This repository is a Jane Street ASIC competition entry targeting Tiny Tapeout IHP SG13CMOS5L, 8x4 tiles, and a 50 MHz clock.

## Implementation highlights

- Custom programmable pin engine with a 16-bit instruction set
- 32-word reloadable instruction memory and a 16-bit clock divider
- Four programmable protocol pins on `uio[5:2]`
- Asynchronous four-phase host interface for program load, TX bytes, and RX bytes
- Python assembler and cycle-level reference model
- UART 8-N-1 transmit and receive as separate loadable programs
- SPI Modes 0–3 controller programs as loadable images
- Single-byte I2C write controller at 100 kHz and 400 kHz as a loadable image
- PS/2 device-to-host receiver as a loadable image
- RTL-to-GDS implementation of commit [`d7de6f3`](https://github.com/abhictrl/protocol-emulator-asic/commit/d7de6f34cf7723a827993e2518d12804e41f8536)

A host loads a 66-byte image: two divider bytes, then 32 little-endian instructions. Execution starts after the 66th completed handshake. Later host bytes enter a one-byte TX buffer. Received bytes leave through a four-phase RX handshake. The I2C program is a controller-role, single-byte write. Reads, repeated START, and physical I2C validation are not claimed. The PS/2 program receives device-to-host frames only. Host-to-device commands and physical PS/2 validation are not claimed.

## Current physical layout

These figures are Tiny Tapeout `gds_render` output from [GitHub Actions run 52067725208](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/52067725208) for commit `d7de6f3`. The active logic occupies the upper-left region of the 8x4 floorplan. The remaining area is unused fill. No functional-block labels are drawn on the layout.

![Programmable pin-engine layout, commit d7de6f3](docs/img/gds_d7de6f3_8x4_full.png)

![Active logic region of the programmable pin-engine layout, commit d7de6f3](docs/img/gds_d7de6f3_8x4_logic.png)

Historical fixed-function UART renders from commit `3177731` remain in [`docs/img/gds.png`](docs/img/gds.png) and [`docs/img/gds_logic.png`](docs/img/gds_logic.png).

## Architecture

The Tiny Tapeout shell contains the pin engine, shared reset and CDC, and the load, TX, and RX controllers. `uart_tx` is a separate fixed-function reference and is not instantiated by the shell. A detailed diagram of the implemented data flow is in [docs/architecture.md](docs/architecture.md).

```mermaid
flowchart LR
  host["External host"]

  subgraph chip ["tt_um_abhictrl_protocol_emulator"]
    cdc["Reset and CDC"]
    load["Program load"]
    tx["One-byte TX buffer"]
    rx["RX handshake"]
    subgraph engine ["Pin engine"]
      mem["32 x 16 instruction memory"]
      div["Clock divider"]
      exec["Instruction execution"]
    end
    pins["Protocol pins 0-3"]
    sync["Pin synchronizer"]
  end

  host -->|"ui_in load bytes"| mem
  host -->|"ui_in load bytes"| div
  host -->|"ui_in TX bytes"| tx
  host <-->|"four-phase control"| cdc
  cdc --> load
  cdc --> tx
  cdc --> rx
  load -->|"write strobe"| mem
  load -->|"write strobe"| div
  load -->|"run"| exec
  tx -->|"pull data"| exec
  mem --> exec
  div --> exec
  exec --> pins
  pins --> sync
  sync --> exec
  exec -->|"push byte"| rx
  rx -->|"uo_out and rx_valid"| host
  pins <-->|"protocol wires"| host
```

Protocol pins 0–3 occupy `uio[5:2]`. Handshake pins stay isolated from the pin engine. Host GPIO is asynchronous to `clk`. The shell synchronizes `load_req`/`tx_req`, `rx_ack`, and the four protocol-pin inputs.

## Programmability and instruction set

Each instruction is 16 bits. The engine has a program counter, an 8-bit scratch register, an output shift register, an input shift register, pin values, and pin output enables.

| Opcode | Role |
| --- | --- |
| `jmp` | Unconditional jump, `x==0`, `x--`, or `jmp pin` |
| `set` | Write pins, pin directions, scratch `x`, one pin, or one direction |
| `out` | Shift one bit from the output shift register onto pin 0 |
| `pull` | Load a host TX byte, or stall until one is available |
| `in` | Sample one protocol pin into the input shift register |
| `push` | Publish the input shift register, or stall until the host retires the previous byte |
| `wait` | Stall until a selected pin matches the requested level |

A programmed divider sets the number of 50 MHz clocks in one instruction tick. Scheduling instructions can hold their result for additional ticks. The assembler rejects out-of-range pin indexes, masks, addresses, and oversized programs. Details: [docs/isa.md](docs/isa.md).

```sh
python3 sw/pio_model.py --assemble sw/uart_tx.asm --divider 434
python3 sw/pio_model.py --assemble sw/uart_rx.asm --divider 14
python3 sw/spi_mode0.py --sclk 2500000
python3 sw/spi.py --mode 1 --sclk 2500000
python3 sw/i2c.py --scl 100000
python3 sw/ps2.py
```

## Protocol demonstrations

UART transmit, UART receive, SPI Modes 0–3, the single-byte I2C write controller, and the PS/2 device-to-host receiver are separate programs. Reloading another program requires reset. There is no dedicated UART, SPI, I2C, or PS/2 block in the hardened shell.

| Program | Pin use | Divider examples | Status |
| --- | --- | --- | --- |
| [sw/uart_tx.asm](sw/uart_tx.asm) | Pin 0 driven as UART TX | 434 for 115200 baud at 50 MHz | RTL, local cocotb, and gate-level cocotb |
| [sw/uart_rx.asm](sw/uart_rx.asm) | Pin 0 sampled as UART RX | 14, 28, and 168 for 115200, 57600, and 9600 baud | RTL, local cocotb, and gate-level cocotb |
| [sw/spi_mode0.asm](sw/spi_mode0.asm) | MOSI, SCLK, CS# driven; MISO sampled | Divider 2 for 2.5 MHz and 1.25 MHz | RTL model and local cocotb |
| [sw/spi.py](sw/spi.py) | SPI Modes 0–3 images | Divider 2 for 2.5 MHz and 1.25 MHz | RTL model and local cocotb |
| [sw/i2c.py](sw/i2c.py) | Single-byte I2C write | Divider 10 for 100 kHz, divider 5 for 400 kHz | RTL model and local cocotb |
| [sw/ps2.py](sw/ps2.py) | PS/2 device-to-host receive | Divider 250 | RTL model and local cocotb |

Invalid receive frames are discarded. There is no framing-error status bit. The receive program uses single-point sampling and a one-byte host-visible store. Details: [docs/uart_tx.md](docs/uart_tx.md) for the fixed-function reference, [docs/uart_rx.md](docs/uart_rx.md) for the loadable receiver, [docs/spi.md](docs/spi.md) for the SPI controller programs, [docs/i2c.md](docs/i2c.md) for the I2C write controller, and [docs/ps2.md](docs/ps2.md) for the PS/2 device-to-host receiver.

The waveform below is drawn from gate-level `uio_out[2]` samples in the same Actions run. Mid-bit samples decode start, data `0x5A` LSB first, and stop. One bit is 434 clocks at 50 MHz.

![Gate-level UART transmit frame for byte 0x5A](docs/img/uart_tx_gls_d7de6f3.svg)

## Hardware specifications

| Item | Value |
| --- | --- |
| Process / shuttle | IHP SG13CMOS5L, Tiny Tapeout |
| Tile allocation | 8x4 |
| Target clock | 50 MHz |
| Instruction width | 16 bits |
| Instruction memory | 32 words, flop-based |
| Load image | 66 bytes: 16-bit divider, then 32 little-endian instructions |
| Protocol pins | 4 (`uio[5:2]`) |
| TX buffer | 1 byte |
| RX buffer | 1 byte, existing engine store |
| Host interface | Asynchronous four-phase load, TX, and RX |
| Clock domains | One internal clock |

Pin roles after reset: `ui_in[7:0]` carries load or TX data, `uio[0]` is the request input, `uio[1]` is the shared acknowledge, `uio[6]` is RX valid, `uio[7]` is RX acknowledge, and `uo_out[7:0]` is the received byte. Reset drives `uio_oe = 8'h42`.

## Verification methodology

Verification is directed simulation plus a cycle-level comparison against the Python model. Check counts are not coverage metrics, formal proof, or exhaustive verification.

| Check | Result |
| --- | --- |
| Local `make verify` | UART, shell, engine, pin, and differential benches recorded in [docs/verification.md](docs/verification.md) |
| Local cocotb RTL | 48 shell tests, including UART RX U01–U10, SPI Modes 0–3, I2C I01–I09, and PS/2 P01–P16 |
| Directed host-interface tests | 18 tests covering load, TX, RX, and reset cases |
| Gate-level cocotb, run 52067725208 | 19/19 tests passed |

The gate-level regression uses the same cocotb suite as RTL CI, including UART transmit frames and UART receive cases U01–U10. That historical gate-level run did not include SPI, I2C, or PS/2. Local Icarus and Yosys runs were not repeated in this documentation refresh. Dedicated CDC and asynchronous-interface timing review remain pending.

## Physical implementation and measured results

Commit [`d7de6f34cf7723a827993e2518d12804e41f8536`](https://github.com/abhictrl/protocol-emulator-asic/commit/d7de6f34cf7723a827993e2518d12804e41f8536) completed the Tiny Tapeout 8x4 flow in [GitHub Actions run 52067725208](https://github.com/abhictrl/protocol-emulator-asic/actions/runs/52067725208). Jobs `gds`, `precheck`, `gl_test`, and `viewer` passed. The downloaded artifacts identify the same commit and workflow URL.

| Item | Measured result |
| --- | --- |
| Target clock | 50 MHz (`create_clock` period 20 ns) |
| Worst setup slack | +0.5951 ns |
| Worst hold slack | +0.1844 ns |
| Setup and hold violations | 0 |
| Standard cells | 6,523 |
| Standard-cell area | 103,265 µm² |
| Utilization | 8.547% |
| Core area | 1,208,170 µm² |
| Die area | 1,225,260 µm² (1724.16 µm × 710.64 µm) |
| Magic DRC, LVS, antenna | Pass |
| Tiny Tapeout precheck | Pass |
| Gate-level cocotb | 19/19 passed |

Standard-cell area is the placed logic area. Core area and die area are the floorplan areas and are much larger because utilization is 8.547%. These figures are not interchangeable.

Remaining limitations from the same reports:

- Two max-fanout violations remain: `clkbuf_0_clk/X` has fanout 16 against a limit of 8, and `fanout292/X` has fanout 9 against a limit of 8.
- Dedicated CDC and asynchronous host-interface timing review is still pending.
- There is no silicon validation.
- No measured power is claimed.

This record is an RTL-to-GDS implementation result. It is not a tapeout submission, fabrication result, complete physical sign-off, or silicon-proven operation.

Earlier physical history is preserved by revision: the fixed-function UART harden at `3177731`, and the earlier pin-engine harden at `754b74d`. Those results do not replace the `d7de6f3` measurements above.

## Quick start

```sh
make lint
make sim
make verify
make lint-host-cdc && make sim-host-cdc
make lint-host-load && make sim-host-load
make lint-host-tx && make sim-host-tx
make lint-host-rx && make sim-host-rx
python3 sw/pio_model.py --assemble sw/uart_tx.asm --divider 434
python3 sw/pio_model.py --assemble sw/uart_rx.asm --divider 14
python3 sw/spi_mode0.py --sclk 2500000
python3 sw/spi.py --mode 1 --sclk 2500000
python3 sw/i2c.py --scl 100000
python3 sw/i2c.py --scl 400000
python3 sw/ps2.py
```

`make verify` runs the default UART, shell, engine, pin, differential, and assembler/model checks. The host CDC, load, TX, and RX benches are isolated targets.

Cocotb, with Icarus Verilog and `test/requirements.txt` installed:

```sh
(cd test && make)
```

The assembler prints 66 hex bytes. Drive those byte values, not the ASCII characters.

## Remaining roadmap

1. Extended verification, including assertions and broader random testing
2. Max-fanout cleanup
3. Dedicated CDC and asynchronous-interface timing review
4. Submission packaging, including Pmod notes and the owner’s AI-usage disclosure

The four-bit protocol-pin datapath is implemented. Complete physical sign-off, fabrication, and silicon validation remain outside the current evidence.

## Documentation

| Document | Contents |
| --- | --- |
| [docs/README.md](docs/README.md) | Documentation index |
| [docs/architecture.md](docs/architecture.md) | Implemented architecture and data flow |
| [docs/isa.md](docs/isa.md) | Instruction set, assembler, and host load contract |
| [docs/HOST_INTERFACE_SPEC.md](docs/HOST_INTERFACE_SPEC.md) | Host-interface specification |
| [docs/DESIGN_DECISIONS.md](docs/DESIGN_DECISIONS.md) | Host-interface design records |
| [docs/verification.md](docs/verification.md) | Benches, commands, and evidence |
| [docs/milestones.md](docs/milestones.md) | Milestone checklist and physical history |
| [docs/uart_tx.md](docs/uart_tx.md) | Fixed-function UART transmitter reference |
| [docs/uart_rx.md](docs/uart_rx.md) | Loadable UART receive program |
| [docs/spi.md](docs/spi.md) | Loadable SPI controller programs for Modes 0–3 |
| [docs/spi_mode0.md](docs/spi_mode0.md) | Loadable SPI Mode 0 controller program |
| [docs/i2c.md](docs/i2c.md) | Loadable I2C write controller |
| [docs/ps2.md](docs/ps2.md) | Loadable PS/2 device-to-host receiver |
| [docs/competition.md](docs/competition.md) | Competition constraints |
| [docs/info.md](docs/info.md) | Tiny Tapeout datasheet text |
| [docs/context/](docs/context/) | 2026-12-24 architectural audit; historical, not the current status page |
