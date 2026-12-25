`default_nettype none

// host_cdc.sv
// Standalone host reset, CDC, and startup qualification.
//
// This module does not synchronize the 8-bit host data bus, and it does
// not implement load, TX, RX, or execution control.
//
// Startup sequence after external rst_n rises, assuming idle host controls
// and a rising ASIC clock. Times are counted from the first posedge on
// which rst_n is already high. Nonblocking updates are visible after that
// edge.
//
//   Edge 0: rst_n_rel0 <= 1. rst_n_int remains 0.
//   Edge 1: rst_n_rel1 <= 1. rst_n_int rises after this edge.
//   Edge 2: first genuine control sample enters the first synchronizer
//           stage. fill <= 1. Second-stage outputs are still the reset 0.
//   Edge 3: second stage receives the first genuine sample. fill <= 2.
//           Synchronizer fill completes. fill_seen remains 0 until the
//           next edge, so this cycle is fill complete, not idle.
//   Edge 4: fill_seen rises. First idle observation is visible.
//           idle_q remains 0 because it captures the previous idle_now.
//   Edge 5: idle_q captures the previous idle observation. host_ready
//           rises through the combinational term idle_q && idle_now.
//   Edge 6: sticky ready_q captures qualification.
//
// idle_q is the previous-idle register. host_ready is high when that
// previous sample and the current synchronized idle sample are both true,
// or when the sticky ready bit has already latched. Reset-initialized
// zeros never set fill_seen. After host_ready rises it stays high until
// the next reset.
//
// No synchronizer attributes are used. Preservation of the two-stage
// chains is therefore not established for the current ASIC toolchain
// until synthesis and CDC review are done.

module host_cdc (
    input  wire clk,
    input  wire rst_n,
    input  wire tx_req_async,
    input  wire rx_ack_async,
    output wire rst_n_int,
    output wire tx_req_sync,
    output wire rx_ack_sync,
    output wire host_ready
);

    logic       rst_n_rel0;
    logic       rst_n_rel1;
    logic       tx_req_meta;
    logic       rx_ack_meta;
    logic       tx_req_sync_q;
    logic       rx_ack_sync_q;
    logic [1:0] fill_cnt;
    logic       fill_seen;
    logic       idle_q;
    logic       ready_q;
    logic       idle_now;

    assign rst_n_int   = rst_n_rel1;
    assign tx_req_sync = tx_req_sync_q;
    assign rx_ack_sync = rx_ack_sync_q;
    assign idle_now    = fill_seen && !tx_req_sync_q && !rx_ack_sync_q;
    assign host_ready  = ready_q || (idle_q && idle_now);

    // Asynchronous assertion, two-stage synchronous release.
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rst_n_rel0 <= 1'b0;
            rst_n_rel1 <= 1'b0;
        end else begin
            rst_n_rel0 <= 1'b1;
            rst_n_rel1 <= rst_n_rel0;
        end
    end

    // First stages accept only the asynchronous controls. Second stages
    // accept only their corresponding first stages.
    always_ff @(posedge clk or negedge rst_n_int) begin
        if (!rst_n_int) begin
            tx_req_meta   <= 1'b0;
            tx_req_sync_q <= 1'b0;
            rx_ack_meta   <= 1'b0;
            rx_ack_sync_q <= 1'b0;
        end else begin
            tx_req_meta   <= tx_req_async;
            tx_req_sync_q <= tx_req_meta;
            rx_ack_meta   <= rx_ack_async;
            rx_ack_sync_q <= rx_ack_meta;
        end
    end

    always_ff @(posedge clk or negedge rst_n_int) begin
        if (!rst_n_int) begin
            fill_cnt  <= 2'd0;
            fill_seen <= 1'b0;
            idle_q    <= 1'b0;
            ready_q   <= 1'b0;
        end else begin
            if (fill_cnt != 2'd2) begin
                fill_cnt <= fill_cnt + 2'd1;
            end
            fill_seen <= (fill_cnt == 2'd2);
            idle_q    <= idle_now;
            if (ready_q || (idle_q && idle_now)) begin
                ready_q <= 1'b1;
            end
        end
    end

endmodule

`default_nettype wire
