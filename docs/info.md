<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

This project is an entry for the Jane Street Protocol Emulator ASIC competition targeting the IHP 130nm CMOS5L process on an 8x4 Tiny Tapeout tile allocation.

The current top-level (`tt_um_abhictrl_protocol_emulator`) is the Milestone 1 Tiny Tapeout bring-up shell: a fixed-function 8-N-1 UART transmitter (`uart_tx`) running at 50 MHz (`CLKS_PER_BIT = 434`, 115207.4 baud, 64 ppm error) with registered `tx` and `tx_busy` pin outputs. It establishes the end-to-end CMOS5L 8x4 hardening, precheck, and gate-level simulation pipeline ahead of Milestone 2 (the reloadable programmable I/O engine for UART, SPI, and I2C).

## How to test

1. Drive `clk` at 50 MHz and hold `rst_n` low to reset the transmitter (`uo_out[0]` idles high, `uo_out[1]` idles low).
2. Release `rst_n` high.
3. Place a byte on `ui_in[7:0]` and pulse `uio_in[0]` high for one clock cycle while `uo_out[1]` (`tx_busy`) is low.
4. Observe the 10-bit 8-N-1 UART frame (start bit `0`, LSB-first `d0..d7`, stop bit `1`, 434 clocks per bit) on `uo_out[0]` (`tx`), starting one clock after the start pulse due to the output register, while `uo_out[1]` stays high for all 4340 frame clocks.

## External hardware

None required for the Milestone 1 UART transmitter bring-up. A 3.3 V USB-UART adapter can monitor `uo_out[0]` at 115200 8-N-1. Future milestones targeting I2C will document external open-drain pull-up resistors on a Pmod.
