`timescale 1ns/1ps

// Standalone integration bench for host_cdc, host_load_ctrl, and pio_sm.
// Independent of the Tiny Tapeout shell.
//
// Registered observations: pins, pindirs, load_ack, load_wr_stb, run.
// load_complete is a combinational decode of registered nwritten.
// Internal probes of nwritten and imem are identified in the check
// messages that use them.
//
// The continuous monitor samples on negedge, after nonblocking updates
// from the preceding posedge are visible. A legal write strobe is high
// for exactly one of those samples. Storage and acknowledge become
// visible together on the following sample.

module host_load_ctrl_tb;
    localparam int CLK_NS = 20;
    localparam int IMAGE_BYTES = 66;

    logic       clk;
    logic       rst_n;
    logic       req_async;
    logic       rx_ack_async;
    logic [7:0] data_async;

    logic       rst_n_int;
    logic       req_sync;
    logic       rx_ack_sync;
    logic       host_ready;
    logic       load_wr_stb;
    logic       load_ack;
    logic       run;
    logic       load_complete;
    logic       din_ready;
    logic       din_consume;
    logic [3:0] pins;
    logic [3:0] pindirs;
    logic [7:0] isr;
    logic [7:0] rx_data;
    logic       rx_valid;
    logic       rx_read_accept;

    logic [7:0] image [0:IMAGE_BYTES-1];

    int unsigned errors;
    int unsigned checks;
    int unsigned expected_writes;
    int unsigned seed;
    int unsigned mon_strobes;
    int unsigned mon_storage;
    int unsigned mon_handshakes;
    int unsigned mon_stb_width;
    logic        mon_stb_d;
    logic        mon_ack_d;
    logic        mon_req_d;
    logic        mon_run_d;
    logic        mon_rst_d;
    logic [6:0]  mon_nwritten_d;
    logic        mon_pending_strobe;

    host_cdc u_cdc (
        .clk          (clk),
        .rst_n        (rst_n),
        .tx_req_async (req_async),
        .rx_ack_async (rx_ack_async),
        .rst_n_int    (rst_n_int),
        .tx_req_sync  (req_sync),
        .rx_ack_sync  (rx_ack_sync),
        .host_ready   (host_ready)
    );

    host_load_ctrl u_load (
        .clk          (clk),
        .rst_n_int    (rst_n_int),
        .host_ready   (host_ready),
        .req_sync     (req_sync),
        .load_complete(load_complete),
        .tx_accept    (1'b0),
        .load_wr_stb  (load_wr_stb),
        .host_ack     (load_ack),
        .run          (run)
    );

    pio_sm #(
        .LOAD_UART_IMAGE(1'b0)
    ) u_pio (
        .clk          (clk),
        .rst_n        (rst_n_int),
        .run          (run),
        .wr_stb       (load_wr_stb),
        .wr_data      (data_async),
        .din          (8'h00),
        .din_valid    (1'b0),
        .pin_in       (4'b0),
        .rx_read      (1'b0),
        .din_ready    (din_ready),
        .din_consume  (din_consume),
        .pins         (pins),
        .pindirs      (pindirs),
        .isr          (isr),
        .rx_data      (rx_data),
        .rx_valid     (rx_valid),
        .rx_read_accept(rx_read_accept),
        .load_complete(load_complete)
    );

    wire _unused = &{din_ready, din_consume, isr, rx_data, rx_valid, rx_read_accept,
                     rx_ack_sync, 1'b0};

    cdc_startup_chk u_cdc_chk (
        .clk(clk), .rst_n(rst_n), .rst_n_int(rst_n_int),
        .tx_req_async(req_async), .rx_ack_async(rx_ack_async),
        .tx_req_sync(req_sync), .rx_ack_sync(rx_ack_sync),
        .host_ready(host_ready), .load_wr_stb(load_wr_stb),
        .tx_accept(1'b0), .rx_read_accept(rx_read_accept)
    );
    load_exec_chk u_load_chk (
        .clk(clk), .rst_n_int(rst_n_int), .host_ready(host_ready),
        .req_sync(req_sync), .load_wr_stb(load_wr_stb), .host_ack(load_ack),
        .run(run), .load_complete(load_complete), .nwritten(u_pio.nwritten),
        .tx_full(1'b0), .tx_accept(1'b0), .pc(u_pio.pc), .tick(u_pio.tick)
    );
    pio_exec_chk u_pio_chk (
        .clk(clk), .rst_n(rst_n_int), .run(run),
        .div_reg(u_pio.div_reg), .div_lim(u_pio.div_lim), .div_cnt(u_pio.div_cnt),
        .tick(u_pio.tick), .use_prep(u_pio.use_prep), .pc(u_pio.pc),
        .x_reg(u_pio.x_reg), .osr(u_pio.osr), .isr(isr), .pins(pins),
        .pindirs(pindirs), .hold(u_pio.hold), .rx_data(rx_data),
        .rx_valid(rx_valid), .din_valid(1'b0), .din_consume(din_consume),
        .take_din(u_pio.take_din)
    );

    initial clk = 1'b0;
    always #(CLK_NS/2) clk <= ~clk;

    initial begin
        #(20ms);
        $fatal(1, "Watchdog timeout at %0t", $time);
    end

    task automatic check(input logic cond, input string what);
        checks++;
        if (!cond) begin
            errors++;
            $display("ERROR @%0t: %s", $time, what);
            if (errors >= 30) $fatal(1, "Too many errors");
        end
    endtask

    task automatic mon_fail(input string what);
        errors++;
        $display("MONITOR @%0t: %s", $time, what);
        if (errors >= 30) $fatal(1, "Too many errors");
    endtask

    task automatic monitor_reset_epoch();
        mon_strobes = 0;
        mon_storage = 0;
        mon_handshakes = 0;
        mon_stb_width = 0;
        mon_stb_d = 1'b0;
        mon_ack_d = 1'b0;
        mon_req_d = 1'b0;
        mon_run_d = 1'b0;
        mon_nwritten_d = 7'd0;
        mon_pending_strobe = 1'b0;
    endtask

    task automatic monitor_tick();
        logic [6:0] nwritten_now;
        nwritten_now = u_pio.nwritten;

        if (!rst_n_int) begin
            if (load_wr_stb || load_ack || run) begin
                mon_fail("reset outputs not idle");
            end
            monitor_reset_epoch();
            mon_rst_d = 1'b0;
            return;
        end

        if (!mon_rst_d) begin
            monitor_reset_epoch();
        end
        mon_rst_d = 1'b1;

        if (!host_ready) begin
            if (load_wr_stb) mon_fail("write strobe before startup qualification");
            if (load_ack) mon_fail("acknowledge before startup qualification");
            if (run) mon_fail("run before startup qualification");
            if (nwritten_now != 7'd0) mon_fail("storage before startup qualification");
        end

        if (load_wr_stb) begin
            mon_stb_width++;
            if (mon_stb_d) mon_fail("write strobe wider than one clock");
            if (!host_ready) mon_fail("write strobe before host_ready");
            if (run) mon_fail("load strobe during execution");
            mon_strobes++;
            mon_pending_strobe = 1'b1;
        end else begin
            mon_stb_width = 0;
        end

        if (nwritten_now != mon_nwritten_d) begin
            if (nwritten_now != (mon_nwritten_d + 7'd1)) begin
                mon_fail($sformatf("nwritten jumped from %0d to %0d",
                                   mon_nwritten_d, nwritten_now));
            end
            if (!mon_pending_strobe) begin
                mon_fail("storage without a preceding write strobe");
            end
            mon_storage++;
            mon_pending_strobe = 1'b0;
        end else if (mon_pending_strobe && !load_wr_stb) begin
            mon_fail("write strobe produced no storage");
        end

        if (load_ack && !mon_ack_d) begin
            if (nwritten_now == 7'd0 || nwritten_now == mon_nwritten_d) begin
                mon_fail("acknowledge preceded storage");
            end
            if (nwritten_now != mon_storage[6:0]) begin
                mon_fail("acknowledge without matching storage count");
            end
        end

        if (mon_ack_d && mon_req_d && req_sync && !load_ack) begin
            mon_fail("acknowledge withdrawn while synchronized request still high");
        end

        if (load_ack && run) begin
            mon_fail("load acknowledge during execution");
        end

        if (mon_ack_d && !load_ack) begin
            if (req_sync) begin
                mon_fail("handshake completed while synchronized request still high");
            end else begin
                mon_handshakes++;
            end
        end

        if (run && (mon_handshakes < 66)) begin
            mon_fail("execution before completion of the 66th handshake");
        end
        if (run && !load_complete) begin
            mon_fail("run without load_complete");
        end
        if (!run && mon_run_d) begin
            mon_fail("run dropped without reset");
        end

        mon_stb_d = load_wr_stb;
        mon_ack_d = load_ack;
        mon_req_d = req_sync;
        mon_run_d = run;
        mon_nwritten_d = nwritten_now;
    endtask

    initial begin
        monitor_reset_epoch();
        mon_rst_d = 1'b0;
        forever begin
            @(negedge clk);
            monitor_tick();
        end
    end

    task automatic wait_clks(input int unsigned n);
        repeat (n) @(negedge clk);
    endtask

    task automatic wait_ready();
        int unsigned guard;
        guard = 0;
        while (!host_ready) begin
            @(negedge clk);
            guard++;
            if (guard > 40) $fatal(1, "host_ready timeout");
        end
    endtask

    task automatic wait_ack(input logic level);
        int unsigned guard;
        guard = 0;
        while (load_ack !== level) begin
            @(negedge clk);
            guard++;
            if (guard > 40) $fatal(1, "load_ack timeout waiting for %0b", level);
        end
    endtask

    task automatic wait_strobe();
        int unsigned guard;
        guard = 0;
        while (!load_wr_stb) begin
            @(negedge clk);
            guard++;
            if (guard > 40) $fatal(1, "write strobe timeout");
        end
    endtask

    task automatic apply_reset();
        rst_n = 1'b0;
        req_async = 1'b0;
        rx_ack_async = 1'b0;
        data_async = 8'h00;
        wait_clks(3);
        check(rst_n_int === 1'b0, "rst_n_int low in reset");
        check(run === 1'b0, "run low in reset");
        check(load_complete === 1'b0, "load_complete low in reset");
        expected_writes = 0;
    endtask

    task automatic apply_reset_hold_controls();
        rst_n = 1'b0;
        wait_clks(3);
        check(rst_n_int === 1'b0, "rst_n_int low in held-control reset");
        check(req_async === 1'b1, "request remained high across reset assertion");
        check(rx_ack_async === 1'b1, "rx_ack remained high across reset assertion");
        check(run === 1'b0, "run low in held-control reset");
        expected_writes = 0;
    endtask

    task automatic release_and_ready();
        @(negedge clk);
        rst_n = 1'b1;
        wait_ready();
        check(run === 1'b0, "run low after startup");
        check(load_ack === 1'b0, "ack low after startup");
    endtask

    task automatic load_byte(
        input logic [7:0] value,
        input int unsigned hold_clks,
        input int unsigned offset_ns
    );
        data_async = value;
        case (offset_ns)
            1: #1;
            2: #2;
            3: #3;
            4: #4;
            5: #5;
            6: #6;
            7: #7;
            default: #3;
        endcase
        req_async = 1'b1;
        wait_ack(1'b1);
        check(u_pio.nwritten == 7'(expected_writes + 1),
              $sformatf("probe nwritten after ack, expected %0d got %0d",
                        expected_writes + 1, u_pio.nwritten));
        check(mon_storage == expected_writes + 1,
              "monitor storage count after acknowledge");
        expected_writes++;
        wait_clks(hold_clks);
        check(load_ack === 1'b1, "ack held while request held");
        req_async = 1'b0;
        wait_ack(1'b0);
        #(3);
    endtask

    task automatic fill_div_image(input logic [15:0] divider);
        int i;
        image[0] = divider[7:0];
        image[1] = divider[15:8];
        image[2] = 8'h21; // set pindirs, 1
        image[3] = 8'h20;
        for (i = 4; i < IMAGE_BYTES; i++) image[i] = 8'h00;
    endtask

    task automatic fill_word31_image(input logic [15:0] divider);
        int i;
        image[0] = divider[7:0];
        image[1] = divider[15:8];
        image[2] = 8'h2f; // set pindirs, 15
        image[3] = 8'h20;
        image[4] = 8'h1f; // jmp 31
        image[5] = 8'h00;
        for (i = 6; i < 64; i++) image[i] = 8'h00;
        image[64] = 8'h05; // set pins, 5 at word 31
        image[65] = 8'h20;
    endtask

    task automatic load_current_image(input int unsigned hold_clks);
        int i;
        for (i = 0; i < IMAGE_BYTES; i++) begin
            load_byte(image[i], hold_clks, 3);
        end
    endtask

    task automatic wait_run();
        int unsigned guard;
        guard = 0;
        while (!run) begin
            @(negedge clk);
            guard++;
            if (guard > 40) $fatal(1, "run timeout");
        end
    endtask

    task automatic check_first_tick(input int unsigned divider, input string tag);
        int unsigned clocks;
        int unsigned expect_clocks;
        logic [3:0] dirs_at_run;
        wait_run();
        dirs_at_run = pindirs;
        check(dirs_at_run == 4'd0, {tag, " no execution on run-entry sample"});
        check(load_complete === 1'b1, {tag, " load_complete remains high"});
        clocks = 0;
        expect_clocks = (divider <= 1) ? 1 : divider;
        while (pindirs == 4'd0) begin
            @(negedge clk);
            clocks++;
            if (clocks > (expect_clocks + 8)) begin
                $fatal(1, "%s first tick timeout", tag);
            end
        end
        check(pindirs == 4'd1, {tag, " first tick set pindirs=1"});
        check(clocks == expect_clocks,
              $sformatf("%s first tick clocks=%0d expected %0d",
                        tag, clocks, expect_clocks));
    endtask

    initial begin
        int unsigned hold_hist [0:4];
        int unsigned offset_hist [1:7];
        int unsigned unique_holds;
        int unsigned unique_offsets;
        int unsigned hold_clks;
        int unsigned offset_ns;
        int i;

        errors = 0;
        checks = 0;
        expected_writes = 0;
        seed = 32'hC0FFEE;
        void'($urandom(seed));
        rst_n = 1'b0;
        req_async = 1'b0;
        rx_ack_async = 1'b0;
        data_async = 8'h00;
        for (i = 0; i < 5; i++) hold_hist[i] = 0;
        for (i = 1; i <= 7; i++) offset_hist[i] = 0;

        $display("==============================================");
        $display(" host_load_ctrl integration bench");
        $display("==============================================");

        // L01: reset and startup qualification.
        apply_reset();
        wait_clks(4);
        check(mon_strobes == 0, "L01 no strobes before qualification");
        release_and_ready();
        check(host_ready === 1'b1, "L01 host_ready");

        // L02: no request, no writes.
        wait_clks(8);
        check(mon_strobes == 0, "L02 no strobes without request");
        check(mon_storage == 0, "L02 no storage without request");
        check(u_pio.nwritten == 7'd0, "L02 probe nwritten remains 0");
        check(run === 1'b0, "L02 run remains low");

        // L03: one request produces exactly one storage write.
        load_byte(8'hA5, 1, 3);
        check(mon_strobes == 1, "L03 exactly one write strobe");
        check(mon_storage == 1, "L03 exactly one storage operation");
        check(mon_handshakes == 1, "L03 exactly one completed handshake");
        check(u_pio.nwritten == 7'd1, "L03 probe nwritten=1");
        check(load_complete === 1'b0, "L03 load_complete still low");

        // L04: request held high for 100 clocks.
        data_async = 8'h5A;
        #(3);
        req_async = 1'b1;
        wait_ack(1'b1);
        expected_writes++;
        wait_clks(100);
        check(mon_strobes == 2, "L04 held request produced one strobe");
        check(mon_storage == 2, "L04 held request stored once");
        check(u_pio.nwritten == 7'd2, "L04 probe nwritten=2");
        req_async = 1'b0;
        wait_ack(1'b0);

        // L05/L06: consecutive identical bytes and back-to-back handshakes.
        load_byte(8'h11, 0, 2);
        load_byte(8'h11, 0, 2);
        check(mon_storage == 4, "L05/L06 four storage operations so far");
        check(u_pio.imem[0][7:0] == 8'h11, "L05 probe identical low byte stored");

        // L07: reset during a partial image.
        apply_reset();
        release_and_ready();
        load_byte(8'h02, 1, 3);
        load_byte(8'h00, 1, 3);
        apply_reset();
        check(u_pio.nwritten == 7'd0, "L07 probe nwritten cleared by reset");
        check(mon_storage == 0, "L07 monitor epoch cleared by reset");
        release_and_ready();

        // L08: exactly 65 stored bytes, execution disabled.
        fill_div_image(2);
        for (i = 0; i < 65; i++) load_byte(image[i], 0, 3);
        check(u_pio.nwritten == 7'd65, "L08 probe nwritten=65");
        check(load_complete === 1'b0, "L08 load_complete low at 65");
        wait_clks(12);
        check(run === 1'b0, "L08 run low at 65");
        check(pindirs == 4'd0, "L08 no execution at 65");

        // L09: storage of byte 66 while request stays high.
        data_async = image[65];
        #(3);
        req_async = 1'b1;
        wait_ack(1'b1);
        expected_writes++;
        check(u_pio.nwritten == 7'd66, "L09 probe nwritten=66");
        check(load_complete === 1'b1, "L09 load_complete rose on final storage");
        for (i = 0; i < 20; i++) begin
            @(negedge clk);
            check(load_ack === 1'b1, "L09 load_ack remains high while request held");
            check(load_complete === 1'b1, "L09 load_complete remains high");
            check(run === 1'b0, "L09 run remains low while final request held");
            check(load_wr_stb === 1'b0, "L09 no additional write strobe");
            check(u_pio.nwritten == 7'd66, "L09 probe nwritten remains 66");
            check(pindirs == 4'd0, "L09 no execution while final request held");
        end
        check(mon_strobes == 66, "L09 exactly 66 strobes");
        check(mon_storage == 66, "L09 exactly 66 storage operations");

        // L10: final handshake completion and run assertion.
        req_async = 1'b0;
        wait_ack(1'b0);
        wait_run();
        check(run === 1'b1, "L10 run asserted after final handshake");
        check(mon_handshakes == 66, "L10 66th handshake completed");
        check(pindirs == 4'd0, "L10 no execution on completion sample");
        check_first_tick(2, "L10");

        // L11: no additional load writes after run.
        data_async = 8'hFF;
        #(3);
        req_async = 1'b1;
        for (i = 0; i < 12; i++) begin
            @(negedge clk);
            check(load_wr_stb === 1'b0, "L11 no load strobe during execution");
            check(load_ack === 1'b0, "L11 no load acknowledge during execution");
            check(u_pio.nwritten == 7'd66, "L11 probe nwritten stays 66");
        end
        check(mon_strobes == 66, "L11 monitor saw no extra strobes");
        check(mon_storage == 66, "L11 monitor saw no extra storage");
        req_async = 1'b0;
        wait_clks(4);

        // L13: divider 2 first execution tick.
        apply_reset();
        release_and_ready();
        fill_div_image(2);
        load_current_image(0);
        wait_run();
        check_first_tick(2, "L13");

        // L12: divider 1 first execution tick.
        apply_reset();
        release_and_ready();
        fill_div_image(1);
        load_current_image(0);
        wait_run();
        check_first_tick(1, "L12");

        // L14: divider 434 first execution tick.
        apply_reset();
        release_and_ready();
        fill_div_image(434);
        load_current_image(0);
        wait_run();
        check_first_tick(434, "L14");

        // L15: execute a program reaching address 31.
        apply_reset();
        release_and_ready();
        fill_word31_image(2);
        load_current_image(0);
        wait_run();
        begin
            int unsigned guard;
            guard = 0;
            while (!((pindirs == 4'd15) && (pins == 4'd5))) begin
                @(negedge clk);
                guard++;
                if (guard > 40) $fatal(1, "L15 word 31 timeout pins=%0d dirs=%0d", pins, pindirs);
            end
        end
        check(pins == 4'd5 && pindirs == 4'd15, "L15 reached word 31 pins=5");

        // L16: reset during each load handshake phase.
        apply_reset();
        release_and_ready();
        data_async = 8'hC3;
        #(3);
        req_async = 1'b1;
        wait_clks(1);
        apply_reset();
        release_and_ready();
        check(u_pio.nwritten == 7'd0, "L16 probe reset before ack");

        data_async = 8'hC3;
        #(3);
        req_async = 1'b1;
        wait_ack(1'b1);
        apply_reset();
        release_and_ready();
        check(u_pio.nwritten == 7'd0, "L16 probe reset while ack high");

        load_byte(8'h01, 0, 3);
        data_async = 8'h02;
        #(3);
        req_async = 1'b1;
        wait_ack(1'b1);
        req_async = 1'b0;
        @(negedge clk);
        apply_reset();
        release_and_ready();
        check(u_pio.nwritten == 7'd0, "L16 probe reset during return-to-idle");

        // L17: controls held across reset assertion and release.
        req_async = 1'b1;
        rx_ack_async = 1'b1;
        apply_reset_hold_controls();
        @(negedge clk);
        rst_n = 1'b1;
        check(req_async === 1'b1, "L17 request remained high across reset release");
        check(rx_ack_async === 1'b1, "L17 rx_ack remained high across reset release");
        wait_clks(12);
        check(host_ready === 1'b0, "L17 host_ready low while controls held");
        check(mon_strobes == 0, "L17 no strobes while controls held");
        check(mon_storage == 0, "L17 no storage while controls held");
        check(load_ack === 1'b0, "L17 ack low while controls held");
        req_async = 1'b0;
        rx_ack_async = 1'b0;
        wait_ready();
        load_byte(8'h5A, 0, 3);
        check(mon_storage == 1, "L17 recovery load stored one byte");

        // L18: randomized legal request timing and hold times.
        apply_reset();
        release_and_ready();
        fill_div_image(2);
        unique_holds = 0;
        unique_offsets = 0;
        for (i = 0; i < IMAGE_BYTES; i++) begin
            hold_clks = $urandom() % 5;
            offset_ns = 1 + ($urandom() % 7);
            hold_hist[hold_clks]++;
            offset_hist[offset_ns]++;
            load_byte(image[i], hold_clks, offset_ns);
        end
        for (i = 0; i < 5; i++) if (hold_hist[i] != 0) unique_holds++;
        for (i = 1; i <= 7; i++) if (offset_hist[i] != 0) unique_offsets++;
        $display(" L18 unique hold durations: %0d", unique_holds);
        $display(" L18 unique request offsets: %0d", unique_offsets);
        $display(" L18 hold histogram: %0d %0d %0d %0d %0d",
                 hold_hist[0], hold_hist[1], hold_hist[2], hold_hist[3], hold_hist[4]);
        $display(" L18 offset histogram: %0d %0d %0d %0d %0d %0d %0d",
                 offset_hist[1], offset_hist[2], offset_hist[3], offset_hist[4],
                 offset_hist[5], offset_hist[6], offset_hist[7]);
        check(unique_holds >= 3, "L18 hold randomization produced diversity");
        check(unique_offsets >= 3, "L18 offset randomization produced diversity");
        wait_run();
        check(mon_storage == 66, "L18 66 storage operations with random timing");
        check(load_complete === 1'b1, "L18 load_complete after random load");
        check_first_tick(2, "L18");

        // L19: reset during a pending write strobe.
        apply_reset();
        release_and_ready();
        data_async = 8'h3C;
        #(3);
        req_async = 1'b1;
        wait_strobe();
        check(load_wr_stb === 1'b1, "L19 strobe visible before storage edge");
        check(u_pio.nwritten == 7'd0, "L19 probe storage has not occurred yet");
        rst_n = 1'b0;
        wait_clks(3);
        check(u_pio.nwritten == 7'd0, "L19 probe pending write aborted");
        check(load_ack === 1'b0, "L19 ack cleared by reset");
        req_async = 1'b0;
        release_and_ready();
        load_byte(8'hA5, 0, 3);
        check(mon_storage == 1, "L19 fresh load works after aborted strobe");

        // L20: divider zero behaves as divider one.
        apply_reset();
        release_and_ready();
        fill_div_image(0);
        load_current_image(0);
        wait_run();
        check_first_tick(0, "L20");

        $display(" checks: %0d", checks);
        $display(" errors: %0d", errors);
        $display(" monitor strobes/storage/handshakes: %0d %0d %0d",
                 mon_strobes, mon_storage, mon_handshakes);
        if (errors == 0) begin
            $display(" TEST PASSED");
            $finish;
        end else begin
            $fatal(1, "TEST FAILED with %0d error(s)", errors);
        end
    end
endmodule
