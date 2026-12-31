`timescale 1ns/1ps

// Standalone H6 pin-engine bench. Directed cases use independent expected
// pin, direction, ISR and delay values rather than the tick model.

module pio_pins_tb;
    localparam int CLK_NS = 20;

    logic       clk;
    logic       rst_n;
    logic       run;
    logic       wr_stb;
    logic [7:0] wr_data;
    logic [3:0] pin_in;
    logic       din_ready;
    logic       din_consume;
    logic [3:0] pins;
    logic [3:0] pindirs;
    logic [7:0] isr;
    logic [7:0] rx_data;
    logic       rx_valid;
    logic       rx_read_accept;
    logic       load_complete;

    int unsigned errors;
    int unsigned checks;

    pio_sm #(
        .LOAD_UART_IMAGE(1'b0)
    ) dut (
        .clk            (clk),
        .rst_n          (rst_n),
        .run            (run),
        .wr_stb         (wr_stb),
        .wr_data        (wr_data),
        .din            (8'h00),
        .din_valid      (1'b0),
        .pin_in         (pin_in),
        .rx_read        (1'b0),
        .din_ready      (din_ready),
        .din_consume    (din_consume),
        .pins           (pins),
        .pindirs        (pindirs),
        .isr            (isr),
        .rx_data        (rx_data),
        .rx_valid       (rx_valid),
        .rx_read_accept (rx_read_accept),
        .load_complete  (load_complete)
    );

    wire _unused = &{din_ready, din_consume, rx_data, rx_valid, rx_read_accept,
                     load_complete, 1'b0};

    pio_exec_chk u_pio_chk (
        .clk(clk), .rst_n(rst_n), .run(run),
        .div_reg(dut.div_reg), .div_lim(dut.div_lim), .div_cnt(dut.div_cnt),
        .tick(dut.tick), .use_prep(dut.use_prep), .pc(dut.pc),
        .x_reg(dut.x_reg), .osr(dut.osr), .isr(isr), .pins(pins),
        .pindirs(pindirs), .hold(dut.hold), .rx_data(rx_data),
        .rx_valid(rx_valid), .din_valid(1'b0), .din_consume(din_consume),
        .take_din(dut.take_din)
    );

    initial clk = 1'b0;
    always #(CLK_NS/2) clk <= ~clk;

    initial begin
        #(4ms);
        $fatal(1, "Watchdog timeout at %0t", $time);
    end

    task automatic check(input logic cond, input string what);
        checks++;
        if (!cond) begin
            errors++;
            $display("ERROR @%0t: %s pins=%h dirs=%h isr=%h pc=%0d hold=%0d",
                     $time, what, pins, pindirs, isr, dut.pc, dut.hold);
            if (errors >= 40) $fatal(1, "Too many errors");
        end
    endtask

    task automatic wait_clks(input int unsigned n);
        repeat (n) @(negedge clk);
    endtask

    task automatic apply_reset();
        rst_n  = 1'b0;
        run    = 1'b0;
        wr_stb = 1'b0;
        wr_data = 8'h00;
        pin_in = 4'b0;
        wait_clks(3);
        check(pins === 4'b0001, "reset pins=0001");
        check(pindirs === 4'b0000, "reset pindirs=0000");
        check(isr === 8'h00, "reset isr=0");
    endtask

    task automatic write_byte(input logic [7:0] value);
        wr_data = value;
        wr_stb  = 1'b1;
        @(negedge clk);
        wr_stb  = 1'b0;
        @(negedge clk);
    endtask

    task automatic load_words(input logic [15:0] divider, input logic [15:0] words [0:31]);
        int i;
        write_byte(divider[7:0]);
        write_byte(divider[15:8]);
        for (i = 0; i < 32; i++) begin
            write_byte(words[i][7:0]);
            write_byte(words[i][15:8]);
        end
        run = 1'b1;
    endtask

    task automatic fill_zero(output logic [15:0] words [0:31]);
        int i;
        for (i = 0; i < 32; i++) words[i] = 16'h0000;
    endtask

    task automatic wait_pins(input logic [3:0] value, input int unsigned timeout_clks);
        int unsigned guard;
        guard = 0;
        while (pins !== value) begin
            @(negedge clk);
            guard++;
            if (guard > timeout_clks) $fatal(1, "pins timeout waiting for %h", value);
        end
    endtask

    task automatic wait_pc(input logic [4:0] value, input int unsigned timeout_clks);
        int unsigned guard;
        guard = 0;
        while (dut.pc !== value) begin
            @(negedge clk);
            guard++;
            if (guard > timeout_clks) $fatal(1, "pc timeout waiting for %0d", value);
        end
    endtask

    initial begin
        logic [15:0] words [0:31];
        int unsigned clocks;
        int pin;

        errors = 0;
        checks = 0;
        rst_n = 1'b0;
        run = 1'b0;
        wr_stb = 1'b0;
        wr_data = 8'h00;
        pin_in = 4'b0;

        $display("==============================================");
        $display(" pio_sm H6 four-bit pin bench");
        $display("==============================================");

        apply_reset();
        @(negedge clk);
        rst_n = 1'b1;
        wait_clks(2);

        // Legal pin indexes 0-3 operate independently.
        fill_zero(words);
        words[0] = 16'h202F; // set pindirs, 15
        words[1] = 16'h2000; // set pins, 0
        words[2] = 16'h2061; // set pin 0, 1
        words[3] = 16'h2063; // set pin 1, 1
        words[4] = 16'h2065; // set pin 2, 1
        words[5] = 16'h2067; // set pin 3, 1
        words[6] = 16'h0006; // jmp 6
        load_words(16'd2, words);
        wait_pins(4'h0, 40);
        wait_pins(4'h1, 40);
        check(pins === 4'h1, "legal pin 0 write");
        wait_pins(4'h3, 20);
        check(pins === 4'h3, "legal pin 1 write preserves pin 0");
        wait_pins(4'h7, 20);
        check(pins === 4'h7, "legal pin 2 write preserves pins 1:0");
        wait_pins(4'hF, 20);
        check(pins === 4'hF, "legal pin 3 write preserves pins 2:0");
        check(pindirs === 4'hF, "legal pindirs mask 15");

        // High physical inputs sample independently on each legal pin.
        apply_reset();
        @(negedge clk);
        rst_n = 1'b1;
        fill_zero(words);
        words[0] = 16'h8000; // in pin 0
        words[1] = 16'h8001; // in pin 1
        words[2] = 16'h8002; // in pin 2
        words[3] = 16'h8003; // in pin 3
        words[4] = 16'h0004; // jmp 4
        pin_in = 4'b1010;
        load_words(16'd2, words);
        wait_pc(5'd4, 80);
        check(isr === 8'hA0, "independent samples of pins 0-3 from 4'b1010");

        pin_in = 4'b1111;
        apply_reset();
        @(negedge clk);
        rst_n = 1'b1;
        fill_zero(words);
        words[0] = 16'h8003; // in pin 3
        words[1] = 16'h0001;
        pin_in = 4'b1111;
        load_words(16'd2, words);
        wait_pc(5'd1, 40);
        check(isr === 8'h80, "pin 3 samples high physical input");

        // Invalid single-pin writes leave pins unchanged and keep delay.
        apply_reset();
        @(negedge clk);
        rst_n = 1'b1;
        fill_zero(words);
        words[0] = 16'h202F; // set pindirs, 15
        words[1] = 16'h2004; // set pins, 4 so pin 0 is low
        words[2] = 16'h2269; // set pin 4, 1 [2]
        words[3] = 16'h2008; // set pins, 8
        words[4] = 16'h0004;
        load_words(16'd2, words);
        wait_pins(4'h4, 40);
        wait_pc(5'd2, 20);
        check(pins === 4'h4, "invalid set pin 4 does not alias pin 0");
        wait_pc(5'd3, 20);
        check(dut.hold === 5'd2, "ignored set pin retains delay 2");
        clocks = 0;
        while (pins !== 4'h8) begin
            check(pins === 4'h4, "ignored set pin delay holds previous pins");
            @(negedge clk);
            clocks++;
            if (clocks > 20) $fatal(1, "ignored set pin delay timeout");
        end
        check(clocks >= 4, "ignored set pin delay occupies multiple clocks");

        apply_reset();
        @(negedge clk);
        rst_n = 1'b1;
        fill_zero(words);
        words[0] = 16'h2021; // set pindirs, 1
        words[1] = 16'h2291; // set pindir 8, 1 [2]
        words[2] = 16'h202F; // set pindirs, 15
        words[3] = 16'h0003;
        load_words(16'd2, words);
        wait_pc(5'd2, 40);
        check(pindirs === 4'h1, "invalid set pindir does not change directions");
        check(dut.hold === 5'd2, "ignored set pindir retains delay 2");

        // Invalid in shifts zero into a nonzero ISR.
        apply_reset();
        @(negedge clk);
        rst_n = 1'b1;
        fill_zero(words);
        words[0] = 16'h8000; // in pin 0
        words[1] = 16'h8004; // in pin 4
        words[2] = 16'h801F; // in pin 31
        words[3] = 16'h0003;
        pin_in = 4'b1111;
        load_words(16'd2, words);
        wait_pc(5'd1, 40);
        check(isr === 8'h80, "legal in pin 0 shifts a one");
        wait_pc(5'd2, 20);
        check(isr === 8'h40, "invalid in pin 4 shifts zero into nonzero ISR");
        wait_pc(5'd3, 20);
        check(isr === 8'h20, "invalid in pin 31 shifts zero into nonzero ISR");

        // Invalid wait 0 succeeds; invalid wait 1 stalls.
        apply_reset();
        @(negedge clk);
        rst_n = 1'b1;
        fill_zero(words);
        words[0] = 16'hC005; // wait 0 pin 5
        words[1] = 16'h2007; // set pins, 7
        words[2] = 16'h0002;
        pin_in = 4'b1111;
        load_words(16'd2, words);
        wait_pins(4'h7, 40);
        check(pins === 4'h7, "invalid wait 0 succeeds");

        apply_reset();
        @(negedge clk);
        rst_n = 1'b1;
        fill_zero(words);
        words[0] = 16'hC029; // wait 1 pin 9
        words[1] = 16'h2007;
        words[2] = 16'h0002;
        pin_in = 4'b1111;
        load_words(16'd2, words);
        wait_clks(30);
        check(dut.pc === 5'd0, "invalid wait 1 stalls");
        check(pins === 4'h1, "invalid wait 1 leaves reset pins");

        // Invalid jmp pin falls through, including indexes 8-31, even if pin 0 is high.
        apply_reset();
        @(negedge clk);
        rst_n = 1'b1;
        fill_zero(words);
        words[0] = 16'h0864; // jmp pin 8, 4
        words[1] = 16'h2002; // set pins, 2
        words[2] = 16'h0002;
        words[4] = 16'h2008; // set pins, 8
        words[5] = 16'h0005;
        pin_in = 4'b0001;
        load_words(16'd2, words);
        wait_pins(4'h2, 40);
        check(pins === 4'h2, "jmp pin 8 falls through while pin 0 is high");

        apply_reset();
        @(negedge clk);
        rst_n = 1'b1;
        fill_zero(words);
        words[0] = 16'h1F64; // jmp pin 31, 4
        words[1] = 16'h2004;
        words[2] = 16'h0002;
        words[4] = 16'h2008;
        pin_in = 4'b1111;
        load_words(16'd2, words);
        wait_pins(4'h4, 40);
        check(pins === 4'h4, "jmp pin 31 falls through with all inputs high");

        // Legal jmp pin still uses the complete index.
        apply_reset();
        @(negedge clk);
        rst_n = 1'b1;
        fill_zero(words);
        words[0] = 16'h0364; // jmp pin 3, 4
        words[1] = 16'h2002;
        words[2] = 16'h0002;
        words[4] = 16'h2008;
        words[5] = 16'h0005;
        pin_in = 4'b1000;
        load_words(16'd2, words);
        wait_pins(4'h8, 40);
        check(pins === 4'h8, "legal jmp pin 3 takes the branch");

        // Raw oversized masks apply only the lower four bits.
        apply_reset();
        @(negedge clk);
        rst_n = 1'b1;
        fill_zero(words);
        words[0] = 16'h203F; // set pindirs, 31
        words[1] = 16'h201F; // set pins, 31
        words[2] = 16'h0002;
        load_words(16'd2, words);
        wait_pins(4'hF, 40);
        check(pindirs === 4'hF, "raw set pindirs, 31 applies lower four bits");
        check(pins === 4'hF, "raw set pins, 31 applies lower four bits");

        apply_reset();
        @(negedge clk);
        rst_n = 1'b1;
        fill_zero(words);
        words[0] = 16'h202F;
        words[1] = 16'h2010; // set pins, 16 -> 0
        words[2] = 16'h0002;
        load_words(16'd2, words);
        wait_pc(5'd2, 40);
        check(pins === 4'h0, "raw set pins, 16 applies lower four bits");

        // out preserves pins 1-3.
        apply_reset();
        @(negedge clk);
        rst_n = 1'b1;
        fill_zero(words);
        words[0] = 16'h202F;
        words[1] = 16'h200E; // set pins, 14
        words[2] = 16'h6000; // pull, will stall without din
        words[3] = 16'h0003;
        load_words(16'd2, words);
        wait_pins(4'hE, 40);
        check(pins[3:1] === 3'h7, "pins 1-3 set before out");

        apply_reset();
        @(negedge clk);
        rst_n = 1'b1;
        fill_zero(words);
        words[0] = 16'h202F;
        words[1] = 16'h200E; // set pins, 14
        words[2] = 16'h4000; // out, osr is 0 so pin 0 becomes 0
        words[3] = 16'h0003;
        load_words(16'd2, words);
        wait_pins(4'hE, 40);
        wait_pc(5'd3, 20);
        check(pins === 4'hE, "out preserves pins 1-3");

        // set x still accepts 31.
        apply_reset();
        @(negedge clk);
        rst_n = 1'b1;
        fill_zero(words);
        words[0] = 16'h205F; // set x, 31
        words[1] = 16'h0001;
        load_words(16'd2, words);
        wait_pc(5'd1, 40);
        check(dut.x_reg === 8'd31, "set x, 31 remains legal");

        // Exercise remaining invalid single-pin indexes 5-15 with no alias.
        for (pin = 5; pin < 16; pin++) begin
            apply_reset();
            @(negedge clk);
            rst_n = 1'b1;
            fill_zero(words);
            words[0] = 16'h202F;
            words[1] = 16'h200A; // set pins, 10
            words[2] = 16'h2060 | 16'((pin << 1) | 1); // set pin N, 1
            words[3] = 16'h0003;
            load_words(16'd2, words);
            wait_pc(5'd3, 40);
            check(pins === 4'hA, $sformatf("invalid set pin %0d leaves pins unchanged", pin));
        end

        // Reset and reload restore four-bit pin state.
        apply_reset();
        @(negedge clk);
        rst_n = 1'b1;
        fill_zero(words);
        words[0] = 16'h202F;
        words[1] = 16'h200F;
        words[2] = 16'h0002;
        load_words(16'd2, words);
        wait_pins(4'hF, 40);
        apply_reset();
        check(pins === 4'b0001, "reload reset restores pins=0001");
        @(negedge clk);
        rst_n = 1'b1;
        fill_zero(words);
        words[0] = 16'h2021;
        words[1] = 16'h2001;
        words[2] = 16'h0002;
        load_words(16'd2, words);
        wait_pc(5'd2, 40);
        check(pindirs === 4'h1, "reload drives only pin 0");
        check(pins === 4'h1, "reload restores pin 0 high");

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
