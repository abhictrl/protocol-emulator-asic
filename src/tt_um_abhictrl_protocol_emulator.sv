`default_nettype none

// tt_um_abhictrl_protocol_emulator.sv
// Tiny Tapeout CMOS5L 8x4 shell around the pin state machine.
//
// Clock: 50 MHz. The UART program loads a divider of 434.
//
// While uio_in[1] (run) is low, ui_in is a write byte and a one-clock
// pulse on uio_in[0] accepts it. The stream is clk_div, then 32 instructions,
// low byte first. rst_n clears that memory.
//
// While run is high, ui_in is the byte pulled by the program and uio_in[0]
// is that byte's valid flag. uo_out[4:0] is the registered pin value.

module tt_um_abhictrl_protocol_emulator (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);

    logic       din_ready;
    logic [4:0] pins;
    logic [4:0] pindirs;

    pio_sm #(
        .LOAD_UART_IMAGE(1'b0)
    ) u_pio (
        .clk      (clk),
        .rst_n    (rst_n),
        .run      (uio_in[1]),
        .wr_stb   (uio_in[0] & ~uio_in[1]),
        .wr_data  (ui_in),
        .din      (ui_in),
        .din_valid(uio_in[0] & uio_in[1]),
        .din_ready(din_ready),
        .pins     (pins),
        .pindirs  (pindirs)
    );

    assign uo_out  = {3'b0, pins};
    assign uio_out = 8'h00;
    assign uio_oe  = {3'b0, pindirs};

    wire _unused = &{ena, din_ready, uio_in[7:2], 1'b0};

endmodule

`default_nettype wire
