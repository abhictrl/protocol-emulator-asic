`default_nettype none

// host_tx_ctrl.sv
// One-byte TX buffer and combinational acceptance.
//
// host_load_ctrl owns the shared registered acknowledgement. This module
// stores an accepted byte and reports occupancy to pio_sm. Acceptance is
// combinational from registered handshake, run, request and occupancy
// state. There is no extra handshake-phase register.
//
//   tx_accept = host_ready && run && req_sync && !host_ack && !tx_full
//
// Capture and the shared acknowledge rise on the same edge. Occupancy
// clears on the consuming edge. Same-edge consume and replacement is
// not implemented: tx_accept requires !tx_full, so a pending request is
// accepted on the following rising edge.

module host_tx_ctrl (
    input  wire       clk,
    input  wire       rst_n_int,
    input  wire       host_ready,
    input  wire       run,
    input  wire       req_sync,
    input  wire       host_ack,
    input  wire [7:0] ui_in,
    input  wire       din_consume,
    output wire       tx_accept,
    output wire [7:0] tx_data,
    output wire       tx_full
);

    logic [7:0] tx_data_q;
    logic       tx_full_q;

    assign tx_accept = host_ready && run && req_sync && !host_ack && !tx_full_q;
    assign tx_data   = tx_data_q;
    assign tx_full   = tx_full_q;

    always_ff @(posedge clk or negedge rst_n_int) begin
        if (!rst_n_int) begin
            tx_data_q <= 8'h00;
            tx_full_q <= 1'b0;
        end else if (tx_accept) begin
            tx_data_q <= ui_in;
            tx_full_q <= 1'b1;
        end else if (din_consume) begin
            tx_full_q <= 1'b0;
        end
    end

endmodule

`default_nettype wire
