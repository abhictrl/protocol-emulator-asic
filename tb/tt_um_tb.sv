`timescale 1ns/1ps

// tt_um_tb.sv
// H6 shell bench. Loads programs through the four-phase host pins,
// checks observable protocol-pin execution, TX acceptance, UART frames
// on uio[2], handshake isolation, and the external RX handshake.

module tt_um_tb;

    localparam int CLK_NS       = 20;
    localparam int NBYTES       = 66;
    localparam int STARTUP_CLKS = 12;

    logic       clk;
    logic       rst_n;
    logic       ena;
    logic [7:0] ui_in;
    logic [7:0] uio_in;
    logic [7:0] uo_out;
    logic [7:0] uio_out;
    logic [7:0] uio_oe;

    int unsigned errors;
    int unsigned checks;

    logic [7:0] blink_image [0:NBYTES-1];
    logic [7:0] word31_image [0:NBYTES-1];
    logic [7:0] isolate_image [0:NBYTES-1];
    logic [7:0] mask_image [0:NBYTES-1];
    logic [7:0] sample_image [0:NBYTES-1];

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

    shell_h7_chk u_h7_chk (
        .clk(clk), .rst_n(rst_n), .ui_in(ui_in), .uo_out(uo_out),
        .uio_in(uio_in), .uio_out(uio_out), .uio_oe(uio_oe),
        .rst_n_int(dut.rst_n_int), .req_sync(dut.req_sync),
        .rx_ack_sync(dut.rx_ack_sync), .host_ready(dut.host_ready),
        .load_wr_stb(dut.load_wr_stb), .host_ack(dut.host_ack), .run(dut.run),
        .tx_accept(dut.tx_accept), .tx_data(dut.tx_data), .tx_full(dut.tx_full),
        .din_ready(dut.din_ready), .din_consume(dut.din_consume),
        .rx_valid(dut.rx_valid), .rx_read(dut.rx_read),
        .rx_read_accept(dut.rx_read_accept), .rx_full(dut.rx_full),
        .rx_data(dut.rx_data), .load_complete(dut.load_complete),
        .nwritten(dut.u_pio.nwritten), .pc(dut.u_pio.pc), .x_reg(dut.u_pio.x_reg),
        .osr(dut.u_pio.osr), .isr(dut.isr), .pins(dut.pins), .pindirs(dut.pindirs),
        .hold(dut.u_pio.hold), .div_reg(dut.u_pio.div_reg), .div_lim(dut.u_pio.div_lim),
        .div_cnt(dut.u_pio.div_cnt), .tick(dut.u_pio.tick), .use_prep(dut.u_pio.use_prep),
        .take_din(dut.u_pio.take_din)
    );

    initial clk = 1'b0;
    always #(CLK_NS/2) clk <= ~clk;

    initial begin
        #(40ms);
        $fatal(1, "Watchdog timeout at %0t", $time);
    end

    task automatic check(input logic cond, input string what);
        checks++;
        if (!cond) begin
            errors++;
            if (errors <= 30) begin
                $display("ERROR @%0t: %s uo=0x%02h uio_in=0x%02h uio_out=0x%02h uio_oe=0x%02h",
                         $time, what, uo_out, uio_in, uio_out, uio_oe);
            end
            if (errors >= 50) begin
                $fatal(1, "Too many errors");
            end
        end
    endtask

    task automatic wait_clks(input int unsigned n);
        repeat (n) @(negedge clk);
    endtask

    task automatic check_host_contract(input string tag);
        check(uo_out == 8'h00, {tag, " uo_out remains zero before any RX byte"});
        check(uio_out[6] == 1'b0, {tag, " rx_valid remains zero"});
        check(uio_oe[0] == 1'b0, {tag, " uio[0] never driven"});
        check(uio_oe[7] == 1'b0, {tag, " uio[7] never driven"});
        check(uio_oe[1] == 1'b1, {tag, " uio[1] driven"});
        check(uio_oe[6] == 1'b1, {tag, " uio[6] driven"});
    endtask

    task automatic check_reset_outputs(input string tag);
        check_host_contract(tag);
        check(uio_oe == 8'h42, {tag, " reset uio_oe=8'h42"});
        check(uio_out[1] == 1'b0, {tag, " acknowledge low in reset"});
        check(uio_oe[5:2] == 4'b0, {tag, " protocol pins released in reset"});
    endtask

    task automatic apply_reset();
        rst_n  = 1'b0;
        ui_in  = 8'h00;
        uio_in = 8'h00;
        wait_clks(3);
        check_reset_outputs("reset");
    endtask

    task automatic release_and_startup();
        @(negedge clk);
        rst_n = 1'b1;
        wait_clks(STARTUP_CLKS);
        check_host_contract("startup");
        check(uio_out[1] == 1'b0, "startup acknowledge remains low");
        check(uio_oe[5:2] == 4'b0, "startup protocol pins remain released");
    endtask

    task automatic wait_ack(input logic level);
        int unsigned guard;
        guard = 0;
        while (uio_out[1] !== level) begin
            @(negedge clk);
            guard++;
            if (guard > 40) begin
                $fatal(1, "load_ack timeout waiting for %0b", level);
            end
        end
    endtask

    task automatic load_byte(input logic [7:0] data);
        ui_in = data;
        #(3);
        uio_in[0] = 1'b1;
        wait_ack(1'b1);
        check(uio_oe[5:2] == 4'b0, "protocol enables stay low during load");
        check_host_contract("load");
        wait_clks(1);
        check(uio_out[1] == 1'b1, "held request keeps acknowledge high");
        uio_in[0] = 1'b0;
        wait_ack(1'b0);
        #(3);
    endtask

    task automatic load_image(input logic [7:0] image [0:NBYTES-1]);
        for (int i = 0; i < NBYTES; i++) begin
            load_byte(image[i]);
        end
    endtask

    task automatic tx_byte(input logic [7:0] data);
        ui_in = data;
        #(3);
        uio_in[0] = 1'b1;
        wait_ack(1'b1);
        wait_clks(1);
        uio_in[0] = 1'b0;
        wait_ack(1'b0);
        #(3);
    endtask

    task automatic check_uart_frame(input logic [7:0] data, input int unsigned divider);
        logic [9:0] exp_frame;
        int unsigned guard;
        exp_frame = {1'b1, data, 1'b0};
        guard = 0;
        while (!((uio_oe[2] === 1'b1) && (uio_out[2] === 1'b0))) begin
            @(negedge clk);
            check_host_contract("uart-wait");
            guard++;
            if (guard > (20 * divider)) $fatal(1, "UART start missing for 0x%02h", data);
        end
        for (int bit_i = 0; bit_i < 10; bit_i++) begin
            for (int c = 0; c < divider; c++) begin
                if ((bit_i != 0) || (c != 0)) @(negedge clk);
                check(uio_oe[2] === 1'b1, "UART pin driven");
                check(uio_out[2] === exp_frame[bit_i],
                      $sformatf("UART 0x%02h bit %0d clk %0d", data, bit_i, c));
                check_host_contract("uart");
            end
        end
    endtask

    task automatic wait_protocol_drive(input int unsigned timeout_clks);
        int unsigned guard;
        guard = 0;
        while (uio_oe[5:2] == 4'b0) begin
            @(negedge clk);
            guard++;
            if (guard > timeout_clks) begin
                $fatal(1, "protocol pins were not driven");
            end
        end
    endtask

    task automatic fill_blink(input logic [15:0] divider);
        blink_image[0] = divider[7:0];
        blink_image[1] = divider[15:8];
        blink_image[2] = 8'h2f; blink_image[3] = 8'h20; // set pindirs, 15
        blink_image[4] = 8'h01; blink_image[5] = 8'h20; // set pins, 1
        blink_image[6] = 8'h02; blink_image[7] = 8'h20; // set pins, 2
        blink_image[8] = 8'h04; blink_image[9] = 8'h20; // set pins, 4
        blink_image[10] = 8'h08; blink_image[11] = 8'h20; // set pins, 8
        blink_image[12] = 8'h01; blink_image[13] = 8'h00; // jmp 1
        for (int i = 14; i < NBYTES; i++) blink_image[i] = 8'h00;
    endtask

    task automatic fill_word31(input logic [15:0] divider);
        word31_image[0] = divider[7:0];
        word31_image[1] = divider[15:8];
        word31_image[2] = 8'h2f; word31_image[3] = 8'h20; // set pindirs, 15
        word31_image[4] = 8'h1f; word31_image[5] = 8'h00; // jmp 31
        for (int i = 6; i < 64; i++) word31_image[i] = 8'h00;
        word31_image[64] = 8'h05; word31_image[65] = 8'h20; // set pins, 5
    endtask

    task automatic fill_isolate(input logic [15:0] divider);
        isolate_image[0] = divider[7:0];
        isolate_image[1] = divider[15:8];
        isolate_image[2] = 8'h2f; isolate_image[3] = 8'h20; // set pindirs, 15
        isolate_image[4] = 8'h0f; isolate_image[5] = 8'h20; // set pins, 15
        isolate_image[6] = 8'h01; isolate_image[7] = 8'h00; // jmp 1
        for (int i = 8; i < NBYTES; i++) isolate_image[i] = 8'h00;
    endtask

    task automatic fill_raw_mask(input logic [15:0] divider);
        mask_image[0] = divider[7:0];
        mask_image[1] = divider[15:8];
        mask_image[2] = 8'h3f; mask_image[3] = 8'h20; // raw set pindirs, 31
        mask_image[4] = 8'h1f; mask_image[5] = 8'h20; // raw set pins, 31
        mask_image[6] = 8'h01; mask_image[7] = 8'h00; // jmp 1
        for (int i = 8; i < NBYTES; i++) mask_image[i] = 8'h00;
    endtask

    task automatic fill_sample(input logic [15:0] divider);
        sample_image[0] = divider[7:0];
        sample_image[1] = divider[15:8];
        sample_image[2] = 8'h21; sample_image[3] = 8'hc0; // wait 1 pin 1
        sample_image[4] = 8'h21; sample_image[5] = 8'h20; // set pindirs, 1
        sample_image[6] = 8'h01; sample_image[7] = 8'h20; // set pins, 1
        sample_image[8] = 8'h02; sample_image[9] = 8'h00; // jmp 2
        for (int i = 10; i < NBYTES; i++) sample_image[i] = 8'h00;
    endtask

    initial begin
        errors = 0;
        checks = 0;
        rst_n  = 1'b0;
        ena    = 1'b1;
        ui_in  = 8'h00;
        uio_in = 8'h00;

        $display("==============================================");
        $display(" tt shell H6 host load, TX, RX and four-bit pins");
        $display("==============================================");

        apply_reset();
        release_and_startup();

        // Incomplete image: 65 bytes must not start execution.
        fill_blink(16'd2);
        for (int i = 0; i < 65; i++) load_byte(blink_image[i]);
        wait_clks(20);
        check(uio_oe[5:2] == 4'b0, "65 bytes do not start execution");
        check_host_contract("incomplete");

        apply_reset();
        release_and_startup();
        load_image(blink_image);
        wait_protocol_drive(40);
        check(uio_oe[5:2] == 4'hf, "blink program drives protocol pins 0-3");
        check_host_contract("execute");

        begin
            logic [3:0] seen;
            int unsigned guard;
            seen = 4'b0;
            guard = 0;
            while (seen != 4'b1111) begin
                @(negedge clk);
                check_host_contract("blink");
                check(uio_oe[5:2] == 4'hf, "blink keeps protocol pins driven");
                case (uio_out[5:2])
                    4'h1: seen[0] = 1'b1;
                    4'h2: seen[1] = 1'b1;
                    4'h4: seen[2] = 1'b1;
                    4'h8: seen[3] = 1'b1;
                    default: ;
                endcase
                guard++;
                if (guard > 80) $fatal(1, "blink pattern timeout seen=0x%0h", seen);
            end
        end

        // A post-load request is a TX accept. The blink program does not
        // pull, so the byte remains buffered and cannot reload instruction
        // memory. Handshake completion must not disturb protocol execution.
        ui_in = 8'hff;
        #(3);
        uio_in[0] = 1'b1;
        wait_ack(1'b1);
        check(uio_oe[5:2] == 4'hf, "execution continues after TX accept");
        wait_clks(4);
        check(uio_out[1] == 1'b1, "TX acknowledge held while request held");
        uio_in[0] = 1'b0;
        wait_ack(1'b0);
        wait_clks(4);
        check(uio_oe[5:2] == 4'hf, "TX handshake did not reload the program");

        // Reset clears the program. Reload restores execution.
        apply_reset();
        wait_clks(4);
        check(uio_oe[5:2] == 4'b0, "reset releases protocol pins");
        release_and_startup();
        wait_clks(8);
        check(uio_oe[5:2] == 4'b0, "no execution before reload");
        load_image(blink_image);
        wait_protocol_drive(40);
        check(uio_oe[5:2] == 4'hf, "reload restores protocol drive");

        // Word 31 must execute, proving both instruction bytes loaded.
        apply_reset();
        release_and_startup();
        fill_word31(16'd2);
        load_image(word31_image);
        begin
            int unsigned guard;
            guard = 0;
            while (!((uio_oe[5:2] == 4'hf) && (uio_out[5:2] == 4'h5))) begin
                @(negedge clk);
                check_host_contract("word31");
                guard++;
                if (guard > 80) $fatal(1, "word 31 timeout");
            end
        end
        check(uio_out[5:2] == 4'h5, "word 31 produced pins=5");

        // Protocol activity must leave handshake pins isolated.
        apply_reset();
        release_and_startup();
        fill_isolate(16'd2);
        load_image(isolate_image);
        wait_protocol_drive(40);
        wait_clks(8);
        check(uio_oe[5:2] == 4'hf, "isolation program drives protocol pins 0-3");
        check(uio_out[5:2] == 4'hf, "isolation program drives protocol pins high");
        check(uio_out[6] == 1'b0, "uio[6] remains inactive RX valid");
        check(uio_oe[6] == 1'b1, "uio[6] remains an RX-valid output");
        check(uio_oe[1] == 1'b1, "uio[1] remains the acknowledge output");
        check(uio_oe[0] == 1'b0, "uio[0] remains an input during protocol drive");
        check(uio_oe[7] == 1'b0, "uio[7] remains an input during protocol drive");
        check_host_contract("isolate");

        // Raw oversized masks apply only the lower four bits on the shell.
        apply_reset();
        release_and_startup();
        fill_raw_mask(16'd2);
        load_image(mask_image);
        wait_protocol_drive(40);
        wait_clks(8);
        check(uio_oe[5:2] == 4'hf, "raw set pindirs, 31 drives protocol pins 0-3");
        check(uio_out[5:2] == 4'hf, "raw set pins, 31 drives protocol pins high");
        check_host_contract("rawmask");

        // Synchronized protocol sampling: wait until pin 1 is high.
        apply_reset();
        release_and_startup();
        fill_sample(16'd2);
        load_image(sample_image);
        wait_clks(16);
        check(uio_oe[2] == 1'b0, "wait holds while pin 1 is low");
        uio_in[3] = 1'b1; // protocol pin 1 on uio[3]
        wait_protocol_drive(40);
        check(uio_oe[2] == 1'b1, "sampled pin 1 releases wait and drives pin 0");
        check(uio_out[2] == 1'b1, "pin 0 driven high after sample");
        check_host_contract("sample");

        // UART TX on protocol pin 0 / uio[2]. Divider 8 keeps the bench short
        // while still checking start, data, stop and consecutive payloads.
        apply_reset();
        release_and_startup();
        begin
            logic [7:0] uart_image [0:NBYTES-1];
            uart_image[0] = 8'h08;
            uart_image[1] = 8'h00;
            uart_image[2] = 8'h21; uart_image[3] = 8'h20; // set pindirs, 1
            uart_image[4] = 8'h00; uart_image[5] = 8'h60; // pull
            uart_image[6] = 8'h00; uart_image[7] = 8'h20; // set pins, 0
            uart_image[8] = 8'h47; uart_image[9] = 8'h20; // set x, 7
            uart_image[10] = 8'h00; uart_image[11] = 8'h40; // out
            uart_image[12] = 8'h44; uart_image[13] = 8'h00; // jmp x--, 4
            uart_image[14] = 8'h01; uart_image[15] = 8'h20; // set pins, 1
            uart_image[16] = 8'h01; uart_image[17] = 8'h00; // jmp 1
            for (int i = 18; i < NBYTES; i++) uart_image[i] = 8'h00;
            load_image(uart_image);
        end
        wait_protocol_drive(40);
        check(uio_out[2] == 1'b1, "UART idle high before first payload");
        tx_byte(8'hA5);
        check_uart_frame(8'hA5, 8);
        tx_byte(8'hA5);
        check_uart_frame(8'hA5, 8);
        // Held request produces exactly one accept and one frame.
        ui_in = 8'h3C;
        #(3);
        uio_in[0] = 1'b1;
        wait_ack(1'b1);
        check(uio_out[1] == 1'b1, "held TX request keeps acknowledge high");
        check_uart_frame(8'h3C, 8);
        wait_clks(16);
        check(uio_out[1] == 1'b1, "acknowledge remains high while request held");
        check(uio_out[2] == 1'b1, "held request did not start a second frame");
        uio_in[0] = 1'b0;
        wait_ack(1'b0);
        // Reset mid-frame, reload, recover.
        tx_byte(8'h96);
        begin
            int unsigned guard;
            guard = 0;
            while (uio_out[2] !== 1'b0) begin
                @(negedge clk);
                guard++;
                if (guard > 80) $fatal(1, "UART start missing before reset");
            end
        end
        apply_reset();
        release_and_startup();
        begin
            logic [7:0] uart_image [0:NBYTES-1];
            uart_image[0] = 8'h08;
            uart_image[1] = 8'h00;
            uart_image[2] = 8'h21; uart_image[3] = 8'h20;
            uart_image[4] = 8'h00; uart_image[5] = 8'h60;
            uart_image[6] = 8'h00; uart_image[7] = 8'h20;
            uart_image[8] = 8'h47; uart_image[9] = 8'h20;
            uart_image[10] = 8'h00; uart_image[11] = 8'h40;
            uart_image[12] = 8'h44; uart_image[13] = 8'h00;
            uart_image[14] = 8'h01; uart_image[15] = 8'h20;
            uart_image[16] = 8'h01; uart_image[17] = 8'h00;
            for (int i = 18; i < NBYTES; i++) uart_image[i] = 8'h00;
            load_image(uart_image);
        end
        wait_protocol_drive(40);
        tx_byte(8'h5A);
        check_uart_frame(8'h5A, 8);

        // Backpressure while pull is delayed: a second request is not
        // acknowledged until the buffered byte is consumed.
        apply_reset();
        release_and_startup();
        begin
            logic [7:0] hold_image [0:NBYTES-1];
            hold_image[0] = 8'h04;
            hold_image[1] = 8'h00;
            hold_image[2] = 8'h21; hold_image[3] = 8'h20; // set pindirs, 1
            hold_image[4] = 8'h01; hold_image[5] = 8'h34; // set pins, 1 [20]
            hold_image[6] = 8'h00; hold_image[7] = 8'h60; // pull
            hold_image[8] = 8'h02; hold_image[9] = 8'h00; // jmp 2
            for (int i = 10; i < NBYTES; i++) hold_image[i] = 8'h00;
            load_image(hold_image);
        end
        wait_protocol_drive(40);
        tx_byte(8'h11);
        ui_in = 8'h22;
        #(3);
        uio_in[0] = 1'b1;
        wait_clks(6);
        check(uio_out[1] == 1'b0, "second TX request withheld while buffer full");
        begin
            int unsigned guard;
            guard = 0;
            while (uio_out[1] !== 1'b1) begin
                @(negedge clk);
                guard++;
                if (guard > 120) $fatal(1, "refill acknowledge timeout");
            end
        end
        check(uio_out[1] == 1'b1, "refill acknowledged after consume");
        uio_in[0] = 1'b0;
        wait_ack(1'b0);

        // H5 RX handshake through external pins. These programs sample
        // protocol pin 0, so a held pin level produces 0xFF or 0x00.
        apply_reset();
        release_and_startup();
        check(uo_out == 8'h00, "R01 uo_out zero after reset");
        check(uio_out[6] == 1'b0, "R01 rx_valid zero after reset");
        begin
            logic [7:0] rx_image [0:NBYTES-1];
            int unsigned guard;
            logic [7:0] sampled;
            rx_image[0] = 8'h08;
            rx_image[1] = 8'h00;
            rx_image[2] = 8'h47; rx_image[3] = 8'h20; // set x, 7
            rx_image[4] = 8'h00; rx_image[5] = 8'h80; // in pin 0
            rx_image[6] = 8'h41; rx_image[7] = 8'h00; // jmp x--, 1
            rx_image[8] = 8'h00; rx_image[9] = 8'hA0; // push
            rx_image[10] = 8'h00; rx_image[11] = 8'h00; // jmp 0
            for (int i = 12; i < NBYTES; i++) rx_image[i] = 8'h00;

            uio_in[2] = 1'b1; // protocol pin 0 high
            for (int i = 0; i < 65; i++) load_byte(rx_image[i]);
            wait_clks(20);
            check(uio_out[6] == 1'b0, "R02 RX inactive before execution");
            check(uo_out == 8'h00, "R02 uo_out idle before execution");
            load_byte(rx_image[65]);

            guard = 0;
            while (uo_out !== 8'hFF) begin
                @(negedge clk);
                check(uio_out[6] == 1'b0, "R03 valid low while first payload appears");
                guard++;
                if (guard > 400) $fatal(1, "R03 payload timeout");
            end
            check(uio_out[6] == 1'b0, "R03 preparation keeps valid low");
            sampled = uo_out;
            @(negedge clk);
            check(uo_out == sampled, "R03 data stable for the preparation clock");
            guard = 0;
            while (uio_out[6] !== 1'b1) begin
                @(negedge clk);
                check(uo_out == 8'hFF, "R03 data stable before valid");
                guard++;
                if (guard > 8) $fatal(1, "R03 valid timeout");
            end
            check(uo_out == 8'hFF, "R03 payload presented with valid");
            // Arm the next sampled byte before the following sample loop.
            uio_in[2] = 1'b0;

            wait_clks(6);
            check(uio_out[6] == 1'b1, "R04 valid held during delayed acknowledge");
            check(uo_out == 8'hFF, "R04 data stable during delayed acknowledge");
            #(3);
            uio_in[7] = 1'b1;
            wait_clks(1);
            guard = 0;
            while (uio_out[6] !== 1'b0) begin
                @(negedge clk);
                guard++;
                if (guard > 12) $fatal(1, "R04 valid drop timeout");
            end
            check(uo_out == 8'hFF, "R04 data held after valid withdrawal");
            wait_clks(8);
            check(uio_out[6] == 1'b0, "R06 valid stays low while ack held");
            check(uo_out == 8'hFF, "R06 payload held while ack held");
            wait_clks(160);
            check(uo_out == 8'hFF, "R07 blocked push did not overwrite presented data");
            uio_in[7] = 1'b0;

            // After ack falls, the unread engine byte can retire and the
            // waiting push can replace it with 0x00.
            guard = 0;
            while (uo_out !== 8'h00) begin
                @(negedge clk);
                guard++;
                if (guard > 400) $fatal(1, "R08 replacement timeout");
            end
            check(uio_out[6] == 1'b0, "R08 replacement prepares with valid low");
            guard = 0;
            while (uio_out[6] !== 1'b1) begin
                @(negedge clk);
                check(uo_out == 8'h00, "R08 replacement data stable before valid");
                guard++;
                if (guard > 8) $fatal(1, "R08 valid timeout");
            end
            #(3);
            uio_in[7] = 1'b1;
            guard = 0;
            while (uio_out[6] !== 1'b0) begin
                @(negedge clk);
                guard++;
                if (guard > 12) $fatal(1, "R08 valid drop timeout");
            end
            uio_in[7] = 1'b0;
            uio_in[2] = 1'b1;

            // Identical consecutive payloads with pin 0 held high again.
            guard = 0;
            while (!((uio_out[6] === 1'b1) && (uo_out === 8'hFF))) begin
                @(negedge clk);
                guard++;
                if (guard > 400) $fatal(1, "R09 first identical payload timeout");
            end
            #(3);
            uio_in[7] = 1'b1;
            guard = 0;
            while (uio_out[6] !== 1'b0) begin
                @(negedge clk);
                guard++;
                if (guard > 12) $fatal(1, "R09 first valid drop timeout");
            end
            uio_in[7] = 1'b0;
            guard = 0;
            while (uio_out[6] !== 1'b1) begin
                @(negedge clk);
                guard++;
                if (guard > 400) $fatal(1, "R09 second identical payload timeout");
            end
            check(uo_out == 8'hFF, "R09 second identical payload value");
            #(3);
            uio_in[7] = 1'b1;
            guard = 0;
            while (uio_out[6] !== 1'b0) begin
                @(negedge clk);
                guard++;
                if (guard > 12) $fatal(1, "R09 second valid drop timeout");
            end
            uio_in[7] = 1'b0;
        end

        // Divider 434: valid withdrawal must not wait for an instruction tick.
        apply_reset();
        release_and_startup();
        begin
            logic [7:0] rx_image [0:NBYTES-1];
            int unsigned guard;
            int unsigned clocks;
            rx_image[0] = 8'hB2;
            rx_image[1] = 8'h01;
            rx_image[2] = 8'h47; rx_image[3] = 8'h20;
            rx_image[4] = 8'h00; rx_image[5] = 8'h80;
            rx_image[6] = 8'h41; rx_image[7] = 8'h00;
            rx_image[8] = 8'h00; rx_image[9] = 8'hA0;
            rx_image[10] = 8'h00; rx_image[11] = 8'h00;
            for (int i = 12; i < NBYTES; i++) rx_image[i] = 8'h00;
            uio_in[2] = 1'b1;
            load_image(rx_image);
            guard = 0;
            while (uio_out[6] !== 1'b1) begin
                @(negedge clk);
                guard++;
                if (guard > 20000) $fatal(1, "R05 divider 434 valid timeout");
            end
            check(uo_out == 8'hFF, "R05 divider 434 payload");
            #(3);
            uio_in[7] = 1'b1;
            clocks = 0;
            while (uio_out[6] !== 1'b0) begin
                @(negedge clk);
                clocks++;
                if (clocks > 12) $fatal(1, "R05 valid waited for divider-434 tick");
            end
            check(clocks <= 12, "R05 divider-independent valid withdrawal");
            uio_in[7] = 1'b0;
        end

        // Reset abort while RX valid is high.
        apply_reset();
        release_and_startup();
        begin
            logic [7:0] rx_image [0:NBYTES-1];
            int unsigned guard;
            rx_image[0] = 8'h04;
            rx_image[1] = 8'h00;
            rx_image[2] = 8'h47; rx_image[3] = 8'h20;
            rx_image[4] = 8'h00; rx_image[5] = 8'h80;
            rx_image[6] = 8'h41; rx_image[7] = 8'h00;
            rx_image[8] = 8'h00; rx_image[9] = 8'hA0;
            rx_image[10] = 8'h00; rx_image[11] = 8'h00;
            for (int i = 12; i < NBYTES; i++) rx_image[i] = 8'h00;
            uio_in[2] = 1'b1;
            load_image(rx_image);
            guard = 0;
            while (uio_out[6] !== 1'b1) begin
                @(negedge clk);
                guard++;
                if (guard > 400) $fatal(1, "R10 valid timeout before reset");
            end
            apply_reset();
            check(uio_out[6] == 1'b0, "R10 reset clears rx_valid");
            check(uo_out == 8'h00, "R10 reset clears uo_out");
        end

        // TX accept while RX is blocked, then RX completion while TX
        // request remains outstanding.
        release_and_startup();
        begin
            logic [7:0] rx_tx_image [0:NBYTES-1];
            int unsigned guard;
            rx_tx_image[0] = 8'h02;
            rx_tx_image[1] = 8'h00;
            rx_tx_image[2] = 8'h47; rx_tx_image[3] = 8'h20; // set x, 7
            rx_tx_image[4] = 8'h00; rx_tx_image[5] = 8'h80; // in pin 0
            rx_tx_image[6] = 8'h41; rx_tx_image[7] = 8'h00; // jmp x--, 1
            rx_tx_image[8] = 8'h00; rx_tx_image[9] = 8'hA0; // push
            rx_tx_image[10] = 8'h00; rx_tx_image[11] = 8'h60; // pull
            rx_tx_image[12] = 8'h03; rx_tx_image[13] = 8'h00; // jmp 3
            for (int i = 14; i < NBYTES; i++) rx_tx_image[i] = 8'h00;
            uio_in[2] = 1'b1;
            load_image(rx_tx_image);
            guard = 0;
            while (uio_out[6] !== 1'b1) begin
                @(negedge clk);
                guard++;
                if (guard > 200) $fatal(1, "R11 RX valid timeout");
            end
            ui_in = 8'hD4;
            #(3);
            uio_in[0] = 1'b1;
            wait_ack(1'b1);
            check(uio_out[6] == 1'b1, "R11 RX valid remains while TX accepted");
            check(uo_out == 8'hFF, "R11 RX payload unchanged by TX accept");
            #(3);
            uio_in[7] = 1'b1;
            guard = 0;
            while (uio_out[6] !== 1'b0) begin
                @(negedge clk);
                guard++;
                if (guard > 12) $fatal(1, "R11 RX valid drop timeout");
            end
            check(uio_out[1] == 1'b1, "R11 TX acknowledge remains while RX completes");
            uio_in[7] = 1'b0;
            uio_in[0] = 1'b0;
            wait_ack(1'b0);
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
