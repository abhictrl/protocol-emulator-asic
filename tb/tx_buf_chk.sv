`default_nettype none
`timescale 1ns/1ps
/* verilator lint_off SYNCASYNCNET */
/* verilator lint_off UNUSEDSIGNAL */

// Simulation-only TX buffer checker. Conservation uses the actual consume
// event din_consume, not delayed din_ready and not occupancy edges alone.
module tx_buf_chk (
    input wire       clk,
    input wire       rst_n_int,
    input wire       host_ready,
    input wire       run,
    input wire       req_sync,
    input wire       host_ack,
    input wire [7:0] ui_in,
    input wire       tx_accept,
    input wire [7:0] tx_data,
    input wire       tx_full,
    input wire       din_valid,
    input wire       din_consume,
    input wire       din_ready,
    input wire       tick,
    input wire       take_din,
    input wire       use_prep
);
    logic       full_d, ack_d, req_d, run_d, ready_d, consume_d, accept_d;
    logic [7:0] data_d, ui_d;
    int unsigned accepted_tx;
    int unsigned consumed_tx;
    logic       hist_valid;
    logic       refill_wait;
    int unsigned refill_age;
    logic       rst_n_int_d;

    initial begin
        rst_n_int_d = 1'b1;
        $display("H7 checker enabled: tx_buf_chk");
    end

    always @(negedge clk or negedge rst_n_int) begin
        if (!rst_n_int) begin
            if (!clk && !rst_n_int_d && tx_full !== 1'b0)
                $fatal(1, "C_RESET_FULL: TX occupancy not cleared by reset");
            full_d      <= 1'b0;
            ack_d       <= 1'b0;
            req_d       <= 1'b0;
            run_d       <= 1'b0;
            ready_d     <= 1'b0;
            consume_d   <= 1'b0;
            accept_d    <= 1'b0;
            data_d      <= 8'h00;
            ui_d        <= 8'h00;
            accepted_tx <= 0;
            consumed_tx <= 0;
            hist_valid  <= 1'b0;
            refill_wait <= 1'b0;
            refill_age  <= 0;
            rst_n_int_d <= 1'b0;
        end else begin
            if (tx_accept && tx_full)
                $fatal(1, "C_ACCEPT_FULL: TX accept into an already full buffer");
            if (tx_accept && (!host_ready || !run || !req_sync || host_ack))
                $fatal(1, "C_ACCEPT_WINDOW: TX accept outside a legal window");

            if (din_consume && !(run && tick && take_din && din_valid))
                $fatal(1, "C_CONSUME_EVENT: consume without run, tick, take_din and valid data");
            if (!tick && din_consume)
                $fatal(1, "C_PREVIEW_CONSUME: non-tick cycle consumed a TX byte");
            if (din_consume && !tx_full)
                $fatal(1, "C_CONSUME_EMPTY: consume while TX buffer empty");

            // Occupancy and data update on the edge after the combinational
            // accept/consume sample. Check the consequence on the next sample.
            if (hist_valid) begin
                if (accept_d) begin
                    if (!tx_full)
                        $fatal(1, "C_ACCEPT_OCC: accepted byte did not establish occupancy");
                    if (tx_data !== ui_d)
                        $fatal(1, "C_ACCEPT_DATA: buffered data 0x%02h != accepted 0x%02h",
                               tx_data, ui_d);
                    accepted_tx <= accepted_tx + 1;
                end
                if (consume_d) begin
                    if (tx_full && !accept_d)
                        $fatal(1, "C_CONSUME_CLEAR: occupancy did not clear after consume");
                    consumed_tx <= consumed_tx + 1;
                    if (!accept_d && req_sync && !host_ack && host_ready && run)
                        refill_wait <= 1'b1;
                end
                if (full_d && !tx_full && !consume_d)
                    $fatal(1, "C_OCC_CLEAR: occupancy cleared without actual consumption");
                if (full_d && tx_full && !consume_d && (tx_data !== data_d))
                    $fatal(1, "C_DATA_STABLE: buffered TX data changed before consumption");
                if (din_ready !== consume_d)
                    $fatal(1, "C_DIN_READY: registered din_ready does not match preceding consume");
            end

            if (refill_wait) begin
                if (tx_full || !req_sync || host_ack || !run) begin
                    refill_wait <= 1'b0;
                    refill_age  <= 0;
                end else if (refill_age >= 1) begin
                    $fatal(1, "C_REFILL: eligible waiting request missed the permitted refill window");
                end else begin
                    refill_age <= refill_age + 1;
                end
            end

            if (hist_valid && ((accepted_tx + int'(accept_d)) - (consumed_tx + int'(consume_d)) != int'(tx_full)))
                $fatal(1, "C_CONSERVE: accepted_tx-consumed_tx=%0d occupancy=%0b",
                       (accepted_tx + int'(accept_d)) - (consumed_tx + int'(consume_d)), tx_full);

            full_d     <= tx_full;
            ack_d      <= host_ack;
            req_d      <= req_sync;
            run_d      <= run;
            ready_d    <= host_ready;
            consume_d  <= din_consume;
            accept_d   <= tx_accept;
            data_d     <= tx_data;
            ui_d       <= ui_in;
            hist_valid <= 1'b1;
            rst_n_int_d <= 1'b1;
        end
    end

`ifdef VERILATOR
    ap_data_stable: assert property (
        @(negedge clk)
        (rst_n_int && tx_full && $past(tx_full) && !$past(din_consume) && !$past(tx_accept))
            |-> (tx_data == $past(tx_data))
    ) else $fatal(1, "C_DATA_SVA: TX data changed while occupied and not consumed");
`endif

    wire _unused = &{ack_d, req_d, run_d, ready_d, 1'b0};
endmodule

/* verilator lint_on UNUSEDSIGNAL */
/* verilator lint_on SYNCASYNCNET */
`default_nettype wire
