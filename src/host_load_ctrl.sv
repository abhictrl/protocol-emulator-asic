`default_nettype none

// host_load_ctrl.sv
// Program-load handshake controller and shared registered acknowledge.
//
// pio_sm remains responsible for storage and the 66-byte count.
// This module issues one write strobe per accepted load request and owns
// the single registered host_ack that drives uio[1].
//
// Cycle relationship after host_ready, request already synchronized:
//
//   Edge A: req_sync is already 1. load_wr_stb <= 1. host_ack remains 0.
//   Edge B: pio_sm samples load_wr_stb and stores the byte. nwritten
//           increments. load_complete rises after this edge if the stored
//           count is 66. host_ack <= 1. load_wr_stb <= 0.
//   Held request: host_ack stays 1, load_wr_stb stays 0. No second write.
//   Edge C: req_sync has returned to 0. host_ack <= 0. If load_complete,
//           run <= 1. pio_sm still sees run=0 on this edge, so it does
//           not execute and TX cannot capture.
//   Edge D: run is visible to pio_sm. Divider counting begins.
//
// During run, tx_accept raises host_ack on the same edge that the TX
// buffer stores the accepted byte. host_ack then stays high until
// req_sync falls. A registered strobe on the same edge as a registered
// load acknowledge would let acknowledge rise one cycle before storage.
// The load strobe is therefore issued one cycle before the
// storage/acknowledge edge.

module host_load_ctrl (
    input  wire clk,
    input  wire rst_n_int,
    input  wire host_ready,
    input  wire req_sync,
    input  wire load_complete,
    input  wire tx_accept,
    output wire load_wr_stb,
    output wire host_ack,
    output wire run
);

    logic wr_stb_q;
    logic ack_q;
    logic run_q;

    assign load_wr_stb = wr_stb_q;
    assign host_ack    = ack_q;
    assign run         = run_q;

    always_ff @(posedge clk or negedge rst_n_int) begin
        if (!rst_n_int) begin
            wr_stb_q <= 1'b0;
            ack_q    <= 1'b0;
            run_q    <= 1'b0;
        end else if (!host_ready) begin
            wr_stb_q <= 1'b0;
            ack_q    <= 1'b0;
            run_q    <= 1'b0;
        end else if (run_q) begin
            wr_stb_q <= 1'b0;
            if (ack_q) begin
                if (!req_sync) begin
                    ack_q <= 1'b0;
                end
            end else if (tx_accept) begin
                ack_q <= 1'b1;
            end
        end else begin
            wr_stb_q <= 1'b0;
            if (wr_stb_q) begin
                ack_q <= 1'b1;
            end else if (ack_q) begin
                if (!req_sync) begin
                    ack_q <= 1'b0;
                    if (load_complete) begin
                        run_q <= 1'b1;
                    end
                end
            end else if (req_sync && !load_complete) begin
                wr_stb_q <= 1'b1;
            end
        end
    end

endmodule

`default_nettype wire
