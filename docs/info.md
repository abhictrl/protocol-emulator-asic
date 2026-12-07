<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

This project is an entry for the Jane Street Protocol Emulator ASIC competition targeting the IHP 130nm CMOS5L process on an 8x4 Tiny Tapeout tile allocation.

The top-level (`tt_um_abhictrl_protocol_emulator`) is one pin state machine. After reset the host writes a 16-bit clock divider and 32 instructions on `ui_in`, strobing `uio_in[0]` once per byte while `uio_in[1]` (`run`) is low. Raising `run` starts the program. The UART transmit program uses divider 434, so each instruction tick is one bit at 50 MHz (115207.4 baud, 64 ppm). `uo_out[0]` is the transmitted bit. `rst_n` clears the program, and the host loads it again.

## How to test

1. Drive `clk` at 50 MHz and hold `rst_n` low. `uo_out[0]` idles high.
2. Release `rst_n`. Keep `uio_in[1]` low.
3. Write 66 bytes on `ui_in`, pulsing `uio_in[0]` for one clock each. The first two bytes are `0xB2`, `0x01` (divider 434). The rest are the UART program, low byte first. See [isa.md](isa.md).
4. Set `uio_in[1]` high. Place a byte on `ui_in` and set `uio_in[0]` high until `uo_out[0]` falls.
5. The frame is start `0`, eight data bits LSB first, stop `1`. Each bit lasts 434 clocks. The line returns high after the stop bit.

## External hardware

None required for the Milestone 1 UART transmitter bring-up. A 3.3 V USB-UART adapter can monitor `uo_out[0]` at 115200 8-N-1. Future milestones targeting I2C will document external open-drain pull-up resistors on a Pmod.
