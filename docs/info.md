<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

This project is an entry for the Jane Street Protocol Emulator ASIC competition targeting the IHP 130nm CMOS5L process on an 8x4 Tiny Tapeout tile allocation.

The top-level (`tt_um_abhictrl_protocol_emulator`) is one pin state machine with an integrated program-load, TX, RX, and four-bit protocol-pin path. After reset and startup qualification, the host writes a 16-bit clock divider and 32 instructions on `ui_in` using a four-phase handshake on `uio[0]` (`load_req`) and `uio[1]` (`load_ack`). The stream is `clk_div`, then 32 instructions, low byte first. Execution starts automatically after the 66th handshake completes. Later requests use the same pins as `tx_req` and `tx_ack`. An accepted TX byte is stored in a one-byte buffer and presented to `pull`. A received byte is presented on `uo_out` with registered `rx_valid` on `uio[6]`. `rst_n` clears that memory, the TX buffer, and the RX handshake.

Protocol pins 0..3 are `uio[5:2]`. `uio[0]` and `uio[7]` stay inputs. `uio[1]` and `uio[6]` are ASIC outputs. UART transmit and the loadable UART receive program have passed RTL simulation and gate-level cocotb on the integrated shell. UART TX and UART RX are separate images. Invalid receive frames are discarded without a status flag. The loadable SPI Modes 0–3 controllers have passed local RTL cocotb; gate-level SPI simulation has not been run.

Internal `pio_sm` pins are four bits. Protocol pins 0–3 are bonded to `uio[5:2]`. Handshake pins remain isolated from the pin engine. Physical measurements for commit `d7de6f3` are in the root README. This datasheet does not claim silicon validation.

## How to test

1. Drive `clk` at 50 MHz and hold `rst_n` low. `uio_oe` is `8'h42`. `load_ack` and `rx_valid` are low. `uo_out` is zero.
2. Release `rst_n`. Hold `uio[0]` and `uio[7]` low and wait for startup qualification.
3. For each of the 66 image bytes, place the byte on `ui_in`, raise `uio[0]`, wait for `uio[1]` to rise, drop `uio[0]`, and wait for `uio[1]` to fall. The first two bytes are the divider. The rest are the program, low byte first. See [isa.md](isa.md).
4. After the 66th handshake completes, the engine starts automatically. Observe protocol activity on `uio[5:2]`.
5. After execution starts, a program that uses `pull` can accept TX bytes with the same four-phase handshake. UART frames appear on `uio[2]`. A full TX buffer withholds acknowledge until `pull` consumes the buffered byte.
6. A program that uses `push` presents the received byte on `uo_out` and raises `uio[6]`. Sample the data, raise `uio[7]`, wait for `uio[6]` to fall, then drop `uio[7]`. The host must keep servicing RX while waiting for TX acknowledge.

## External hardware

None required for protocol-pin observation. UART, I2C, and SPI adapters, including any open-drain pull-up resistors on a Pmod, remain to be documented.
