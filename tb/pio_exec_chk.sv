`default_nettype none
`timescale 1ns/1ps
/* verilator lint_off SYNCASYNCNET */
/* verilator lint_off UNUSEDSIGNAL */

// Simulation-only engine checker. Does not reimplement the instruction decoder.
// tick is the combinational indication of the upcoming committing edge.
// run is captured on posedge so same-negedge bench stimulus cannot race the
// checker against DUT-sampled control.
module pio_exec_chk (
    input wire        clk,
    input wire        rst_n,
    input wire        run,
    input wire [15:0] div_reg,
    input wire [15:0] div_lim,
    input wire [15:0] div_cnt,
    input wire        tick,
    input wire        use_prep,
    input wire [4:0]  pc,
    input wire [7:0]  x_reg,
    input wire [7:0]  osr,
    input wire [7:0]  isr,
    input wire [3:0]  pins,
    input wire [3:0]  pindirs,
    input wire [4:0]  hold,
    input wire [7:0]  rx_data,
    input wire        rx_valid,
    input wire        din_valid,
    input wire        din_consume,
    input wire        take_din
);
    logic        run_s, run_d, tick_d, prep_d;
    logic [15:0] cnt_d, lim_d;
    logic [4:0]  pc_d, hold_d;
    logic [7:0]  x_d, osr_d, isr_d, rx_d;
    logic [3:0]  pins_d, dirs_d;
    logic        rxv_d;
    logic        hist_valid;
    int unsigned run_age;
    int unsigned since_tick;
    logic        seen_tick;
    logic        rst_n_d;
    logic [15:0] exp_div;

    assign exp_div = (div_reg == 16'd0) ? 16'd1 : div_reg;

    initial begin
        rst_n_d = 1'b1;
        $display("H7 checker enabled: pio_exec_chk");
    end

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)
            run_s <= 1'b0;
        else
            run_s <= run;
    end

    always @(negedge clk or negedge rst_n) begin
        if (!rst_n) begin
            if (!clk && !rst_n_d && (pc !== 5'd0 || x_reg !== 8'd0 || hold !== 5'd0))
                $fatal(1, "E_RESET_STATE: engine architectural state not cleared");
            run_d      <= 1'b0;
            tick_d     <= 1'b0;
            prep_d     <= 1'b0;
            cnt_d      <= 16'd0;
            lim_d      <= 16'd1;
            pc_d       <= 5'd0;
            hold_d     <= 5'd0;
            x_d        <= 8'd0;
            osr_d      <= 8'd0;
            isr_d      <= 8'd0;
            rx_d       <= 8'd0;
            pins_d     <= 4'b0001;
            dirs_d     <= 4'd0;
            rxv_d      <= 1'b0;
            hist_valid <= 1'b0;
            run_age    <= 0;
            since_tick <= 0;
            seen_tick  <= 1'b0;
            rst_n_d    <= 1'b0;
        end else begin
            if (div_reg == 16'd0 && div_lim != 16'd1)
                $fatal(1, "E_DIV0: divider zero did not behave as divider one");
            if (div_lim != exp_div)
                $fatal(1, "E_DIV_NORM: effective divider %0d != programmed normalization %0d",
                       div_lim, exp_div);
            if (exp_div == 16'd1 && use_prep)
                $fatal(1, "E_DIV1_PREP: divider one executed a preview cycle");
            if (exp_div == 16'd1 && run_s && !tick)
                $fatal(1, "E_DIV1_TICK: divider one missing a tick while running");

            if (hist_valid && run_s && run_d && !tick_d) begin
                if (pc != pc_d || x_reg != x_d || osr != osr_d || isr != isr_d ||
                    pins != pins_d || pindirs != dirs_d || hold != hold_d ||
                    rx_data != rx_d || rx_valid != rxv_d)
                    $fatal(1, "E_PREVIEW_COMMIT: architectural state changed on a non-committing cycle");
            end

            if (hist_valid && run_s && run_d && tick_d && hold_d != 5'd0 &&
                ((exp_div == 16'd1) || !tick)) begin
                if (hold != (hold_d - 5'd1))
                    $fatal(1, "E_HOLD_DEC: delay hold did not decrement once on the eligible tick");
                if (pc != pc_d)
                    $fatal(1, "E_HOLD_PC: instruction executed while delay hold was active");
            end

            if (din_consume && !din_valid)
                $fatal(1, "E_PULL_EMPTY: pull consumed unavailable data");
            if (take_din && !tick && din_consume)
                $fatal(1, "E_PREVIEW_TAKE: non-tick take_din produced consumption");

            if (!run_s) begin
                if (!run_d) begin
                    if (use_prep)
                        $fatal(1, "E_PAUSE_PREP: pause did not discard preview");
                    if (div_cnt != 16'd0)
                        $fatal(1, "E_PAUSE_DIV: pause did not restart divider timing");
                end
                run_age    <= 0;
                since_tick <= 0;
                seen_tick  <= 1'b0;
            end else begin
                run_age <= run_age + 1;
                if (!seen_tick) begin
                    // run_s is the DUT-sampled run. Divider 1 ticks on the first
                    // running sample. Divider N>=2 raises the tick indication
                    // after N-1 running samples, then commits on the next edge.
                    if (tick && ((run_age + 1) != ((exp_div == 16'd1) ? 1 : int'(exp_div) - 1)))
                        $fatal(1, "E_FIRST_TICK: first tick at running sample %0d, expected %0d",
                               run_age + 1, (exp_div == 16'd1) ? 1 : int'(exp_div) - 1);
                    if (!tick && ((run_age + 1) >= ((exp_div == 16'd1) ? 1 : int'(exp_div) - 1)))
                        $fatal(1, "E_FIRST_TICK: missing or late first tick after %0d running samples",
                               run_age + 1);
                    if (tick) begin
                        seen_tick  <= 1'b1;
                        since_tick <= 0;
                    end
                end else if (tick) begin
                    if ((since_tick + 1) != int'(exp_div))
                        $fatal(1, "E_DIV_TIMING: tick gap %0d != effective divider %0d",
                               since_tick + 1, exp_div);
                    since_tick <= 0;
                end else begin
                    if ((since_tick + 1) >= int'(exp_div))
                        $fatal(1, "E_DIV_TIMING: late or missing tick after %0d cycles",
                               since_tick + 1);
                    since_tick <= since_tick + 1;
                end
            end

            run_d      <= run_s;
            tick_d     <= tick;
            prep_d     <= use_prep;
            cnt_d      <= div_cnt;
            lim_d      <= div_lim;
            pc_d       <= pc;
            hold_d     <= hold;
            x_d        <= x_reg;
            osr_d      <= osr;
            isr_d      <= isr;
            rx_d       <= rx_data;
            pins_d     <= pins;
            dirs_d     <= pindirs;
            rxv_d      <= rx_valid;
            hist_valid <= 1'b1;
            rst_n_d    <= 1'b1;
        end
    end

`ifdef VERILATOR
    ap_div0: assert property (
        @(negedge clk)
        (rst_n && (div_reg == 16'd0)) |-> (div_lim == 16'd1)
    ) else $fatal(1, "E_DIV0_SVA: divider zero limit is not one");
`endif

    wire _unused = &{run, prep_d, cnt_d, lim_d, 1'b0};
endmodule

/* verilator lint_on UNUSEDSIGNAL */
/* verilator lint_on SYNCASYNCNET */
`default_nettype wire
