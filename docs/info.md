<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

This project is an entry for the Jane Street Protocol Emulator ASIC competition targeting the IHP 130nm CMOS5L process on an 8x4 Tiny Tapeout tile allocation.

The top-level (`tt_um_abhictrl_protocol_emulator`) is one pin state machine with an integrated H3B program-load path. After reset and startup qualification, the host writes a 16-bit clock divider and 32 instructions on `ui_in` using a four-phase handshake on `uio[0]` (`load_req`) and `uio[1]` (`load_ack`). The stream is `clk_div`, then 32 instructions, low byte first. Execution starts automatically after the 66th handshake completes. `rst_n` clears that memory.

Protocol pins 0..3 are `uio[5:2]`. `uio[0]` and `uio[7]` stay inputs. `uio[1]` and `uio[6]` are ASIC outputs. During this H3B transition, `uo_out[7:0]` and `uio[6]` remain reserved and driven zero. Runtime TX buffering and the RX handshake are not implemented in the shell. UART transmit remains available on the standalone engine benches.

Internal `pio_sm` pins remain five bits until a later pin-width migration. Only pins 0–3 are bonded. Internal pin 4 cannot drive a handshake pin.

## How to test

1. Drive `clk` at 50 MHz and hold `rst_n` low. `uio_oe` is `8'h42`. `load_ack` and reserved `rx_valid` are low. `uo_out` is zero.
2. Release `rst_n`. Hold `uio[0]` and `uio[7]` low and wait for startup qualification.
3. For each of the 66 image bytes, place the byte on `ui_in`, raise `uio[0]`, wait for `uio[1]` to rise, drop `uio[0]`, and wait for `uio[1]` to fall. The first two bytes are the divider. The rest are the program, low byte first. See [isa.md](isa.md).
4. After the 66th handshake completes, the engine starts automatically. Observe protocol activity on `uio[5:2]`.
5. A program that does not need runtime TX data can drive and sample the bonded protocol pins. UART frame checks on the shell require the later TX buffer.

## External hardware

None required for H3B pin observation. Future UART, I2C, and SPI programs will document adapters and any open-drain pull-up resistors on a Pmod.
