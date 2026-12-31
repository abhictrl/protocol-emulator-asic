`timescale 1ns/1ps

// Internal H5 integration bench for host_cdc, host_load_ctrl, host_tx_ctrl,
// host_rx_ctrl and pio_sm. Hierarchical probes are confined to this bench
// and are used to prove engine retirement, occupancy and replacement.
//
// External-looking handshake checks use the registered controller outputs.
// The scoreboard counts pushes, rx_read_accept events, presentations and
// completed RX handshakes independently of the stimulus tasks.

module host_rx_ctrl_tb;
    localparam int CLK_NS = 20;

    logic       clk;
    logic       rst_n;
    logic       req_async;
    logic       rx_ack_async;
    logic [7:0] data_async;
    logic [3:0] pin_in;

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
    logic       rx_full;
    logic       rx_read;
    logic       rx_read_accept;
    logic       rx_valid;

    int unsigned errors;
    int unsigned checks;
    int unsigned sb_pushes;
    int unsigned sb_accepts;
    int unsigned sb_presents;
    int unsigned sb_completes;
    logic        sb_full_d;
    logic        sb_valid_d;
    logic        sb_ack_d;
    logic        sb_read_d;
    logic        sb_accept_d;
    logic [7:0]  sb_data_d;
    logic [7:0]  payload_drive;
    logic        drive_payload;
    logic [2:0]  sample_i;
    logic        tick_seen;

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
        .clk           (clk),
        .rst_n_int     (rst_n_int),
        .host_ready    (host_ready),
        .req_sync      (req_sync),
        .load_complete (load_complete),
        .tx_accept     (tx_accept),
        .load_wr_stb   (load_wr_stb),
        .host_ack      (host_ack),
        .run           (run)
    );

    host_tx_ctrl u_tx (
        .clk         (clk),
        .rst_n_int   (rst_n_int),
        .host_ready  (host_ready),
        .run         (run),
        .req_sync    (req_sync),
        .host_ack    (host_ack),
        .ui_in       (data_async),
        .din_consume (din_consume),
        .tx_accept   (tx_accept),
        .tx_data     (tx_data),
        .tx_full     (tx_full)
    );

    host_rx_ctrl u_rx (
        .clk            (clk),
        .rst_n_int      (rst_n_int),
        .host_ready     (host_ready),
        .run            (run),
        .rx_full        (rx_full),
        .rx_ack_sync    (rx_ack_sync),
        .rx_read_accept (rx_read_accept),
        .rx_valid       (rx_valid),
        .rx_read        (rx_read)
    );

    pio_sm #(
        .LOAD_UART_IMAGE(1'b0)
    ) u_pio (
        .clk            (clk),
        .rst_n          (rst_n_int),
        .run            (run),
        .wr_stb         (load_wr_stb),
        .wr_data        (data_async),
        .din            (tx_data),
        .din_valid      (tx_full),
        .pin_in         (pin_in),
        .rx_read        (rx_read),
        .din_ready      (din_ready),
        .din_consume    (din_consume),
        .pins           (pins),
        .pindirs        (pindirs),
        .isr            (isr),
        .rx_data        (rx_data),
        .rx_valid       (rx_full),
        .rx_read_accept (rx_read_accept),
        .load_complete  (load_complete)
    );

    wire _unused = &{din_ready, pins, pindirs, isr, req_sync, 1'b0};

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
    rx_path_chk u_rx_chk (
        .clk(clk), .rst_n_int(rst_n_int), .run(run), .rx_full(rx_full),
        .rx_data(rx_data), .uo_out(rx_data), .rx_valid(rx_valid),
        .rx_ack_sync(rx_ack_sync), .rx_read(rx_read),
        .rx_read_accept(rx_read_accept), .tick(u_pio.tick)
    );
    pio_exec_chk u_pio_chk (
        .clk(clk), .rst_n(rst_n_int), .run(run),
        .div_reg(u_pio.div_reg), .div_lim(u_pio.div_lim), .div_cnt(u_pio.div_cnt),
        .tick(u_pio.tick), .use_prep(u_pio.use_prep), .pc(u_pio.pc),
        .x_reg(u_pio.x_reg), .osr(u_pio.osr), .isr(isr), .pins(pins),
        .pindirs(pindirs), .hold(u_pio.hold), .rx_data(rx_data),
        .rx_valid(rx_full), .din_valid(tx_full), .din_consume(din_consume),
        .take_din(u_pio.take_din)
    );

    initial clk = 1'b0;
    always #(CLK_NS/2) clk <= ~clk;

    initial begin
        #(40ms);
        $fatal(1, "Watchdog timeout at %0t", $time);
    end

    // Drive protocol pin 0 from the directed payload. LSB-first: the first
    // `in` becomes bit 0 after eight shifts. The sample index advances after
    // a tick that leaves pc at the post-`in` address, including divider-1
    // ticks that combine `set x` and `in`. pin_in is the engine input of
    // this internal bench.
    always_comb begin
        pin_in = 4'b0;
        if (drive_payload) begin
            pin_in[0] = payload_drive[sample_i];
        end
    end

    always_ff @(posedge clk or negedge rst_n_int) begin
        if (!rst_n_int) begin
            tick_seen <= 1'b0;
        end else begin
            tick_seen <= run && u_pio.tick;
        end
    end

    always_ff @(negedge clk or negedge rst_n_int) begin
        if (!rst_n_int) begin
            sample_i <= 3'd0;
        end else if (!run || !drive_payload || (u_pio.pc == 5'd0)) begin
            sample_i <= 3'd0;
        end else if (tick_seen && (u_pio.pc == 5'd2)) begin
            sample_i <= sample_i + 3'd1;
        end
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
        sb_pushes = 0;
        sb_accepts = 0;
        sb_presents = 0;
        sb_completes = 0;
        sb_full_d = 1'b0;
        sb_valid_d = 1'b0;
        sb_ack_d = 1'b0;
        sb_read_d = 1'b0;
        sb_accept_d = 1'b0;
        sb_data_d = 8'h00;
    endtask

    task automatic sb_fail(input string what);
        errors++;
        $display("SCOREBOARD @%0t: %s", $time, what);
        if (errors >= 40) $fatal(1, "Too many errors");
    endtask

    task automatic scoreboard_tick();
        if (!rst_n_int) begin
            if (rx_valid || rx_read || rx_full || (rx_data !== 8'h00)) begin
                sb_fail("reset RX outputs not idle");
            end
            sb_reset();
            return;
        end

        if (rx_read_accept !== (run && u_pio.tick && rx_read && rx_full)) begin
            sb_fail("rx_read_accept does not match run && tick && rx_read && occupancy");
        end
        if (rx_read && rx_ack_sync && (u_rx.state_q != 2'd3)) begin
            sb_fail("rx_read asserted while synchronized ack still high");
        end
        if (rx_valid && !rx_full) begin
            sb_fail("external valid while engine occupancy is low");
        end
        if (rx_valid && (rx_data !== sb_data_d) && sb_valid_d) begin
            sb_fail("RX data changed while external valid remained high");
        end
        if (rx_read && !sb_read_d && (u_rx.state_q != 2'd3) && (u_rx.state_q != 2'd2)) begin
            sb_fail("rx_read rose outside WAIT_ACK_LOW or RETIRE");
        end
        if (sb_read_d && !rx_read && !sb_accept_d && rst_n_int && run) begin
            sb_fail("rx_read dropped without rx_read_accept");
        end
        if (sb_full_d && !rx_full && !sb_accept_d) begin
            sb_fail("engine occupancy fell without rx_read_accept");
        end
        if (rx_read_accept && !rx_full) begin
            sb_fail("rx_read_accept while occupancy was already low");
        end

        if (!sb_full_d && rx_full) begin
            sb_pushes++;
        end
        // Count retirement on the sample after the committing edge.
        if (sb_accept_d) begin
            sb_accepts++;
            if (rx_full) begin
                // Same-tick replacement kept occupancy high with a new byte.
                sb_pushes++;
            end
        end
        if (rx_valid && !sb_valid_d) begin
            sb_presents++;
        end
        if (!rx_valid && sb_valid_d && !rx_ack_async && !rx_ack_sync) begin
            // Valid may fall on reset; otherwise ack must have been seen.
            if (run) sb_fail("rx_valid fell without an observed acknowledge");
        end
        if (!rx_ack_sync && sb_ack_d && !rx_valid) begin
            sb_completes++;
        end

        if (sb_accepts > sb_pushes) begin
            sb_fail("retire count exceeded push count");
        end
        if ((sb_pushes - sb_accepts) != {31'd0, rx_full}) begin
            sb_fail($sformatf("push/retire occupancy mismatch pushes=%0d accepts=%0d full=%0b",
                              sb_pushes, sb_accepts, rx_full));
        end

        sb_full_d = rx_full;
        sb_valid_d = rx_valid;
        sb_ack_d = rx_ack_sync;
        sb_read_d = rx_read;
        sb_accept_d = rx_read_accept;
        sb_data_d = rx_data;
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

    task automatic wait_rx_valid(input logic level, input int unsigned timeout_clks);
        int unsigned guard;
        guard = 0;
        while (rx_valid !== level) begin
            @(negedge clk);
            guard++;
            if (guard > timeout_clks) begin
                $fatal(1, "rx_valid timeout waiting for %0b", level);
            end
        end
    endtask

    task automatic wait_rx_full(input logic level, input int unsigned timeout_clks);
        int unsigned guard;
        guard = 0;
        while (rx_full !== level) begin
            @(negedge clk);
            guard++;
            if (guard > timeout_clks) begin
                $fatal(1, "rx_full timeout waiting for %0b", level);
            end
        end
    endtask

    task automatic apply_reset();
        rst_n = 1'b0;
        req_async = 1'b0;
        rx_ack_async = 1'b0;
        data_async = 8'h00;
        payload_drive = 8'h00;
        drive_payload = 1'b0;
        wait_clks(3);
        check(rst_n_int === 1'b0, "R01 rst_n_int low in reset");
        check(rx_valid === 1'b0, "R01 external rx_valid low in reset");
        check(rx_read === 1'b0, "R01 rx_read low in reset");
        check(rx_full === 1'b0, "R01 engine occupancy cleared by reset");
        check(rx_data === 8'h00, "R01 rx_data cleared by reset");
        check(host_ack === 1'b0, "R01 host_ack low in reset");
        check(run === 1'b0, "R01 run low in reset");
    endtask

    task automatic release_and_ready();
        @(negedge clk);
        rst_n = 1'b1;
        wait_ready();
        check(run === 1'b0, "R02 run low after startup");
        check(rx_valid === 1'b0, "R02 rx_valid low after startup");
        check(rx_full === 1'b0, "R02 occupancy low after startup");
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

    task automatic tx_byte(input logic [7:0] value);
        data_async = value;
        #(3);
        req_async = 1'b1;
        wait_ack(1'b1);
        req_async = 1'b0;
        wait_ack(1'b0);
        #(3);
    endtask

    task automatic fill_rx_image(output logic [15:0] words [0:31]);
        int i;
        words[0] = 16'h2047; // set x, 7
        words[1] = 16'h8000; // in pin 0
        words[2] = 16'h0041; // jmp x--, 1
        words[3] = 16'hA000; // push
        words[4] = 16'h0000; // jmp 0
        for (i = 5; i < 32; i++) words[i] = 16'h0000;
    endtask

    task automatic fill_rx_tx_image(output logic [15:0] words [0:31]);
        int i;
        words[0] = 16'h2047; // set x, 7
        words[1] = 16'h8000; // in pin 0
        words[2] = 16'h0041; // jmp x--, 1
        words[3] = 16'hA000; // push
        words[4] = 16'h6000; // pull
        words[5] = 16'h0003; // jmp 3
        for (i = 6; i < 32; i++) words[i] = 16'h0000;
    endtask

    task automatic start_payload(input logic [7:0] value);
        payload_drive = value;
        drive_payload = 1'b1;
    endtask

    task automatic rx_handshake(input logic [7:0] expected, input int unsigned ack_delay);
        int unsigned stable;
        wait_rx_valid(1'b1, 20000);
        check(rx_data === expected, $sformatf("presented 0x%02h expected 0x%02h", rx_data, expected));
        check(rx_full === 1'b1, "occupancy remains while valid");
        stable = 0;
        while (stable < ack_delay) begin
            @(negedge clk);
            check(rx_valid === 1'b1, "valid held until acknowledge");
            check(rx_data === expected, "data stable while valid");
            check(rx_full === 1'b1, "occupancy held while valid");
            stable++;
        end
        #(3);
        rx_ack_async = 1'b1;
        wait_rx_valid(1'b0, 20);
        check(rx_full === 1'b1, "occupancy preserved while acknowledge high");
        check(rx_data === expected, "data preserved while acknowledge high");
        check(rx_read === 1'b0, "rx_read withheld while acknowledge high");
        #(3);
        rx_ack_async = 1'b0;
    endtask

    task automatic wait_retire(input int unsigned timeout_clks);
        int unsigned guard;
        guard = 0;
        while (!rx_read_accept) begin
            @(negedge clk);
            guard++;
            if (guard > timeout_clks) $fatal(1, "rx_read_accept timeout");
        end
        @(negedge clk);
    endtask

    task automatic wait_tick_commit(input int unsigned timeout_clks);
        int unsigned guard;
        guard = 0;
        @(negedge clk);
        while (!u_pio.tick) begin
            @(negedge clk);
            guard++;
            if (guard > timeout_clks) $fatal(1, "tick cycle timeout");
        end
        @(posedge clk);
        @(negedge clk);
    endtask

    // Drop asynchronous ACK so the first controller observation of
    // synchronized ACK low lands on an eligible instruction tick.
    // Two-flop CDC: async sample, then sync, then the controller edge.
    task automatic drop_ack_for_tick_observe(input int unsigned divider);
        int unsigned wait_negedges;
        wait_tick_commit(divider + 4);
        if (divider <= 32'd1) begin
            #(3);
            rx_ack_async = 1'b0;
        end else begin
            // After a committed tick, the next commit is `divider` clocks later.
            // First observation is three posedges after the async drop.
            wait_negedges = divider - 32'd3;
            repeat (wait_negedges) @(negedge clk);
            #(3);
            rx_ack_async = 1'b0;
        end
        begin
            int unsigned guard;
            guard = 0;
            while (rx_ack_sync !== 1'b0) begin
                @(negedge clk);
                guard++;
                if (guard > 8) $fatal(1, "rx_ack_sync did not fall");
            end
        end
        // Sample on this negedge: synchronized ACK is already low, and the
        // next posedge is the first controller observation. Checks here see
        // rx_read before that committing edge.
    endtask

    task automatic check_aligned_retire_replace(
        input logic [7:0] old_byte,
        input logic [7:0] new_byte,
        input int unsigned divider
    );
        check(u_rx.state_q == 2'd2, "aligned test starts in WAIT_ACK_LOW");
        check(rx_ack_sync === 1'b1, "aligned test holds synchronized ack high");
        check(rx_read === 1'b0, "no premature retirement while ack remains high");
        check(rx_full === 1'b1, "old byte still occupied before aligned retire");
        check(rx_data === old_byte, "old payload preserved before aligned retire");
        check(u_pio.pc == 5'd3, "waiting push is stalled before aligned retire");

        drop_ack_for_tick_observe(divider);
        check(u_pio.tick === 1'b1, "first ack-low observation cycle is an eligible tick");
        check(rx_read === 1'b1, "rx_read asserted before the committing edge");
        check(rx_read_accept === 1'b1, "rx_read_accept asserted on the aligned tick");
        check(rx_full === 1'b1, "old occupancy still visible before the committing edge");
        check(rx_data === old_byte, "old payload still visible before the committing edge");
        check(rx_valid === 1'b0, "external valid remains low during aligned retirement");

        @(negedge clk);
        check(rx_full === 1'b1, "occupancy remains high for the replacement byte");
        check(rx_data === new_byte, "waiting push committed the replacement payload");
        check(rx_valid === 1'b0, "external valid remains low during replacement");
        check(rx_data === new_byte, "replacement payload stable during preparation");
        wait_rx_valid(1'b1, 8);
        check(rx_data === new_byte, "replacement payload presented after preparation");
        check(rx_valid === 1'b1, "external valid rises after the full preparation clock");
    endtask

    initial begin
        logic [15:0] words [0:31];
        int unsigned clocks;
        int unsigned presents_before;
        logic [7:0] held_data;
        logic       saw_replace;

        errors = 0;
        checks = 0;
        rst_n = 1'b0;
        req_async = 1'b0;
        rx_ack_async = 1'b0;
        data_async = 8'h00;
        payload_drive = 8'h00;
        drive_payload = 1'b0;

        $display("==============================================");
        $display(" host_rx_ctrl integration bench");
        $display("==============================================");

        apply_reset();
        rst_n = 1'b1;
        req_async = 1'b0;
        rx_ack_async = 1'b1;
        wait_clks(4);
        check(host_ready === 1'b0, "R02 host_ready low while rx_ack held at release");
        check(rx_valid === 1'b0, "R02 no rx_valid before startup qualification");
        rx_ack_async = 1'b0;
        wait_ready();

        fill_rx_image(words);
        // Incomplete execution: still loading, RX must stay idle.
        load_byte(8'h02);
        load_byte(8'h00);
        wait_clks(8);
        check(run === 1'b0, "R02 run remains low during load");
        check(rx_valid === 1'b0, "R02 RX inactive before execution");
        apply_reset();
        release_and_ready();

        // Divider 2 directed path: preparation, delayed ack, consecutive
        // distinct payloads, blocking overwrite, replacement, identical bytes.
        fill_rx_image(words);
        start_payload(8'hA5);
        load_image(16'd2, words);
        check(run === 1'b1, "R03 run after load");
        wait_rx_full(1'b1, 200);
        check(rx_valid === 1'b0, "R03 valid still low on the occupancy sample");
        check(rx_data === 8'hA5, "R03 payload visible during preparation");
        start_payload(8'h3C);
        wait_rx_valid(1'b1, 8);
        check(rx_data === 8'hA5, "R03 data stable when valid rises");

        presents_before = sb_presents;
        rx_handshake(8'hA5, 6);
        check(sb_presents == presents_before, "R04 delayed acknowledge did not re-present");
        wait_retire(20);

        // Present 0x3C, then keep the handshake incomplete while a second
        // push is attempted. Occupancy and payload must stay with 0x3C.
        wait_rx_valid(1'b1, 200);
        check(rx_data === 8'h3C, "R07 first blocked payload presented");
        start_payload(8'h81);
        #(3);
        rx_ack_async = 1'b1;
        wait_rx_valid(1'b0, 20);
        wait_clks(12);
        check(rx_ack_sync === 1'b1, "R06 synchronized ack remains high");
        check(rx_full === 1'b1, "R06 occupancy held while ack high");
        check(rx_data === 8'h3C, "R06 first payload preserved while ack high");
        check(rx_read === 1'b0, "R06 rx_read low while ack high");
        check(rx_valid === 1'b0, "R06 valid remains low while ack high");
        wait_clks(24);
        check(rx_data === 8'h3C, "R07 blocked consecutive push did not overwrite");
        check(rx_full === 1'b1, "R07 occupancy remains one byte");
        begin
            int unsigned guard;
            guard = 0;
            while (u_pio.pc != 5'd3) begin
                @(negedge clk);
                guard++;
                if (guard > 40) $fatal(1, "R07 push stall timeout");
            end
        end
        check(u_pio.pc == 5'd3, "R07 probe stalled on push");
        check(rx_data === 8'h3C, "R07 stalled push left the unread payload intact");

        #(3);
        rx_ack_async = 1'b0;
        wait_retire(20);
        // R08: retirement of 0x3C and replacement by 0x81 can share a tick.
        saw_replace = rx_full && (rx_data === 8'h81);
        check(saw_replace, "R08 same-tick replacement kept occupancy with new payload");
        check(rx_valid === 1'b0, "R08 replacement starts a fresh preparation interval");
        wait_rx_valid(1'b1, 8);
        check(rx_data === 8'h81, "R08 replacement payload presented after preparation");
        start_payload(8'hC3);
        rx_handshake(8'h81, 2);
        wait_retire(20);

        // R09: identical consecutive payloads are distinct transactions.
        wait_rx_full(1'b1, 200);
        start_payload(8'hC3);
        wait_rx_valid(1'b1, 200);
        check(rx_data === 8'hC3, "R09 first identical payload");
        presents_before = sb_presents;
        rx_handshake(8'hC3, 1);
        wait_retire(20);
        start_payload(8'hC3);
        wait_rx_valid(1'b1, 200);
        check(sb_presents == presents_before + 1, "R09 second identical payload is a new presentation");
        check(rx_data === 8'hC3, "R09 second identical payload value");
        rx_handshake(8'hC3, 1);
        wait_retire(20);

        // Divider 1 and divider 0 fallback.
        apply_reset();
        release_and_ready();
        fill_rx_image(words);
        start_payload(8'h96);
        load_image(16'd1, words);
        wait_rx_valid(1'b1, 80);
        check(rx_data === 8'h96, "divider 1 payload");
        wait_rx_full(1'b1, 80);
        start_payload(8'h69);
        rx_handshake(8'h96, 1);
        wait_retire(8);
        wait_rx_valid(1'b1, 80);
        check(rx_data === 8'h69, "divider 1 replacement payload");
        rx_handshake(8'h69, 1);
        wait_retire(8);

        apply_reset();
        release_and_ready();
        fill_rx_image(words);
        start_payload(8'h5A);
        load_image(16'd0, words);
        wait_rx_valid(1'b1, 80);
        check(rx_data === 8'h5A, "divider 0 normalized payload");
        rx_handshake(8'h5A, 1);
        wait_retire(8);

        // R05: divider 434 valid withdrawal is independent of the tick.
        apply_reset();
        release_and_ready();
        fill_rx_image(words);
        start_payload(8'hA5);
        load_image(16'd434, words);
        wait_rx_valid(1'b1, 20000);
        check(rx_data === 8'hA5, "R05 divider 434 payload");
        #(3);
        rx_ack_async = 1'b1;
        clocks = 0;
        while (rx_valid !== 1'b0) begin
            @(negedge clk);
            clocks++;
            if (clocks > 12) $fatal(1, "R05 rx_valid waited for a divider-434 tick");
        end
        check(clocks <= 12, "R05 valid withdrawal independent of divider 434");
        check(rx_full === 1'b1, "R05 occupancy held after valid withdrawal");
        rx_ack_async = 1'b0;
        wait_retire(500);

        // R10: reset abort in reachable handshake phases.
        apply_reset();
        release_and_ready();
        fill_rx_image(words);
        start_payload(8'h11);
        load_image(16'd8, words);
        wait_rx_full(1'b1, 400);
        check(rx_valid === 1'b0, "R10 prep phase before valid");
        apply_reset();
        check(rx_valid === 1'b0, "R10 reset abort during preparation");

        release_and_ready();
        fill_rx_image(words);
        start_payload(8'h22);
        load_image(16'd8, words);
        wait_rx_valid(1'b1, 400);
        apply_reset();
        check(rx_valid === 1'b0, "R10 reset abort during VALID");
        check(rx_data === 8'h00, "R10 reset clears presented data");

        release_and_ready();
        fill_rx_image(words);
        start_payload(8'h33);
        load_image(16'd8, words);
        wait_rx_valid(1'b1, 400);
        #(3);
        rx_ack_async = 1'b1;
        wait_rx_valid(1'b0, 20);
        check(u_rx.state_q === 2'd2, "R10 WAIT_ACK_LOW state before reset");
        apply_reset();
        check(rx_valid === 1'b0, "R10 reset abort during WAIT_ACK_LOW");

        release_and_ready();
        fill_rx_image(words);
        start_payload(8'h44);
        load_image(16'd434, words);
        wait_rx_valid(1'b1, 20000);
        #(3);
        rx_ack_async = 1'b1;
        wait_rx_valid(1'b0, 20);
        #(3);
        rx_ack_async = 1'b0;
        begin
            int unsigned guard;
            guard = 0;
            while (u_rx.state_q != 2'd3) begin
                @(negedge clk);
                guard++;
                if (guard > 20) $fatal(1, "R10 FSM did not reach RETIRE");
            end
        end
        check(u_rx.state_q === 2'd3, "R10 RETIRE state before reset");
        check(rx_read === 1'b1, "R10 rx_read asserted in RETIRE");
        check(rx_read_accept === 1'b0, "R10 no retirement acceptance in RETIRE");
        apply_reset();
        check(rx_valid === 1'b0, "R10 reset abort during RETIRE");
        check(rx_read === 1'b0, "R10 reset clears rx_read");

        // R11: TX accept while RX is blocked, then RX progress while TX
        // request remains outstanding.
        release_and_ready();
        fill_rx_tx_image(words);
        start_payload(8'h7E);
        load_image(16'd2, words);
        wait_rx_valid(1'b1, 200);
        check(tx_full === 1'b0, "R11 TX empty while RX blocked");
        data_async = 8'hD4;
        #(3);
        req_async = 1'b1;
        wait_ack(1'b1);
        check(tx_full === 1'b1, "R11 TX accepted while RX blocked");
        check(rx_valid === 1'b1, "R11 RX remains valid during TX accept");
        check(rx_data === 8'h7E, "R11 blocked RX payload unchanged by TX accept");
        held_data = rx_data;
        rx_handshake(8'h7E, 2);
        check(req_async === 1'b1, "R11 TX request still outstanding");
        check(host_ack === 1'b1, "R11 TX acknowledge still outstanding");
        wait_retire(20);
        check(held_data === 8'h7E, "R11 RX retired while TX outstanding");
        req_async = 1'b0;
        wait_ack(1'b0);

        // TX accept while the RX-only program is stalled on a subsequent push.
        apply_reset();
        release_and_ready();
        fill_rx_image(words);
        start_payload(8'h4B);
        load_image(16'd2, words);
        wait_rx_valid(1'b1, 200);
        check(rx_data === 8'h4B, "stalled-push case first payload");
        begin
            int unsigned guard;
            guard = 0;
            while ((u_pio.pc != 5'd3) || (rx_full !== 1'b1)) begin
                @(negedge clk);
                guard++;
                if (guard > 200) $fatal(1, "RX-only subsequent push stall timeout");
            end
        end
        check(u_pio.pc == 5'd3, "engine stalled on subsequent push");
        check(rx_full === 1'b1, "RX occupancy high during subsequent push stall");
        check(tx_full === 1'b0, "TX occupancy low during subsequent push stall");
        check(rx_valid === 1'b1, "RX valid high during subsequent push stall");
        check(rx_data === 8'h4B, "RX payload held during subsequent push stall");
        held_data = rx_data;
        tx_byte(8'h6D);
        check(tx_full === 1'b1, "TX occupancy high after accept during stalled push");
        check(u_pio.pc == 5'd3, "engine remains stalled on push after TX accept");
        check(rx_valid === 1'b1, "RX valid preserved after TX accept during stalled push");
        check(rx_data === held_data, "RX payload preserved after TX accept during stalled push");
        check(rx_full === 1'b1, "RX occupancy preserved after TX accept during stalled push");

        // Retirement timing: first observation of synchronized ACK low
        // aligned to an eligible tick, with a waiting replacement push.
        apply_reset();
        release_and_ready();
        fill_rx_image(words);
        start_payload(8'hA5);
        load_image(16'd434, words);
        wait_rx_full(1'b1, 20000);
        start_payload(8'h3C);
        wait_rx_valid(1'b1, 8);
        #(3);
        rx_ack_async = 1'b1;
        wait_rx_valid(1'b0, 20);
        begin
            int unsigned guard;
            guard = 0;
            while (u_pio.pc != 5'd3) begin
                @(negedge clk);
                guard++;
                if (guard > 20000) $fatal(1, "divider 434 push stall timeout");
            end
        end
        check_aligned_retire_replace(8'hA5, 8'h3C, 434);
        rx_handshake(8'h3C, 1);
        wait_retire(500);

        apply_reset();
        release_and_ready();
        fill_rx_image(words);
        start_payload(8'h96);
        load_image(16'd1, words);
        wait_rx_full(1'b1, 80);
        start_payload(8'h69);
        wait_rx_valid(1'b1, 8);
        #(3);
        rx_ack_async = 1'b1;
        wait_rx_valid(1'b0, 20);
        begin
            int unsigned guard;
            guard = 0;
            while (u_pio.pc != 5'd3) begin
                @(negedge clk);
                guard++;
                if (guard > 40) $fatal(1, "divider 1 push stall timeout");
            end
        end
        check_aligned_retire_replace(8'h96, 8'h69, 1);
        rx_handshake(8'h69, 1);
        wait_retire(8);

        // ACK low between ticks: retirement waits for the next eligible tick.
        apply_reset();
        release_and_ready();
        fill_rx_image(words);
        start_payload(8'hA5);
        load_image(16'd434, words);
        wait_rx_full(1'b1, 20000);
        start_payload(8'h5A);
        wait_rx_valid(1'b1, 8);
        #(3);
        rx_ack_async = 1'b1;
        wait_rx_valid(1'b0, 20);
        begin
            int unsigned guard;
            guard = 0;
            while (u_pio.pc != 5'd3) begin
                @(negedge clk);
                guard++;
                if (guard > 20000) $fatal(1, "between-tick stall timeout");
            end
        end
        wait_tick_commit(500);
        check(!u_pio.tick, "between-tick case leaves the tick cycle");
        #(3);
        rx_ack_async = 1'b0;
        begin
            int unsigned guard;
            guard = 0;
            while (rx_ack_sync !== 1'b0) begin
                @(negedge clk);
                guard++;
                if (guard > 8) $fatal(1, "between-tick ack_sync timeout");
            end
        end
        check(!u_pio.tick, "ACK low observed between ticks");
        check(rx_full === 1'b1, "between-tick ACK low does not retire immediately");
        check(rx_data === 8'hA5, "between-tick ACK low preserves the old payload");
        wait_retire(500);
        check(rx_full === 1'b1, "between-tick retirement replaced the stalled push");
        check(rx_data === 8'h5A, "between-tick replacement payload");
        check(rx_valid === 1'b0, "between-tick replacement starts preparation");

        // Retirement without replacement: complete the handshake before the
        // next push is waiting, then check occupancy falls on the retire tick.
        apply_reset();
        release_and_ready();
        fill_rx_image(words);
        start_payload(8'hC3);
        load_image(16'd8, words);
        wait_rx_valid(1'b1, 400);
        start_payload(8'hC3);
        rx_handshake(8'hC3, 1);
        wait_retire(40);
        check(rx_full === 1'b0, "retirement without replacement clears occupancy");
        check(rx_valid === 1'b0, "retirement without replacement leaves rx_valid low");
        check(rx_data === 8'hC3, "retired payload remains visible after consume");

        check(sb_presents >= sb_completes, "conservation presentations cover completions");
        check(sb_pushes >= sb_accepts, "conservation pushes cover retires");

        $display(" checks: %0d", checks);
        $display(" errors: %0d", errors);
        $display(" pushes: %0d accepts: %0d presents: %0d completes: %0d",
                 sb_pushes, sb_accepts, sb_presents, sb_completes);
        if (errors == 0) begin
            $display(" TEST PASSED");
            $finish;
        end else begin
            $fatal(1, "TEST FAILED with %0d error(s)", errors);
        end
    end

endmodule
