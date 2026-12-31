`default_nettype none
`timescale 1ns/1ps
/* verilator lint_off SYNCASYNCNET */
/* verilator lint_off UNUSEDSIGNAL */

// Simulation-only load and execution-entry checker.
// Distinguishes storage accepts from completed four-phase handshakes.
module load_exec_chk (
    input wire       clk,
    input wire       rst_n_int,
    input wire       host_ready,
    input wire       req_sync,
    input wire       load_wr_stb,
    input wire       host_ack,
    input wire       run,
    input wire       load_complete,
    input wire [6:0] nwritten,
    input wire       tx_full,
    input wire       tx_accept,
    input wire [4:0] pc,
    input wire       tick
);
    logic       stb_d, ack_d, req_d, run_d, ready_d;
    logic [6:0] nwritten_d;
    logic       pending_strobe;
    int unsigned storage_count;
    int unsigned handshake_count;
    logic       hist_valid;
    logic       entry_seen;
    logic       rst_n_int_d;
    logic       req_stored;

    initial begin
        rst_n_int_d = 1'b1;
        $display("H7 checker enabled: load_exec_chk");
    end

    always @(negedge clk or negedge rst_n_int) begin
        if (!rst_n_int) begin
            if (!clk && !rst_n_int_d) begin
                if (run !== 1'b0)
                    $fatal(1, "B_RESET_RUN: execution enable high during reset");
                if (nwritten !== 7'd0)
                    $fatal(1, "B_RESET_NWRITTEN: storage count not cleared by reset");
            end
            stb_d           <= 1'b0;
            ack_d           <= 1'b0;
            req_d           <= 1'b0;
            run_d           <= 1'b0;
            ready_d         <= 1'b0;
            nwritten_d      <= 7'd0;
            pending_strobe  <= 1'b0;
            storage_count   <= 0;
            handshake_count <= 0;
            hist_valid      <= 1'b0;
            entry_seen      <= 1'b0;
            req_stored      <= 1'b0;
            rst_n_int_d     <= 1'b0;
        end else begin
            if (!host_ready) begin
                if (load_wr_stb)
                    $fatal(1, "B_READY_STB: write strobe before host_ready");
                if (run)
                    $fatal(1, "B_READY_RUN: execution before host_ready");
            end

            if (load_wr_stb) begin
                if (stb_d)
                    $fatal(1, "B_STB_WIDTH: write strobe wider than one clock");
                if (run)
                    $fatal(1, "B_STB_RUN: program write after execution began");
                if (req_stored && req_sync)
                    $fatal(1, "B_REQ_STROBE: another write strobe while the same request remains outstanding");
                pending_strobe <= 1'b1;
            end

            if (nwritten != nwritten_d) begin
                if (nwritten != (nwritten_d + 7'd1))
                    $fatal(1, "B_NWRITTEN_STEP: storage count jumped from %0d to %0d",
                           nwritten_d, nwritten);
                if (!pending_strobe && !stb_d)
                    $fatal(1, "B_STORAGE_STB: storage without a preceding write strobe");
                if (!req_sync && !req_d)
                    $fatal(1, "B_STORAGE_REQ: storage without the corresponding legal request");
                if (req_stored)
                    $fatal(1, "B_REQ_DUP: multiple storage operations for one held request");
                storage_count  <= storage_count + 1;
                pending_strobe <= 1'b0;
                req_stored     <= 1'b1;
            end else if (pending_strobe && !load_wr_stb && hist_valid) begin
                $fatal(1, "B_STB_STORE: write strobe produced no storage");
            end

            if (!req_sync)
                req_stored <= 1'b0;

            if (nwritten > 7'd66)
                $fatal(1, "B_NWRITTEN_MAX: storage count exceeded 66");
            if (storage_count > 66)
                $fatal(1, "B_STORAGE_MAX: observed storage accepts exceeded 66");
            if (handshake_count > 66)
                $fatal(1, "B_HANDSHAKE_MAX: completed load handshakes exceeded 66");

            if (host_ack && !ack_d && !run) begin
                if (nwritten == 7'd0 || nwritten == nwritten_d)
                    $fatal(1, "B_ACK_STORAGE: load acknowledge rose without storage");
            end
            if (ack_d && req_d && req_sync && !host_ack && !run)
                $fatal(1, "B_ACK_HOLD: acknowledgement withdrawn before the required request withdrawal");

            if (ack_d && !host_ack && !run_d) begin
                if (req_sync)
                    $fatal(1, "B_HS_REQ: load handshake completed while request still high");
                handshake_count <= handshake_count + 1;
            end

            if (run && (handshake_count + ((ack_d && !host_ack && !run_d) ? 1 : 0)) < 66)
                $fatal(1, "B_RUN_COUNT: execution before 66 completed load handshakes");
            if (run && !load_complete)
                $fatal(1, "B_RUN_COMPLETE: execution without load_complete");
            if (!run && run_d)
                $fatal(1, "B_RUN_STICKY: execution dropped without reset");

            if (run && !run_d) begin
                if ((handshake_count + ((ack_d && !host_ack) ? 1 : 0)) != 66)
                    $fatal(1, "B_ENTRY_COUNT: execution entry without 66 completed handshakes");
                if (tx_accept || tx_full)
                    $fatal(1, "B_ENTRY_TX: TX capture on the execution-entry sample");
                if (pc != 5'd0)
                    $fatal(1, "B_ENTRY_PC: instruction execution on the execution-entry sample pc=%0d", pc);
                entry_seen <= 1'b1;
            end

            if (load_complete && req_sync && host_ack && !run && tx_full)
                $fatal(1, "B_HELD_FINAL: held final load request became TX data");

            stb_d      <= load_wr_stb;
            ack_d      <= host_ack;
            req_d      <= req_sync;
            run_d      <= run;
            ready_d    <= host_ready;
            nwritten_d <= nwritten;
            hist_valid <= 1'b1;
            rst_n_int_d <= 1'b1;
        end
    end

`ifdef VERILATOR
    ap_stb_one_cycle: assert property (
        @(negedge clk)
        (rst_n_int && load_wr_stb) |=> !load_wr_stb
    ) else $fatal(1, "B_STB_SVA: write strobe lasted more than one sample");
`endif

    wire _unused = &{ready_d, tick, 1'b0};
endmodule

/* verilator lint_on UNUSEDSIGNAL */
/* verilator lint_on SYNCASYNCNET */
`default_nettype wire
