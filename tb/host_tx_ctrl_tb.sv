`timescale 1ns/1ps

// Internal H4 integration bench for host_cdc, host_load_ctrl, host_tx_ctrl
// and pio_sm. Hierarchical probes are confined to this bench.
//
// The scoreboard derives acceptance from registered pre-edge handshake and
// occupancy state, and counts every asserted din_ready cycle as a consume
// observation. Payload checks use the committed OSR byte of the current
// directed programs. Those programs leave the pulled byte in OSR; that is
// not a universal OSR invariant for arbitrary programs that shift after pull.
// The scoreboard does not use tx_accept or din_consume as the sole oracle.

module host_tx_ctrl_tb;
    localparam int CLK_NS = 20;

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
    logic       host_ack;
    logic       run;
    logic       tx_accept;
    logic [7:0] tx_data;
    logic       tx_full;
    logic       load_complete;
    logic       din_ready;
    logic       din_consume;
    logic [3:0] pins;
    logic [3:0] pindirs;
    logic [7:0] isr;
    logic [7:0] rx_data;
    logic       rx_valid;
    logic       rx_read_accept;

    int unsigned errors;
    int unsigned checks;
    int unsigned sb_accepted;
    int unsigned sb_consumed;
    int unsigned sb_occ;
    logic [7:0]  sb_accept_q [0:31];
    logic [7:0]  sb_consume_q [0:31];
    int unsigned sb_accept_n;
    int unsigned sb_consume_n;
    logic        sb_ack_d;
    logic        sb_full_d;
    logic        sb_req_d;
    logic        sb_run_d;
    logic        sb_readyhost_d;
    logic [7:0]  sb_ui_d;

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
        .tx_accept    (tx_accept),
        .load_wr_stb  (load_wr_stb),
        .host_ack     (host_ack),
        .run          (run)
    );

    host_tx_ctrl u_tx (
        .clk        (clk),
        .rst_n_int  (rst_n_int),
        .host_ready (host_ready),
        .run        (run),
        .req_sync   (req_sync),
        .host_ack   (host_ack),
        .ui_in      (data_async),
        .din_consume(din_consume),
        .tx_accept  (tx_accept),
        .tx_data    (tx_data),
        .tx_full    (tx_full)
    );

    pio_sm #(
        .LOAD_UART_IMAGE(1'b0)
    ) u_pio (
        .clk          (clk),
        .rst_n        (rst_n_int),
        .run          (run),
        .wr_stb       (load_wr_stb),
        .wr_data      (data_async),
        .din          (tx_data),
        .din_valid    (tx_full),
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

    wire _unused = &{isr, rx_data, rx_valid, rx_read_accept, rx_ack_sync, pins, pindirs, 1'b0};

    cdc_startup_chk u_cdc_chk (
        .clk(clk), .rst_n(rst_n), .rst_n_int(rst_n_int),
        .tx_req_async(req_async), .rx_ack_async(rx_ack_async),
        .tx_req_sync(req_sync), .rx_ack_sync(rx_ack_sync),
        .host_ready(host_ready), .load_wr_stb(load_wr_stb),
        .tx_accept(tx_accept), .rx_read_accept(rx_read_accept)
    );
    load_exec_chk u_load_chk (
        .clk(clk), .rst_n_int(rst_n_int), .host_ready(host_ready),
        .req_sync(req_sync), .load_wr_stb(load_wr_stb), .host_ack(host_ack),
        .run(run), .load_complete(load_complete), .nwritten(u_pio.nwritten),
        .tx_full(tx_full), .tx_accept(tx_accept), .pc(u_pio.pc), .tick(u_pio.tick)
    );
    tx_buf_chk u_tx_chk (
        .clk(clk), .rst_n_int(rst_n_int), .host_ready(host_ready), .run(run),
        .req_sync(req_sync), .host_ack(host_ack), .ui_in(data_async),
        .tx_accept(tx_accept), .tx_data(tx_data), .tx_full(tx_full),
        .din_valid(tx_full), .din_consume(din_consume), .din_ready(din_ready),
        .tick(u_pio.tick), .take_din(u_pio.take_din), .use_prep(u_pio.use_prep)
    );
    pio_exec_chk u_pio_chk (
        .clk(clk), .rst_n(rst_n_int), .run(run),
        .div_reg(u_pio.div_reg), .div_lim(u_pio.div_lim), .div_cnt(u_pio.div_cnt),
        .tick(u_pio.tick), .use_prep(u_pio.use_prep), .pc(u_pio.pc),
        .x_reg(u_pio.x_reg), .osr(u_pio.osr), .isr(isr), .pins(pins),
        .pindirs(pindirs), .hold(u_pio.hold), .rx_data(rx_data),
        .rx_valid(rx_valid), .din_valid(tx_full), .din_consume(din_consume),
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
            if (errors >= 40) $fatal(1, "Too many errors");
        end
    endtask

    task automatic sb_reset();
        sb_accepted = 0;
        sb_consumed = 0;
        sb_occ = 0;
        sb_accept_n = 0;
        sb_consume_n = 0;
        sb_ack_d = 1'b0;
        sb_full_d = 1'b0;
        sb_req_d = 1'b0;
        sb_run_d = 1'b0;
        sb_readyhost_d = 1'b0;
        sb_ui_d = 8'h00;
    endtask

    task automatic sb_fail(input string what);
        errors++;
        $display("SCOREBOARD @%0t: %s", $time, what);
        if (errors >= 40) $fatal(1, "Too many errors");
    endtask

    // Sample registered state after the preceding posedge. Expected accept
    // uses the previous registered handshake/occupancy snapshot, not tx_accept.
    task automatic scoreboard_tick();
        logic expect_accept;

        if (!rst_n_int) begin
            if (tx_full || host_ack || tx_accept) begin
                sb_fail("reset TX outputs not idle");
            end
            sb_reset();
            return;
        end

        // Current tx_accept must be low whenever any registered inhibit is
        // already visible. A rising TX acknowledge must follow a previous
        // sample in which those inhibits were clear.
        if (tx_accept && (!host_ready || !run || !req_sync || host_ack || tx_full)) begin
            sb_fail("tx_accept high while a registered inhibit is visible");
        end
        if (host_ack && !sb_ack_d && run) begin
            expect_accept = sb_readyhost_d && sb_run_d && sb_req_d && !sb_ack_d && !sb_full_d;
            if (!expect_accept) begin
                sb_fail("TX acknowledge rose without a legal previous accept window");
            end
        end
        if (din_consume && !(run && u_pio.tick && u_pio.take_din)) begin
            sb_fail("din_consume high without run && tick && take_din");
        end
        if (run && u_pio.tick && u_pio.take_din && !din_consume) begin
            sb_fail("consume expression high without din_consume");
        end
        if (!u_pio.tick && din_consume) begin
            sb_fail("preview or non-tick cycle produced din_consume");
        end
        if (din_consume && !tx_full) begin
            sb_fail("consume while TX buffer empty");
        end
        if (tx_accept && din_consume) begin
            sb_fail("same-edge consume and replacement");
        end

        if (host_ack && !sb_ack_d && run) begin
            if (!sb_full_d && tx_full && (tx_data == sb_ui_d)) begin
                sb_accepted++;
                sb_occ++;
                sb_accept_q[sb_accept_n] = tx_data;
                sb_accept_n++;
            end else begin
                sb_fail("TX acknowledge rose without a newly stored byte");
            end
        end

        // din_ready is the delayed consume observation. Count every asserted
        // cycle, not only the rising transition. The directed programs leave
        // the consumed byte in OSR; programs that immediately shift after
        // pull would need a different payload observation.
        if (din_ready) begin
            sb_consumed++;
            if (sb_occ == 0) begin
                sb_fail("consume observed with empty scoreboard occupancy");
            end else begin
                sb_occ--;
            end
            sb_consume_q[sb_consume_n] = u_pio.osr;
            if (sb_consume_n < sb_accept_n && u_pio.osr !== sb_accept_q[sb_consume_n]) begin
                sb_fail($sformatf("consumed 0x%02h expected 0x%02h",
                                  u_pio.osr, sb_accept_q[sb_consume_n]));
            end
            sb_consume_n++;
        end

        if (sb_occ > 1) sb_fail("occupancy exceeded one");
        if ((sb_accepted - sb_consumed) != sb_occ) begin
            sb_fail("accepted minus consumed does not equal occupancy");
        end
        if (tx_full != sb_occ[0]) begin
            sb_fail($sformatf("tx_full=%0b scoreboard occ=%0d", tx_full, sb_occ));
        end

        sb_ack_d = host_ack;
        sb_full_d = tx_full;
        sb_req_d = req_sync;
        sb_run_d = run;
        sb_readyhost_d = host_ready;
        sb_ui_d = data_async;
    endtask

    initial begin
        sb_reset();
        forever begin
            @(negedge clk);
            scoreboard_tick();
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
        while (host_ack !== level) begin
            @(negedge clk);
            guard++;
            if (guard > 80) $fatal(1, "host_ack timeout waiting for %0b", level);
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

    task automatic apply_reset();
        rst_n = 1'b0;
        req_async = 1'b0;
        rx_ack_async = 1'b0;
        data_async = 8'h00;
        wait_clks(3);
        check(rst_n_int === 1'b0, "rst_n_int low in reset");
        check(tx_full === 1'b0, "tx_full cleared by reset");
        check(host_ack === 1'b0, "host_ack cleared by reset");
        check(run === 1'b0, "run cleared by reset");
    endtask

    task automatic release_and_ready();
        @(negedge clk);
        rst_n = 1'b1;
        wait_ready();
        check(run === 1'b0, "run low after startup");
        check(host_ack === 1'b0, "ack low after startup");
        check(tx_full === 1'b0, "TX empty after startup");
    endtask

    task automatic load_byte(input logic [7:0] value);
        data_async = value;
        #(3);
        req_async = 1'b1;
        wait_ack(1'b1);
        req_async = 1'b0;
        wait_ack(1'b0);
        #(3);
    endtask

    task automatic load_image(input logic [15:0] divider, input logic [15:0] words [0:31]);
        int i;
        load_byte(divider[7:0]);
        load_byte(divider[15:8]);
        for (i = 0; i < 32; i++) begin
            load_byte(words[i][7:0]);
            load_byte(words[i][15:8]);
        end
        wait_run();
    endtask

    task automatic tx_byte(input logic [7:0] value, input int unsigned hold_clks);
        data_async = value;
        #(3);
        req_async = 1'b1;
        wait_ack(1'b1);
        check(tx_full === 1'b1, "TX full after storage accept");
        check(tx_data === value, "TX data matches accepted payload");
        wait_clks(hold_clks);
        check(host_ack === 1'b1, "ack held while request held");
        req_async = 1'b0;
        wait_ack(1'b0);
        #(3);
    endtask

    task automatic fill_pull_image(output logic [15:0] words [0:31]);
        int i;
        words[0] = 16'h6000; // pull
        words[1] = 16'h0000; // jmp 0
        for (i = 2; i < 32; i++) words[i] = 16'h0000;
    endtask

    task automatic fill_double_pull_image(output logic [15:0] words [0:31]);
        int i;
        words[0] = 16'h6000; // pull
        words[1] = 16'h6000; // pull
        words[2] = 16'h0000; // jmp 0
        for (i = 3; i < 32; i++) words[i] = 16'h0000;
    endtask

    task automatic fill_preview_image(output logic [15:0] words [0:31]);
        int i;
        words[0] = 16'h2700; // set pins, 0 [7]
        words[1] = 16'h6000; // pull
        words[2] = 16'h0001; // jmp 1
        for (i = 3; i < 32; i++) words[i] = 16'h0000;
    endtask

    task automatic fill_uart_image(output logic [15:0] words [0:31]);
        int i;
        words[0] = 16'h2021;
        words[1] = 16'h6000;
        words[2] = 16'h2000;
        words[3] = 16'h2047;
        words[4] = 16'h4000;
        words[5] = 16'h0044;
        words[6] = 16'h2001;
        words[7] = 16'h0001;
        for (i = 8; i < 32; i++) words[i] = 16'h0000;
    endtask

    initial begin
        logic [15:0] words [0:31];
        int unsigned accepted_before;
        int unsigned consumed_before;
        int i;

        errors = 0;
        checks = 0;
        rst_n = 1'b0;
        req_async = 1'b0;
        rx_ack_async = 1'b0;
        data_async = 8'h00;

        $display("==============================================");
        $display(" host_tx_ctrl integration bench");
        $display("==============================================");

        apply_reset();
        rst_n = 1'b1;
        req_async = 1'b1;
        data_async = 8'hA5;
        wait_clks(4);
        check(host_ready === 1'b0, "T01 host_ready low while request held at release");
        check(host_ack === 1'b0, "T01 no acknowledge before startup qualification");
        check(tx_full === 1'b0, "T01 no TX capture before startup qualification");
        req_async = 1'b0;
        wait_ready();

        fill_pull_image(words);
        load_image(16'd2, words);
        check(run === 1'b1, "T02 run after load");
        check(tx_full === 1'b0, "T02 TX empty at execution start");
        check(u_pio.nwritten == 7'd66, "T02 probe nwritten=66");

        // Empty-buffer pull stall.
        wait_clks(8);
        check(tx_full === 1'b0, "T03 pull stall leaves TX empty");
        check(din_ready === 1'b0, "T03 no din_ready while stalled");
        check(u_pio.pc == 5'd0, "T03 probe pc remains at pull");

        // Empty-buffer acceptance and consume.
        accepted_before = sb_accepted;
        consumed_before = sb_consumed;
        tx_byte(8'h3C, 1);
        check(sb_accepted == accepted_before + 1, "T04 scoreboard accepted one byte");
        begin
            int unsigned guard;
            guard = 0;
            while (sb_consumed == consumed_before) begin
                @(negedge clk);
                guard++;
                if (guard > 20) $fatal(1, "T04 consume timeout");
            end
        end
        check(u_pio.osr == 8'h3C, "T04 probe osr received 0x3C");
        check(tx_full === 1'b0, "T04 occupancy cleared after consume");
        check(sb_occ == 0, "T04 scoreboard occupancy cleared");

        // Held request beyond consumption must not accept a second byte.
        data_async = 8'h5A;
        #(3);
        req_async = 1'b1;
        wait_ack(1'b1);
        accepted_before = sb_accepted;
        begin
            int unsigned guard;
            guard = 0;
            while (tx_full) begin
                @(negedge clk);
                guard++;
                if (guard > 20) $fatal(1, "T05 consume timeout");
            end
        end
        wait_clks(8);
        check(host_ack === 1'b1, "T05 ack remains high while request held");
        check(tx_full === 1'b0, "T05 held request did not refill after consume");
        check(sb_accepted == accepted_before, "T05 no duplicate acceptance");
        req_async = 1'b0;
        wait_ack(1'b0);

        // Full-buffer backpressure and first permitted refill edge.
        apply_reset();
        release_and_ready();
        fill_preview_image(words);
        load_image(16'd4, words);
        data_async = 8'h11;
        #(3);
        req_async = 1'b1;
        wait_ack(1'b1);
        check(tx_full === 1'b1, "T06 first byte buffered");
        req_async = 1'b0;
        wait_ack(1'b0);
        check(tx_full === 1'b1, "T06 first byte still buffered after handshake");
        data_async = 8'h22;
        #(3);
        req_async = 1'b1;
        wait_clks(2);
        check(host_ack === 1'b0, "T06 pending request withheld while full");
        check(tx_data === 8'h11, "T06 full buffer not overwritten");
        check(tx_full === 1'b1, "T06 occupancy remains full during backpressure");
        begin
            int unsigned guard;
            logic seen_consume;
            seen_consume = 1'b0;
            guard = 0;
            while (!seen_consume) begin
                @(negedge clk);
                if (din_consume) seen_consume = 1'b1;
                guard++;
                if (guard > 80) $fatal(1, "T06 consume timeout");
            end
            // Consume is visible on this negedge. The next rising edge is the
            // first permitted refill edge.
            @(negedge clk);
            check(tx_full === 1'b0, "T06 occupancy cleared on consume edge");
            @(negedge clk);
            check(tx_full === 1'b1, "T06 refill accepted on the following edge");
            check(tx_data === 8'h22, "T06 refill payload");
            check(host_ack === 1'b1, "T06 refill acknowledge");
        end
        req_async = 1'b0;
        wait_ack(1'b0);

        // Identical consecutive payloads.
        apply_reset();
        release_and_ready();
        fill_pull_image(words);
        load_image(16'd2, words);
        tx_byte(8'h77, 0);
        begin
            int unsigned guard;
            guard = 0;
            while (tx_full) begin
                @(negedge clk);
                guard++;
                if (guard > 20) $fatal(1, "T07 first identical consume timeout");
            end
        end
        tx_byte(8'h77, 0);
        begin
            int unsigned guard;
            guard = 0;
            while (tx_full) begin
                @(negedge clk);
                guard++;
                if (guard > 20) $fatal(1, "T07 second identical consume timeout");
            end
        end
        check(sb_consume_n >= 2, "T07 two identical bytes consumed");
        check(sb_consume_q[sb_consume_n-2] == 8'h77, "T07 first identical payload");
        check(sb_consume_q[sb_consume_n-1] == 8'h77, "T07 second identical payload");

        // Divider 1 consecutive pulls: second pull stalls until a new byte.
        apply_reset();
        release_and_ready();
        fill_double_pull_image(words);
        load_image(16'd1, words);
        tx_byte(8'hA1, 0);
        begin
            int unsigned guard;
            guard = 0;
            while (u_pio.osr !== 8'hA1) begin
                @(negedge clk);
                guard++;
                if (guard > 20) $fatal(1, "T08 first divider-1 pull timeout");
            end
        end
        wait_clks(3);
        check(u_pio.osr == 8'hA1, "T08 second pull did not reuse the first byte");
        check(tx_full === 1'b0, "T08 buffer empty while second pull stalls");
        tx_byte(8'hB2, 0);
        begin
            int unsigned guard;
            guard = 0;
            while (u_pio.osr !== 8'hB2) begin
                @(negedge clk);
                guard++;
                if (guard > 20) $fatal(1, "T08 second divider-1 pull timeout");
            end
        end
        check(u_pio.osr == 8'hB2, "T08 second pull consumed the new byte");

        // Divider >1 speculative preview must not clear occupancy.
        apply_reset();
        release_and_ready();
        fill_preview_image(words);
        load_image(16'd4, words);
        tx_byte(8'hC3, 0);
        check(tx_full === 1'b1, "T09 byte present before preview");
        begin
            int unsigned guard;
            logic saw_preview_take;
            saw_preview_take = 1'b0;
            guard = 0;
            while (!din_consume) begin
                @(negedge clk);
                if (u_pio.take_din && !u_pio.tick) begin
                    saw_preview_take = 1'b1;
                    check(tx_full === 1'b1, "T09 preview take_din did not clear occupancy");
                    check(din_consume === 1'b0, "T09 preview did not raise din_consume");
                end
                guard++;
                if (guard > 80) $fatal(1, "T09 consume timeout");
            end
            check(saw_preview_take === 1'b1, "T09 observed speculative preview take_din");
        end

        // Data arriving between preview and consuming tick.
        apply_reset();
        release_and_ready();
        fill_preview_image(words);
        load_image(16'd4, words);
        begin
            int unsigned guard;
            logic saw_empty_preview;
            logic saw_accept;
            logic saw_consume;
            saw_empty_preview = 1'b0;
            saw_accept = 1'b0;
            saw_consume = 1'b0;
            guard = 0;
            // pc==1 alone is not enough: the preceding set-pins delay can
            // still be active. Wait until that hold has completed.
            while (!(u_pio.pc == 5'd1 && u_pio.hold == 5'd0 &&
                     u_pio.div_cnt == 16'd0 && tx_full == 1'b0 &&
                     !u_pio.tick)) begin
                @(negedge clk);
                guard++;
                if (guard > 80) $fatal(1, "T10 preview window timeout");
            end
            check(u_pio.pc == 5'd1, "T10 pull is the committed instruction");
            check(u_pio.hold == 5'd0, "T10 preceding delay hold has completed");
            check(u_pio.div_cnt == 16'd0, "T10 divider count restarted for pull");
            check(tx_full === 1'b0, "T10 buffer empty before late data");
            check(u_pio.tick === 1'b0, "T10 aligned sample is not a tick");
            $display("T10 aligned: pc=%0d hold=%0d tick=%0b prep_pull=%0b tx_full=%0b div_cnt=%0d",
                     u_pio.pc, u_pio.hold, u_pio.tick, u_pio.prep_pull, tx_full,
                     u_pio.div_cnt);

            data_async = 8'hD4;
            #(3);
            req_async = 1'b1;
            guard = 0;
            while (!saw_consume) begin
                @(negedge clk);
                if (u_pio.take_din && !u_pio.tick && !tx_full) begin
                    saw_empty_preview = 1'b1;
                    check(din_consume === 1'b0, "T10 empty preview did not consume");
                    check(tx_full === 1'b0, "T10 empty preview left occupancy clear");
                    $display("T10 empty preview: pc=%0d hold=%0d tick=%0b prep_pull=%0b take_din=%0b tx_full=%0b tx_accept=%0b div_cnt=%0d",
                             u_pio.pc, u_pio.hold, u_pio.tick, u_pio.prep_pull,
                             u_pio.take_din, tx_full, tx_accept, u_pio.div_cnt);
                end
                if (!saw_accept && tx_accept && !tx_full) begin
                    saw_accept = 1'b1;
                    check(saw_empty_preview === 1'b1,
                          "T10 empty speculative pull occurred before late accept");
                    check(u_pio.tick === 1'b0, "T10 late accept is armed before the consuming tick");
                    check(host_ack === 1'b0, "T10 acknowledge still low before the accept edge");
                    $display("T10 late accept pre-edge: pc=%0d hold=%0d tick=%0b prep_pull=%0b tx_full=%0b tx_accept=%0b div_cnt=%0d",
                             u_pio.pc, u_pio.hold, u_pio.tick, u_pio.prep_pull,
                             tx_full, tx_accept, u_pio.div_cnt);
                end
                if (saw_accept && tx_full && host_ack && !din_consume) begin
                    check(tx_data === 8'hD4, "T10 late payload stored after the accept edge");
                end
                if (din_consume) begin
                    saw_consume = 1'b1;
                    check(saw_accept === 1'b1, "T10 late byte was accepted before consume");
                    check(tx_full === 1'b1, "T10 occupancy still set on the consuming cycle");
                    check(u_pio.tick === 1'b1, "T10 consume occurred on a tick");
                    check(din_ready === 1'b0, "T10 din_ready still low on the consuming cycle");
                    $display("T10 consume tick: pc=%0d hold=%0d tick=%0b prep_pull=%0b tx_full=%0b din_consume=%0b div_cnt=%0d",
                             u_pio.pc, u_pio.hold, u_pio.tick, u_pio.prep_pull,
                             tx_full, din_consume, u_pio.div_cnt);
                end
                guard++;
                if (guard > 80) $fatal(1, "T10 late data consume timeout");
            end
            @(negedge clk);
            check(tx_full === 1'b0, "T10 occupancy cleared after the consuming edge");
            check(din_ready === 1'b1, "T10 din_ready rose after the consuming edge");
            check(u_pio.osr == 8'hD4, "T10 late byte committed to OSR");
            check(saw_empty_preview === 1'b1, "T10 observed empty-buffer speculative pull");
            check(saw_accept === 1'b1, "T10 observed late data acceptance");
        end
        req_async = 1'b0;
        wait_ack(1'b0);

        // Registered din_ready timing.
        apply_reset();
        release_and_ready();
        fill_pull_image(words);
        load_image(16'd2, words);
        data_async = 8'hE5;
        #(3);
        req_async = 1'b1;
        begin
            int unsigned guard;
            guard = 0;
            while (!din_consume) begin
                @(negedge clk);
                if (!din_consume) begin
                    check(din_ready === 1'b0, "T11 din_ready low before consuming cycle");
                end
                guard++;
                if (guard > 40) $fatal(1, "T11 consume timeout");
            end
            check(din_consume === 1'b1, "T11 din_consume on consuming cycle");
            check(din_ready === 1'b0, "T11 din_ready low on consuming cycle");
            @(negedge clk);
            check(din_ready === 1'b1, "T11 din_ready pulses on the following clock");
            check(din_consume === 1'b0, "T11 din_consume already low after consume");
        end
        req_async = 1'b0;
        wait_ack(1'b0);

        // Reset during pending TX request, acknowledged transaction, full
        // occupancy and active UART transmission.
        apply_reset();
        release_and_ready();
        fill_pull_image(words);
        load_image(16'd2, words);
        data_async = 8'h01;
        #(3);
        req_async = 1'b1;
        wait_clks(1);
        apply_reset();
        check(tx_full === 1'b0, "T12 reset during pending request cleared TX");

        release_and_ready();
        fill_pull_image(words);
        load_image(16'd8, words);
        data_async = 8'h02;
        #(3);
        req_async = 1'b1;
        wait_ack(1'b1);
        apply_reset();
        check(tx_full === 1'b0, "T13 reset during acknowledged TX cleared occupancy");
        check(host_ack === 1'b0, "T13 reset cleared acknowledge");

        release_and_ready();
        fill_uart_image(words);
        load_image(16'd4, words);
        tx_byte(8'h96, 0);
        begin
            int unsigned guard;
            guard = 0;
            while (!((pindirs[0] === 1'b1) && (pins[0] === 1'b0))) begin
                @(negedge clk);
                guard++;
                if (guard > 40) $fatal(1, "T14 UART start timeout");
            end
        end
        check(run === 1'b1, "T14 UART transmission is running");
        check(pindirs[0] === 1'b1, "T14 UART start bit is driven");
        check(pins[0] === 1'b0, "T14 UART entered a driven start bit");
        apply_reset();
        check(run === 1'b0, "T14 reset during transmission cleared run");
        check(pindirs[0] === 1'b0, "T14 reset released the UART pin");
        release_and_ready();
        fill_uart_image(words);
        load_image(16'd4, words);
        tx_byte(8'h3C, 0);
        begin
            int unsigned guard;
            guard = 0;
            while (pins[0] !== 1'b0) begin
                @(negedge clk);
                guard++;
                if (guard > 40) $fatal(1, "T14 recovery UART start timeout");
            end
        end
        check(pins[0] === 1'b0, "T14 reload recovered UART start bit");

        // No capture on the final load completion edge: request held through
        // byte 66 must not become TX data.
        apply_reset();
        release_and_ready();
        fill_pull_image(words);
        load_byte(8'h02);
        load_byte(8'h00);
        for (i = 0; i < 31; i++) begin
            load_byte(words[i][7:0]);
            load_byte(words[i][15:8]);
        end
        load_byte(words[31][7:0]);
        data_async = words[31][15:8];
        #(3);
        req_async = 1'b1;
        wait_ack(1'b1);
        check(u_pio.nwritten == 7'd66, "T15 probe nwritten=66");
        check(tx_full === 1'b0, "T15 byte 66 did not enter TX storage");
        wait_clks(6);
        check(run === 1'b0, "T15 run remains low while final request held");
        check(tx_full === 1'b0, "T15 held final request is not TX data");
        req_async = 1'b0;
        wait_ack(1'b0);
        wait_run();
        check(tx_full === 1'b0, "T15 TX still empty after run entry");

        $display(" checks: %0d", checks);
        $display(" errors: %0d", errors);
        $display(" scoreboard accepted/consumed/occ: %0d %0d %0d",
                 sb_accepted, sb_consumed, sb_occ);
        if (errors == 0) begin
            $display(" TEST PASSED");
            $finish;
        end else begin
            $fatal(1, "TEST FAILED with %0d error(s)", errors);
        end
    end
endmodule
