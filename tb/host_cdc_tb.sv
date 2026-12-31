`timescale 1ns/1ps

// Standalone self-checking bench for host_cdc.
// Stimulus changes on negedge or between edges. Outputs are sampled on
// negedge so nonblocking updates from the preceding posedge are visible.
//
// Expected startup, idle controls, counted from the first posedge after
// rst_n is already high:
//   posedge 0: rst_n_int still 0
//   posedge 1: rst_n_int rises
//   posedge 2: first genuine first-stage sample
//   posedge 3: second stage holds a genuine sample; fill complete
//   posedge 4: fill_seen rises; first valid idle observation visible
//   posedge 5: idle_q captures previous idle; host_ready rises
//   posedge 6: sticky ready_q captures qualification
//
// These checks prove RTL synchronizer latency only. They do not prove
// physical metastability behaviour.

module host_cdc_tb;
    localparam int CLK_NS = 20;

    logic clk;
    logic rst_n;
    logic tx_req_async;
    logic rx_ack_async;
    logic rst_n_int;
    logic tx_req_sync;
    logic rx_ack_sync;
    logic host_ready;

    int unsigned errors;
    int unsigned checks;

    host_cdc dut (
        .clk          (clk),
        .rst_n        (rst_n),
        .tx_req_async (tx_req_async),
        .rx_ack_async (rx_ack_async),
        .rst_n_int    (rst_n_int),
        .tx_req_sync  (tx_req_sync),
        .rx_ack_sync  (rx_ack_sync),
        .host_ready   (host_ready)
    );

    cdc_startup_chk u_cdc_chk (
        .clk(clk),
        .rst_n(rst_n),
        .rst_n_int(rst_n_int),
        .tx_req_async(tx_req_async),
        .rx_ack_async(rx_ack_async),
        .tx_req_sync(tx_req_sync),
        .rx_ack_sync(rx_ack_sync),
        .host_ready(host_ready),
        .load_wr_stb(1'b0),
        .tx_accept(1'b0),
        .rx_read_accept(1'b0)
    );

    initial clk = 1'b0;
    always #(CLK_NS/2) clk <= ~clk;

    initial begin
        #(200us);
        $fatal(1, "Watchdog timeout at %0t", $time);
    end

    task automatic check(input logic actual, input logic expected, input string what);
        checks++;
        if (actual !== expected) begin
            errors++;
            $display("ERROR @%0t: %s got=%0b expected=%0b", $time, what, actual, expected);
            if (errors >= 20) $fatal(1, "Too many errors");
        end
    endtask

    task automatic wait_posedge_sample();
        @(posedge clk);
        @(negedge clk);
    endtask

    task automatic apply_reset(input int unsigned hold_clks);
        rst_n = 1'b0;
        repeat (hold_clks) @(negedge clk);
    endtask

    task automatic release_reset();
        @(negedge clk);
        rst_n = 1'b1;
    endtask

    task automatic expect_startup_idle();
        wait_posedge_sample();
        check(rst_n_int, 1'b0, "C02 rst_n_int still low on first release clock");
        check(host_ready, 1'b0, "host_ready low during reset release");
        wait_posedge_sample();
        check(rst_n_int, 1'b1, "C02 rst_n_int high after two release clocks");
        check(host_ready, 1'b0, "host_ready low at internal release");
        repeat (3) begin
            wait_posedge_sample();
            check(host_ready, 1'b0, "host_ready low during fill/first idle");
        end
        wait_posedge_sample();
        check(host_ready, 1'b1, "host_ready high on second idle observation");
        check(tx_req_sync, 1'b0, "tx_req_sync idle at ready");
        check(rx_ack_sync, 1'b0, "rx_ack_sync idle at ready");
    endtask

    initial begin
        errors = 0;
        checks = 0;
        rst_n = 1'b0;
        tx_req_async = 1'b0;
        rx_ack_async = 1'b0;

        $display("==============================================");
        $display(" host_cdc standalone bench");
        $display("==============================================");

        repeat (2) @(negedge clk);

        // C01: asynchronous reset assertion between clock edges.
        rst_n = 1'b1;
        tx_req_async = 1'b0;
        rx_ack_async = 1'b0;
        expect_startup_idle();
        @(posedge clk);
        #3;
        rst_n = 1'b0;
        #1;
        check(rst_n_int, 1'b0, "C01 rst_n_int falls asynchronously");
        check(host_ready, 1'b0, "C01 host_ready falls asynchronously");
        check(tx_req_sync, 1'b0, "C01 tx_req_sync cleared asynchronously");
        @(negedge clk);

        // C02/C03: synchronous release and idle startup.
        release_reset();
        expect_startup_idle();

        // C14: deterministic two-flop latency.
        @(negedge clk);
        tx_req_async = 1'b1;
        wait_posedge_sample();
        check(tx_req_sync, 1'b0, "C14 tx_req_sync still 0 after one clock");
        wait_posedge_sample();
        check(tx_req_sync, 1'b1, "C14 tx_req_sync 1 after two clocks");
        check(host_ready, 1'b1, "C09 host_ready stays high during tx_req");
        @(negedge clk);
        tx_req_async = 1'b0;
        wait_posedge_sample();
        wait_posedge_sample();
        check(tx_req_sync, 1'b0, "C14 tx_req_sync returns low after two clocks");
        check(host_ready, 1'b1, "C09 host_ready stays high after tx_req falls");

        // Normal activity immediately after ready: already covered by C09
        // on the first startup. Repeat a request pulse immediately after
        // a fresh qualification.
        apply_reset(2);
        release_reset();
        expect_startup_idle();
        tx_req_async = 1'b1;
        wait_posedge_sample();
        wait_posedge_sample();
        check(host_ready, 1'b1, "activity immediately after ready keeps host_ready");
        tx_req_async = 1'b0;
        repeat (2) wait_posedge_sample();

        // C13: non-clock-aligned transition.
        @(posedge clk);
        #4;
        rx_ack_async = 1'b1;
        wait_posedge_sample();
        check(rx_ack_sync, 1'b0, "C13 rx_ack_sync still 0 after one clock");
        wait_posedge_sample();
        check(rx_ack_sync, 1'b1, "C13 rx_ack_sync 1 after two clocks");
        check(host_ready, 1'b1, "C09 host_ready stays high during rx_ack");
        @(negedge clk);
        rx_ack_async = 1'b0;
        repeat (2) wait_posedge_sample();

        // C12: reset after host_ready.
        apply_reset(2);
        check(rst_n_int, 1'b0, "C12 rst_n_int low in reset");
        check(host_ready, 1'b0, "C12 host_ready low in reset");
        release_reset();
        expect_startup_idle();

        // C04: tx_req held high across reset.
        tx_req_async = 1'b1;
        apply_reset(2);
        release_reset();
        repeat (8) begin
            wait_posedge_sample();
            check(host_ready, 1'b0, "C04 host_ready held low while tx_req high");
        end
        check(tx_req_sync, 1'b1, "C04 tx_req_sync follows held request");

        // C08: recovery after held control returns low.
        tx_req_async = 1'b0;
        // two clocks for sync, then first idle; second idle raises ready
        repeat (2) begin
            wait_posedge_sample();
            check(host_ready, 1'b0, "C08 host_ready still low during recovery");
        end
        wait_posedge_sample();
        check(host_ready, 1'b1, "C08 host_ready after held tx_req recovers");

        // C05: rx_ack held high across reset.
        rx_ack_async = 1'b1;
        apply_reset(2);
        release_reset();
        repeat (8) begin
            wait_posedge_sample();
            check(host_ready, 1'b0, "C05 host_ready held low while rx_ack high");
        end
        rx_ack_async = 1'b0;
        repeat (4) wait_posedge_sample();
        check(host_ready, 1'b1, "C08 host_ready after held rx_ack recovers");

        // C06: both controls held high across reset.
        tx_req_async = 1'b1;
        rx_ack_async = 1'b1;
        apply_reset(2);
        release_reset();
        repeat (8) begin
            wait_posedge_sample();
            check(host_ready, 1'b0, "C06 host_ready held low while both controls high");
        end
        tx_req_async = 1'b0;
        rx_ack_async = 1'b0;
        repeat (4) wait_posedge_sample();
        check(host_ready, 1'b1, "C08 host_ready after both controls recover");

        // C07: synchronized interruption between the first and second
        // valid idle observations. tx_req is raised when fill completes.
        // Two-flop latency makes tx_req_sync rise on the cycle that would
        // otherwise be the second idle observation.
        apply_reset(2);
        release_reset();
        repeat (4) wait_posedge_sample();
        check(host_ready, 1'b0, "C07 host_ready still low after fill");
        tx_req_async = 1'b1;
        wait_posedge_sample();
        check(host_ready, 1'b0, "C07 host_ready low on first idle");
        check(tx_req_sync, 1'b0, "C07 first idle still visible before sync delay");
        wait_posedge_sample();
        check(tx_req_sync, 1'b1, "C07 synchronized interrupt between idle samples");
        check(host_ready, 1'b0, "C07 host_ready low after idle interrupt");
        repeat (4) begin
            wait_posedge_sample();
            check(host_ready, 1'b0, "C07 host_ready stays low while interrupted");
        end
        tx_req_async = 1'b0;
        repeat (4) wait_posedge_sample();
        check(host_ready, 1'b1, "C07/C08 host_ready after interrupted qualification recovers");

        // Interruption immediately before qualification: raise tx_req
        // during fill so the synchronized high arrives before the first
        // idle observation.
        apply_reset(2);
        release_reset();
        repeat (2) wait_posedge_sample();
        tx_req_async = 1'b1;
        repeat (6) begin
            wait_posedge_sample();
            check(host_ready, 1'b0, "pre-qualification interrupt holds host_ready low");
        end
        tx_req_async = 1'b0;
        repeat (4) wait_posedge_sample();
        check(host_ready, 1'b1, "recovery after pre-qualification interrupt");

        // C10: reset during synchronization fill.
        apply_reset(2);
        release_reset();
        repeat (3) wait_posedge_sample();
        check(host_ready, 1'b0, "C10 host_ready low during fill");
        apply_reset(2);
        check(rst_n_int, 1'b0, "C10 reset during fill clears rst_n_int");
        release_reset();
        expect_startup_idle();

        // C11: reset during idle qualification.
        apply_reset(2);
        release_reset();
        repeat (4) wait_posedge_sample();
        check(host_ready, 1'b0, "C11 host_ready low during qualification");
        apply_reset(2);
        check(host_ready, 1'b0, "C11 reset during qualification clears host_ready");
        release_reset();
        expect_startup_idle();

        // C15: repeated reset and startup cycles.
        repeat (3) begin
            apply_reset(2);
            check(host_ready, 1'b0, "C15 host_ready low in repeated reset");
            release_reset();
            expect_startup_idle();
        end

        $display(" checks: %0d", checks);
        $display(" errors: %0d", errors);
        if (errors == 0) begin
            $display(" TEST PASSED");
            $finish;
        end else begin
            $fatal(1, "TEST FAILED with %0d error(s)", errors);
        end
    end
endmodule
