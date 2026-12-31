`timescale 1ns/1ps

// pio_sm_tb.sv
// Self-checking bench for the pin engine's hardcoded UART transmit program.
// 50 MHz, CLK_DIV 434: one instruction tick is one bit.
//
// Stimulus changes on negedge. Pins are sampled on negedge. The first sample
// of a frame is the negedge on which pins[0] is already the start bit.

module pio_sm_tb;

    localparam int CLK_DIV      = 434;
    localparam int BITS_PER_FRM = 10;

    logic       clk;
    logic       rst_n;
    logic [7:0] din;
    logic       din_valid;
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
    int unsigned frames_checked;

    pio_sm #(
        .CLK_DIV(CLK_DIV),
        .LOAD_UART_IMAGE(1'b1)
    ) dut (
        .clk      (clk),
        .rst_n    (rst_n),
        .run      (1'b1),
        .wr_stb   (1'b0),
        .wr_data  (8'h00),
        .din      (din),
        .din_valid(din_valid),
        .pin_in   (4'b0),
        .rx_read  (1'b0),
        .din_ready(din_ready),
        .din_consume(din_consume),
        .pins     (pins),
        .pindirs  (pindirs),
        .isr      (isr),
        .rx_data  (rx_data),
        .rx_valid (rx_valid),
        .rx_read_accept(rx_read_accept),
        .load_complete(load_complete)
    );

    wire _unused_load_complete = &{load_complete, din_consume, rx_read_accept};

    pio_exec_chk u_pio_chk (
        .clk(clk), .rst_n(rst_n), .run(1'b1),
        .div_reg(dut.div_reg), .div_lim(dut.div_lim), .div_cnt(dut.div_cnt),
        .tick(dut.tick), .use_prep(dut.use_prep), .pc(dut.pc),
        .x_reg(dut.x_reg), .osr(dut.osr), .isr(isr), .pins(pins),
        .pindirs(pindirs), .hold(dut.hold), .rx_data(rx_data),
        .rx_valid(rx_valid), .din_valid(din_valid), .din_consume(din_consume),
        .take_din(dut.take_din)
    );

    // 50 MHz. Nonblocking so Verilator 5.032 -Wall does not fail on BLKSEQ.
    initial clk = 1'b0;
    always #10 clk <= ~clk;

    initial begin
        #(20ms);
        $fatal(1, "Watchdog timeout at %0t", $time);
    end

    task automatic check_bit(
        input logic  actual,
        input logic  expected,
        input string what
    );
        if (actual !== expected) begin
            errors++;
            if (errors <= 40) begin
                $display("ERROR @%0t: %s got=%0b expected=%0b",
                         $time, what, actual, expected);
            end
            if (errors >= 200) begin
                $fatal(1, "Too many errors");
            end
        end
    endtask

    // Current time is sample 0 of the start bit. Returns on the last stop sample.
    task automatic check_frame(input logic [7:0] data);
        logic [9:0] exp_frame;
        logic       exp_bit;
        string      tag;

        exp_frame = {1'b1, data, 1'b0};
        for (int bit_i = 0; bit_i < BITS_PER_FRM; bit_i++) begin
            exp_bit = exp_frame[bit_i];
            for (int c = 0; c < CLK_DIV; c++) begin
                if ((bit_i != 0) || (c != 0)) begin
                    @(negedge clk);
                end
                $sformat(tag, "frame 0x%02h bit %0d clk %0d", data, bit_i, c);
                check_bit(pins[0], exp_bit, {tag, " tx"});
                check_bit(pins[3:1] == 3'b0, 1'b1, {tag, " pins[3:1]"});
                check_bit(pindirs == 4'b1, 1'b1, {tag, " pindirs"});
                check_bit(rx_valid, 1'b0, {tag, " rx_valid"});
            end
        end
        frames_checked++;
    endtask

    // Present a byte and return on the first start-bit sample.
    task automatic wait_start(input logic [7:0] data);
        int guard;
        din       = data;
        din_valid = 1'b1;
        guard     = 0;
        do begin
            @(negedge clk);
            if (din_ready) begin
                din_valid = 1'b0;
            end
            guard++;
            if (guard > (4 * CLK_DIV)) begin
                $fatal(1, "start bit did not arrive for 0x%02h", data);
            end
        end while (pins[0] !== 1'b0);
    endtask

    task automatic expect_idle(input int n);
        for (int i = 0; i < n; i++) begin
            @(negedge clk);
            check_bit(pins[0], 1'b1, "idle tx");
            check_bit(rx_valid, 1'b0, "idle rx_valid");
        end
    endtask

    initial begin
        errors         = 0;
        frames_checked = 0;
        rst_n          = 1'b0;
        din            = 8'h00;
        din_valid      = 1'b0;

        $timeformat(-9, 0, " ns", 12);
        $display("==============================================");
        $display(" pio_sm UART program  CLK_DIV=%0d", CLK_DIV);
        $display("==============================================");

        repeat (4) @(negedge clk);
        rst_n = 1'b1;
        repeat (2) @(negedge clk);
        check_bit(pins[0], 1'b1, "reset tx");
        check_bit(pindirs == 4'b0, 1'b1, "reset pindirs");
        check_bit(rx_valid, 1'b0, "reset rx_valid");
        check_bit(isr == 8'h00, 1'b1, "reset isr");
        check_bit(rx_data == 8'h00, 1'b1, "reset rx_data");

        $display("[1] directed bytes");
        wait_start(8'h00);
        check_frame(8'h00);
        expect_idle(CLK_DIV);
        wait_start(8'hFF);
        check_frame(8'hFF);
        expect_idle(20);
        wait_start(8'h55);
        check_frame(8'h55);
        expect_idle(1);
        wait_start(8'hAA);
        check_frame(8'hAA);
        expect_idle(1);
        wait_start(8'h01);
        check_frame(8'h01);
        expect_idle(1);
        wait_start(8'h80);
        check_frame(8'h80);
        expect_idle(1);
        wait_start(8'hA5);
        check_frame(8'hA5);
        expect_idle(CLK_DIV);

        $display("[2] back-to-back frames");
        wait_start(8'h12);
        din       = 8'h34;
        din_valid = 1'b1;
        check_frame(8'h12);
        @(negedge clk);
        check_bit(pins[0], 1'b0, "second start");
        if (din_ready) begin
            din_valid = 1'b0;
        end
        din       = 8'h56;
        din_valid = 1'b1;
        check_frame(8'h34);
        @(negedge clk);
        check_bit(pins[0], 1'b0, "third start");
        din_valid = 1'b0;
        check_frame(8'h56);
        expect_idle(CLK_DIV);

        $display("[3] reset mid-frame");
        wait_start(8'h96);
        repeat (CLK_DIV + (CLK_DIV / 2)) @(posedge clk);
        #4;
        rst_n = 1'b0;
        #1;
        check_bit(pins[0], 1'b1, "async reset tx");
        check_bit(pindirs == 4'b0, 1'b1, "async reset dirs");
        check_bit(rx_valid, 1'b0, "async reset rx_valid");
        @(negedge clk);
        rst_n     = 1'b1;
        din_valid = 1'b0;
        expect_idle(10);
        wait_start(8'h3C);
        check_frame(8'h3C);
        expect_idle(10);

        $display("==============================================");
        $display(" frames checked: %0d", frames_checked);
        $display(" errors:         %0d", errors);
        if (errors == 0) begin
            $display(" TEST PASSED");
            $display("==============================================");
            $finish;
        end else begin
            $display(" TEST FAILED");
            $fatal(1, "TEST FAILED with %0d error(s)", errors);
        end
    end

endmodule
