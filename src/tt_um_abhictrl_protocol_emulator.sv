`default_nettype none

// tt_um_abhictrl_protocol_emulator.sv
// Tiny Tapeout CMOS5L 8x4 shell around the pin state machine.
//
// H3B integrates the verified host_cdc and host_load_ctrl path.
// LOAD_UART_IMAGE remains disabled. TX buffering is H4. RX handshake is H5.
// Internal pio_sm pins remain five bits until H6. Only protocol pins 0-3
// are bonded. Internal pin 4 cannot drive a host handshake pin.
//
// Clock: 50 MHz. Host GPIO is asynchronous to clk.
//
// Pin contract:
//   ui_in[7:0]  bundled program-load data
//   uio[0]      asynchronous load request input, never driven
//   uio[1]      registered load acknowledge output
//   uio[5:2]    protocol pins 3:0
//   uio[6]      reserved RX valid output, driven zero
//   uio[7]      asynchronous RX acknowledge input, never driven
//   uo_out[7:0] reserved RX data, driven zero
//
// Shared rst_n_int is asynchronously asserted and synchronously released.
// After startup qualification, 66 completed load handshakes start execution.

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

    logic       rst_n_int;
    logic       req_sync;
    logic       rx_ack_sync;
    logic       host_ready;
    logic       load_wr_stb;
    logic       load_ack;
    logic       run;
    logic       din_ready;
    logic [4:0] pins;
    logic [4:0] pindirs;
    logic [7:0] isr;
    logic [7:0] rx_data;
    logic       rx_valid;
    logic       load_complete;
    logic [3:0] pin_meta;
    logic [3:0] pin_sync;
    logic [3:0] pin_pad;

    host_cdc u_cdc (
        .clk          (clk),
        .rst_n        (rst_n),
        .tx_req_async (uio_in[0]),
        .rx_ack_async (uio_in[7]),
        .rst_n_int    (rst_n_int),
        .tx_req_sync  (req_sync),
        .rx_ack_sync  (rx_ack_sync),
        .host_ready   (host_ready)
    );

    host_load_ctrl u_load (
        .clk           (clk),
        .rst_n_int     (rst_n_int),
        .host_ready    (host_ready),
        .req_sync      (req_sync),
        .load_complete (load_complete),
        .load_wr_stb   (load_wr_stb),
        .load_ack      (load_ack),
        .run           (run)
    );

    // Resolve protocol pads 0-3 on uio[5:2]. A driven pin reads back its
    // own output. A released pin reads the external level.
    assign pin_pad = (uio_oe[5:2] & uio_out[5:2]) | (~uio_oe[5:2] & uio_in[5:2]);

    always_ff @(posedge clk or negedge rst_n_int) begin
        if (!rst_n_int) begin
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
        .clk           (clk),
        .rst_n         (rst_n_int),
        .run           (run),
        .wr_stb        (load_wr_stb),
        .wr_data       (ui_in),
        .din           (8'h00),
        .din_valid     (1'b0),
        .pin_in        ({1'b0, pin_sync}),
        .rx_read       (1'b0),
        .din_ready     (din_ready),
        .pins          (pins),
        .pindirs       (pindirs),
        .isr           (isr),
        .rx_data       (rx_data),
        .rx_valid      (rx_valid),
        .load_complete (load_complete)
    );

    // RX data and RX valid stay inactive until H5. Handshake outputs are
    // registered in host_load_ctrl or tied to a constant.
    assign uo_out  = 8'h00;
    assign uio_out = {1'b0, 1'b0, pins[3:0], load_ack, 1'b0};
    // uio[1] and uio[6] are always driven. uio[0] and uio[7] are never
    // driven. Protocol enables use only pindirs[3:0]. Reset drives 8'h42.
    assign uio_oe  = {1'b0, 1'b1, pindirs[3:0], 1'b1, 1'b0};

    wire _unused = &{ena, din_ready, isr, rx_data, rx_valid, rx_ack_sync,
                     pins[4], pindirs[4], uio_in[1], uio_in[6], 1'b0};

endmodule

`default_nettype wire
