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
// is that byte's valid flag. Protocol pins sit on uio[6:2]. Host pins
// uio[1:0] and uio[7] are never driven. uo_out shows the pin values until
// a push is pending, then it shows the received byte.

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
    logic [7:0] isr;
    logic [7:0] rx_data;
    logic       rx_valid;
    logic       load_complete;
    logic [4:0] pin_meta;
    logic [4:0] pin_sync;
    logic [4:0] pin_pad;

    // Resolve the pad the same way the package does: a driven pin reads
    // back its own output, a released pin reads the external level.
    assign pin_pad = uio_oe[6:2] & uio_out[6:2] | ~uio_oe[6:2] & uio_in[6:2];

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            pin_meta <= '0;
            pin_sync <= '0;
        end else begin
            pin_meta <= pin_pad;
            pin_sync <= pin_meta;
        end
    end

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
        .pin_in   (pin_sync),
        .rx_read  (uio_in[7] & uio_in[1]),
        .din_ready(din_ready),
        .pins     (pins),
        .pindirs  (pindirs),
        .isr      (isr),
        .rx_data  (rx_data),
        .rx_valid (rx_valid),
        .load_complete(load_complete)
    );

    assign uo_out  = rx_valid ? rx_data : {3'b0, pins};
    assign uio_out = {1'b0, pins, 2'b00};
    assign uio_oe  = {1'b0, pindirs, 2'b00};

    wire _unused = &{ena, din_ready, isr, load_complete, uio_in[7], 1'b0};

endmodule

`default_nettype wire
