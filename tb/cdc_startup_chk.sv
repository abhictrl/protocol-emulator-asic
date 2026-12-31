`default_nettype none
`timescale 1ns/1ps
/* verilator lint_off SYNCASYNCNET */
/* verilator lint_off UNUSEDSIGNAL */

// Simulation-only startup checker. Asynchronous controls are captured on
// posedge clk, matching the DUT sampling edge. Consequence checks use the
// following settled negedge observation. host_ready is never used as the
// reference for its own qualification.
module cdc_startup_chk (
    input wire clk,
    input wire rst_n,
    input wire rst_n_int,
    input wire tx_req_async,
    input wire rx_ack_async,
    input wire tx_req_sync,
    input wire rx_ack_sync,
    input wire host_ready,
    input wire load_wr_stb,
    input wire tx_accept,
    input wire rx_read_accept
);
    logic       rst_n_int_d;
    logic       req_meta, ack_meta, req_sync_i, ack_sync_i;
    logic [1:0] fill_cnt;
    logic       fill_seen;
    logic       idle_q;
    logic       ready_i;
    logic       idle_now;
    logic       qualified_now;
    logic       host_ready_d;
    logic       fill_sample_seen;

    assign idle_now      = fill_seen && !req_sync_i && !ack_sync_i;
    assign qualified_now = ready_i || (idle_q && idle_now);

    initial begin
        rst_n_int_d = 1'b1;
        $display("H7 checker enabled: cdc_startup_chk");
    end

    // Independent two-stage synchronizer and fill/idle history, sampled on
    // the same edge as the DUT.
    always @(posedge clk or negedge rst_n_int) begin
        if (!rst_n_int) begin
            req_meta        <= 1'b0;
            ack_meta        <= 1'b0;
            req_sync_i      <= 1'b0;
            ack_sync_i      <= 1'b0;
            fill_cnt        <= 2'd0;
            fill_seen       <= 1'b0;
            idle_q          <= 1'b0;
            ready_i         <= 1'b0;
            fill_sample_seen<= 1'b0;
        end else begin
            req_meta   <= tx_req_async;
            req_sync_i <= req_meta;
            ack_meta   <= rx_ack_async;
            ack_sync_i <= ack_meta;
            if (fill_cnt != 2'd2)
                fill_cnt <= fill_cnt + 2'd1;
            fill_seen <= (fill_cnt == 2'd2);
            idle_q    <= idle_now;
            if (ready_i || (idle_q && idle_now))
                ready_i <= 1'b1;
            if (fill_cnt == 2'd2)
                fill_sample_seen <= 1'b1;
        end
    end

    always @(negedge clk or negedge rst_n_int) begin
        if (!rst_n_int) begin
            if (!clk && !rst_n_int_d) begin
                if (host_ready !== 1'b0)
                    $fatal(1, "A_RESET_HOST_READY: host_ready high during internal reset");
                if (load_wr_stb !== 1'b0)
                    $fatal(1, "A_RESET_LOAD_STB: load strobe during internal reset");
            end
            rst_n_int_d  <= 1'b0;
            host_ready_d <= 1'b0;
        end else begin
            if (!fill_seen && host_ready)
                $fatal(1, "A_FILL_READY: host_ready rose before two genuine fill samples");
            if (!qualified_now && host_ready)
                $fatal(1, "A_READY_EARLY: host_ready asserted before independent qualification");
            if (qualified_now && !host_ready)
                $fatal(1, "A_READY_LATE: host_ready missing at the independent qualification point");
            if (host_ready_d && !host_ready)
                $fatal(1, "A_QUAL_STICKY: DUT host_ready dropped without reset");

            if (!qualified_now) begin
                if (load_wr_stb)
                    $fatal(1, "A_STARTUP_LOAD: load capture before independent startup qualification");
                if (tx_accept)
                    $fatal(1, "A_STARTUP_TX: TX capture before independent startup qualification");
                if (rx_read_accept)
                    $fatal(1, "A_STARTUP_RX: RX completion before independent startup qualification");
            end

            rst_n_int_d  <= 1'b1;
            host_ready_d <= host_ready;
        end
    end

`ifdef VERILATOR
    ap_host_ready_sticky: assert property (
        @(negedge clk)
        (rst_n_int && host_ready) |=> (host_ready || !rst_n_int)
    ) else $fatal(1, "A_QUAL_STICKY: DUT host_ready dropped without reset");
`endif

    wire _unused = &{rst_n, tx_req_sync, rx_ack_sync, fill_sample_seen, 1'b0};
endmodule

/* verilator lint_on UNUSEDSIGNAL */
/* verilator lint_on SYNCASYNCNET */
`default_nettype wire
