`timescale 1ns/1ps

// tt_um_tb.sv
// Self-checking testbench for the Tiny Tapeout 8x4 bring-up top-level shell
// (tt_um_abhictrl_protocol_emulator) at 50 MHz (CLKS_PER_BIT = 434).
//
// Stimulus is driven on negedge clk; outputs are sampled on negedge clk.
// Because the shell registers tx and tx_busy on posedge clk, a 1-cycle start
// pulse on uio_in[0] appears on uo_out[1:0] one clock later than in uart_tx_tb:
//   - negedge t0: drive uio_in[0]=1, ui_in=data
//   - posedge t1: uart_tx accepts request -> START; output regs still hold idle
//   - negedge t1: clear uio_in[0]=0 (outputs still idle)
//   - posedge t2: output regs latch START (tx=0, tx_busy=1)
//   - negedge t2: first clock of live frame on uo_out[1:0]

module tt_um_tb;

    localparam int CLKS_PER_BIT = 434;
    localparam int BITS_PER_FRM = 10;
    localparam int CLKS_PER_FRM = BITS_PER_FRM * CLKS_PER_BIT;  // 4340
    localparam int RAND_SEED    = 32'h50EA51C1;

    logic       clk;
    logic       rst_n;
    logic       ena;
    logic [7:0] ui_in;
    logic [7:0] uio_in;
    logic [7:0] uo_out;
    logic [7:0] uio_out;
    logic [7:0] uio_oe;

    int unsigned errors;
    int unsigned frames_checked;

    tt_um_abhictrl_protocol_emulator dut (
        .ui_in  (ui_in),
        .uo_out (uo_out),
        .uio_in (uio_in),
        .uio_out(uio_out),
        .uio_oe (uio_oe),
        .ena    (ena),
        .clk    (clk),
        .rst_n  (rst_n)
    );

    // 50 MHz (20 ns period). Nonblocking so Verilator 5.032 -Wall does not
    // treat the toggle as BLKSEQ and fail the GitHub Actions run.
    initial clk = 1'b0;
    always #10 clk <= ~clk;

    initial begin
        #(20ms);
        $fatal(1, "Watchdog timeout at %0t — DUT likely stuck", $time);
    end

`ifdef DUMP_VCD
    initial begin
        $dumpfile("tt_um_tb.vcd");
        $dumpvars(0, tt_um_tb);
    end
