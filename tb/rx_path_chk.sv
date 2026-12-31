`default_nettype none
`timescale 1ns/1ps
/* verilator lint_off SYNCASYNCNET */
/* verilator lint_off UNUSEDSIGNAL */

// Simulation-only RX checker.
// Push counts inferred from occupancy rises are not independent evidence of
// instruction-level push execution. They only support the occupancy identity
// together with observed rx_read_accept retirements.
module rx_path_chk (
    input wire       clk,
    input wire       rst_n_int,
    input wire       run,
    input wire       rx_full,
    input wire [7:0] rx_data,
    input wire [7:0] uo_out,
    input wire       rx_valid,
    input wire       rx_ack_sync,
    input wire       rx_read,
    input wire       rx_read_accept,
    input wire       tick
);
    localparam logic [1:0] PH_IDLE     = 2'd0;
    localparam logic [1:0] PH_VALID    = 2'd1;
    localparam logic [1:0] PH_WAIT_LOW = 2'd2;
    localparam logic [1:0] PH_RETIRE   = 2'd3;

    logic       full_d, valid_d, ack_d, accept_d;
    logic [7:0] uo_d;
    int unsigned inferred_pushes;
    int unsigned retired_rx;
    logic       hist_valid;
    logic       rst_n_int_d;
    logic [1:0] phase;
    logic [7:0] presented_data;
    logic       expect_valid_drop;

    initial begin
        rst_n_int_d = 1'b1;
        $display("H7 checker enabled: rx_path_chk");
    end

    always @(negedge clk or negedge rst_n_int) begin
        if (!rst_n_int) begin
            if (!clk && !rst_n_int_d) begin
                if (rx_full !== 1'b0)
                    $fatal(1, "D_RESET_FULL: RX occupancy not cleared by reset");
                if (rx_valid !== 1'b0)
                    $fatal(1, "D_RESET_VALID: rx_valid high during reset");
                if (uo_out !== 8'h00)
                    $fatal(1, "D_RESET_DATA: RX data not cleared to zero");
            end
            full_d            <= 1'b0;
            valid_d           <= 1'b0;
            ack_d             <= 1'b0;
            accept_d          <= 1'b0;
            uo_d              <= 8'h00;
            inferred_pushes   <= 0;
            retired_rx        <= 0;
            hist_valid        <= 1'b0;
            phase             <= PH_IDLE;
            presented_data    <= 8'h00;
            expect_valid_drop <= 1'b0;
            rst_n_int_d       <= 1'b0;
        end else begin
            if (rx_valid && !rx_full)
                $fatal(1, "D_VALID_OCC: external rx_valid without occupied RX buffer");
            if (uo_out !== rx_data)
                $fatal(1, "D_UO_MAP: uo_out does not match engine RX data");
            if (rx_read_accept !== (run && tick && rx_read && rx_full))
                $fatal(1, "D_READ_ACCEPT: rx_read_accept disagrees with the eligible committing read event");

            if (expect_valid_drop && rx_valid)
                $fatal(1, "D_VALID_DROP: synchronized ACK did not withdraw rx_valid independently of tick");

            if (phase == PH_VALID) begin
                if (!rx_valid && !rx_ack_sync && !ack_d)
                    $fatal(1, "D_VALID_HOLD: valid presentation withdrawn before synchronized ACK");
                if (rx_valid && (rx_data !== presented_data))
                    $fatal(1, "D_DATA_HOLD: presented RX data changed while valid");
                if (rx_read_accept)
                    $fatal(1, "D_RETIRE_ACK: retirement before synchronized ACK-high then ACK-low");
            end

            if (phase == PH_WAIT_LOW) begin
                if (rx_valid)
                    $fatal(1, "D_WAIT_ACK_PRESENT: new presentation during WAIT_ACK_LOW");
                if (rx_data !== presented_data)
                    $fatal(1, "D_DATA_ACK: presented data changed before ACK withdrawal completed");
                if (!rx_full)
                    $fatal(1, "D_REUSE_OCC: RX buffer reused before synchronized ACK returned low");
                if (rx_read_accept && rx_ack_sync)
                    $fatal(1, "D_RETIRE_ACK: retirement while synchronized ACK still high");
            end

            if (phase == PH_RETIRE) begin
                if (rx_valid && !accept_d)
                    $fatal(1, "D_REUSE: new presentation before retirement completed");
                if (rx_read_accept && rx_ack_sync)
                    $fatal(1, "D_RETIRE_ACK: retirement while synchronized ACK still high");
            end

            if (rx_valid && !valid_d && hist_valid) begin
                if (phase != PH_IDLE && !(phase == PH_RETIRE && accept_d))
                    $fatal(1, "D_REUSE: new presentation before the previous handshake completed");
                if (!full_d)
                    $fatal(1, "D_VALID_PREP: rx_valid rose before occupancy was visible");
                if (uo_out !== uo_d)
                    $fatal(1, "D_VALID_STABLE: rx_valid rose on the same sample that data changed");
                phase          <= PH_VALID;
                presented_data <= rx_data;
            end else if (phase == PH_VALID && rx_ack_sync) begin
                phase             <= PH_WAIT_LOW;
                expect_valid_drop <= 1'b1;
            end else if (phase == PH_WAIT_LOW && !rx_ack_sync) begin
                phase <= PH_RETIRE;
            end else if (phase == PH_RETIRE && rx_read_accept) begin
                phase <= PH_IDLE;
            end

            if (!(phase == PH_VALID && rx_ack_sync))
                expect_valid_drop <= 1'b0;

            if (hist_valid) begin
                if (!full_d && rx_full) begin
                    if ((phase == PH_VALID) || (phase == PH_WAIT_LOW))
                        $fatal(1, "D_REUSE_OCC: RX buffer reused before synchronized ACK returned low");
                    inferred_pushes <= inferred_pushes + 1;
                end
                if (accept_d) begin
                    retired_rx <= retired_rx + 1;
                    if (rx_full)
                        inferred_pushes <= inferred_pushes + 1; // same-tick replacement remains legal
                    phase <= PH_IDLE;
                end
                if (full_d && !rx_full && !accept_d)
                    $fatal(1, "D_OCC_CLEAR: RX occupancy cleared without retirement");
            end

            if (hist_valid &&
                ((inferred_pushes + int'(!full_d && rx_full) + int'(accept_d && rx_full))
                 - (retired_rx + int'(accept_d)) != int'(rx_full)))
                $fatal(1, "D_CONSERVE: inferred_pushes-retired_rx mismatch occupancy=%0b",
                       rx_full);

            full_d      <= rx_full;
            valid_d     <= rx_valid;
            ack_d       <= rx_ack_sync;
            accept_d    <= rx_read_accept;
            uo_d        <= uo_out;
            hist_valid  <= 1'b1;
            rst_n_int_d <= 1'b1;
        end
    end

`ifdef VERILATOR
    ap_valid_needs_full: assert property (
        @(negedge clk)
        (rst_n_int && rx_valid) |-> rx_full
    ) else $fatal(1, "D_VALID_SVA: rx_valid without occupancy");
`endif
endmodule

/* verilator lint_on UNUSEDSIGNAL */
/* verilator lint_on SYNCASYNCNET */
`default_nettype wire
