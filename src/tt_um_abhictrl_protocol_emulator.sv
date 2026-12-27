`default_nettype none

// tt_um_abhictrl_protocol_emulator.sv
// Tiny Tapeout CMOS5L 8x4 shell around the pin state machine.
//
// H5 integrates the four-phase RX handshake on top of the H4 load and TX
// path. LOAD_UART_IMAGE remains disabled. Internal pio_sm pins remain five
// bits until H6. Only protocol pins 0-3 are bonded. Internal pin 4 cannot
// drive a host handshake pin.
//
// Clock: 50 MHz. Host GPIO is asynchronous to clk.
//
// Pin contract:
//   ui_in[7:0]  bundled program-load or TX data
//   uio[0]      asynchronous load/TX request input, never driven
//   uio[1]      registered shared load/TX acknowledge output
//   uio[5:2]    protocol pins 3:0
//   uio[6]      registered RX valid output
//   uio[7]      asynchronous RX acknowledge input, never driven
//   uo_out[7:0] registered engine RX data
//
// Shared rst_n_int is asynchronously asserted and synchronously released.
// After startup qualification, 66 completed load handshakes start execution.
// Later requests are TX transactions into the one-byte buffer. RX uses the
// existing engine byte store and synchronized rx_ack.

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
    logic       host_ack;
    logic       run;
    logic       tx_accept;
    logic [7:0] tx_data;
    logic       tx_full;
    logic       din_ready;
    logic       din_consume;
    logic [4:0] pins;
    logic [4:0] pindirs;
    logic [7:0] isr;
    logic [7:0] rx_data;
    logic       rx_full;
    logic       rx_read;
    logic       rx_read_accept;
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
        .tx_accept     (tx_accept),
        .load_wr_stb   (load_wr_stb),
        .host_ack      (host_ack),
        .run           (run)
    );

    host_tx_ctrl u_tx (
        .clk        (clk),
        .rst_n_int  (rst_n_int),
        .host_ready (host_ready),
        .run        (run),
        .req_sync   (req_sync),
        .host_ack   (host_ack),
        .ui_in      (ui_in),
        .din_consume(din_consume),
        .tx_accept  (tx_accept),
        .tx_data    (tx_data),
        .tx_full    (tx_full)
    );

    host_rx_ctrl u_rx (
        .clk            (clk),
        .rst_n_int      (rst_n_int),
        .host_ready     (host_ready),
        .run            (run),
        .rx_full        (rx_full),
        .rx_ack_sync    (rx_ack_sync),
        .rx_read_accept (rx_read_accept),
        .rx_valid       (rx_valid),
        .rx_read        (rx_read)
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
        .clk            (clk),
        .rst_n          (rst_n_int),
        .run            (run),
        .wr_stb         (load_wr_stb),
        .wr_data        (ui_in),
        .din            (tx_data),
        .din_valid      (tx_full),
        .pin_in         ({1'b0, pin_sync}),
        .rx_read        (rx_read),
        .din_ready      (din_ready),
        .din_consume    (din_consume),
        .pins           (pins),
        .pindirs        (pindirs),
        .isr            (isr),
        .rx_data        (rx_data),
        .rx_valid       (rx_full),
        .rx_read_accept (rx_read_accept),
        .load_complete  (load_complete)
    );

    // Engine RX data is driven directly. External rx_valid is the
    // registered handshake output. The shared acknowledge remains the
    // registered host_ack output.
    assign uo_out  = rx_data;
    assign uio_out = {1'b0, rx_valid, pins[3:0], host_ack, 1'b0};
    // uio[1] and uio[6] are always driven. uio[0] and uio[7] are never
    // driven. Protocol enables use only pindirs[3:0]. Reset drives 8'h42.
    assign uio_oe  = {1'b0, 1'b1, pindirs[3:0], 1'b1, 1'b0};

    wire _unused = &{ena, din_ready, isr, pins[4], pindirs[4],
                     uio_in[1], uio_in[6], 1'b0};

endmodule

`default_nettype wire