`endif

    // ---------------------------------------------------------------------
    // Helpers
    // ---------------------------------------------------------------------

    task automatic check_bit(
        input logic  actual,
        input logic  expected,
        input string what
    );
        if (actual !== expected) begin
            errors++;
            if (errors <= 40) begin
                $display("ERROR @%0t: %s  got=%0b expected=%0b",
                         $time, what, actual, expected);
            end else if (errors == 41) begin
                $display("ERROR: further mismatch prints suppressed");
            end
            if (errors >= 200) begin
                $fatal(1, "Too many errors, aborting");
            end
        end
    endtask

    task automatic check_unused_pins(input string what);
        if (uo_out[7:2] !== 6'b0) begin
            errors++;
            if (errors <= 40) begin
                $display("ERROR @%0t: %s uo_out[7:2] got=%b expected=000000",
                         $time, what, uo_out[7:2]);
            end
        end
        if (uio_out !== 8'b0) begin
            errors++;
            if (errors <= 40) begin
                $display("ERROR @%0t: %s uio_out got=%h expected=00",
                         $time, what, uio_out);
            end
        end
        if (uio_oe !== 8'b0) begin
            errors++;
            if (errors <= 40) begin
                $display("ERROR @%0t: %s uio_oe got=%h expected=00",
                         $time, what, uio_oe);
            end
        end
    endtask

    task automatic check_idle(input string what);
        check_bit(uo_out[0], 1'b1, {what, " uo_out[0](tx)"});
        check_bit(uo_out[1], 1'b0, {what, " uo_out[1](tx_busy)"});
        check_unused_pins(what);
    endtask

    // Drive a 1-cycle start pulse on uio_in[0] while idle, then step across
    // the 1-cycle output register latency. Returns at the first START negedge.
    task automatic pulse_start(input logic [7:0] data);
        ui_in     = data;
        uio_in[0] = 1'b1;
        @(negedge clk);
        uio_in[0] = 1'b0;
        check_idle("output-reg pipeline cycle");
        @(negedge clk);
    endtask

    task automatic check_frame(
        input logic [7:0] data,
        input logic       inject_noise
    );
        logic [9:0] exp_frame;
        logic       exp_bit;
        string      tag;

        exp_frame = {1'b1, data, 1'b0};

        for (int bit_i = 0; bit_i < BITS_PER_FRM; bit_i++) begin
            exp_bit = exp_frame[bit_i];
            for (int c = 0; c < CLKS_PER_BIT; c++) begin
                if ((bit_i != 0) || (c != 0)) begin
                    @(negedge clk);
                end

                if (inject_noise) begin
                    ui_in       = 8'($urandom);
                    uio_in[7:1] = 7'($urandom);
                    uio_in[0]   = ((bit_i == 0) && (c == CLKS_PER_BIT / 4))
                               || ((bit_i == 4) && (c == CLKS_PER_BIT / 2))
                               || ((bit_i == 9) && (c == CLKS_PER_BIT / 4));
                end

                $sformat(tag, "frame 0x%02h bit %0d clk %0d", data, bit_i, c);
                check_bit(uo_out[0], exp_bit, {tag, " tx"});
                check_bit(uo_out[1], 1'b1,    {tag, " tx_busy"});
                check_unused_pins(tag);
            end
        end

        if (inject_noise) begin
            uio_in = 8'h00;
            ui_in  = 8'h00;
        end

        @(negedge clk);
        check_idle($sformatf("after 0x%02h", data));
        frames_checked++;
    endtask

    task automatic send_and_check(
        input logic [7:0] data,
        input logic       inject_noise
    );
        $display("  send 0x%02h%s", data, inject_noise ? " (noise on inputs)" : "");
        pulse_start(data);
        check_frame(data, inject_noise);

        if (inject_noise) begin
            for (int i = 0; i < (2 * CLKS_PER_BIT); i++) begin
                @(negedge clk);
                check_idle("post-noise idle");
            end
        end
    endtask

    task automatic wait_n_clocks(input int n);
        repeat (n) @(negedge clk);
    endtask

    // ---------------------------------------------------------------------
    // Tests
    // ---------------------------------------------------------------------

    initial begin : tests
        int unsigned rng_seed;

        errors         = 0;
        frames_checked = 0;
        rst_n          = 1'b0;
        ena            = 1'b1;
        ui_in          = 8'h00;
        uio_in         = 8'h00;

        $timeformat(-9, 0, " ns", 12);
        rng_seed = RAND_SEED;
        void'($urandom(rng_seed));

        $display("==============================================");
        $display(" tt_um_abhictrl_protocol_emulator self-check");
        $display(" 50 MHz, CLKS_PER_BIT=%0d, frame=%0d clocks",
                 CLKS_PER_BIT, CLKS_PER_FRM);
        $display("==============================================");

        // [1] Reset and idle
        $display("[1] reset and idle");
        wait_n_clocks(4);
        rst_n = 1'b1;
        wait_n_clocks(2);
        check_idle("just out of reset");

        for (int i = 0; i < 1000; i++) begin
            @(negedge clk);
            check_idle("idle hold");
        end

        // [2] Directed bytes
        $display("[2] directed bytes");
        send_and_check(8'h00, 1'b0);
        send_and_check(8'hFF, 1'b0);
        send_and_check(8'h55, 1'b0);
        send_and_check(8'hAA, 1'b0);
        send_and_check(8'h01, 1'b0);
        send_and_check(8'h80, 1'b0);
        send_and_check(8'hA5, 1'b0);

        // [3] Back-to-back frames
        $display("[3] back-to-back frames");
        send_and_check(8'h12, 1'b0);
        send_and_check(8'h34, 1'b0);
        send_and_check(8'h56, 1'b0);

        // [4] Ignore start / data / unused uio_in noise while busy
        $display("[4] ignore inputs while busy");
        send_and_check(8'hC3, 1'b1);

        // [5] Async reset mid-frame (off the clock edge)
        $display("[5] async reset mid-frame");
        pulse_start(8'h96);
        repeat ((3 * CLKS_PER_BIT) + (CLKS_PER_BIT / 2)) @(posedge clk);
        #4;
        rst_n = 1'b0;
        #1;
        check_idle("async reset");

        @(negedge clk);
        rst_n = 1'b1;
        for (int i = 0; i < 100; i++) begin
            @(negedge clk);
            check_idle("after mid-frame reset");
        end
        send_and_check(8'h3C, 1'b0);

        // [6] Constrained-random frames
        $display("[6] 10 random frames");
        for (int i = 0; i < 10; i++) begin
            send_and_check(8'($urandom), 1'b0);
            wait_n_clocks($urandom_range(0, 50));
        end

        $display("==============================================");
        $display(" frames checked: %0d", frames_checked);
        $display(" errors:         %0d", errors);
        if (errors == 0) begin
            $display(" TEST PASSED");
            $display("==============================================");
            $finish;
        end else begin
            $display(" TEST FAILED");
            $display("==============================================");
            $fatal(1, "TEST FAILED with %0d error(s)", errors);
        end
    end

endmodule
