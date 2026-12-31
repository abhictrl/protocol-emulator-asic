`timescale 1ns/1ps
/* verilator lint_off SYNCASYNCNET */

// RTL-only differential test. The tick model does not know how the engine
// prepares instructions; compare committed state and handshakes every clock.
module pio_trace_tb;
    logic clk;
    logic rst_n;
    logic run;
    logic [25:0] drive;
    logic [51:0] expected;
    logic [51:0] actual;
    logic [3:0] pins, pindirs;
    logic [7:0] isr, rx_data;
    logic ready, rx_valid;
    logic load_complete;
    logic din_consume;
    logic rx_read_accept;
    integer fd, count, fields;

    initial clk = 1'b0;
    always #10 clk <= ~clk;

    pio_sm #(.LOAD_UART_IMAGE(1'b0)) dut (
        .clk(clk), .rst_n(rst_n), .run(run),
        .wr_stb(drive[23]), .wr_data(drive[22:15]),
        .din_valid(drive[14]), .din(drive[13:6]),
        .rx_read(drive[5]), .pin_in(drive[3:0]),
        .din_ready(ready), .din_consume(din_consume), .pins(pins), .pindirs(pindirs),
        .isr(isr), .rx_data(rx_data), .rx_valid(rx_valid),
        .rx_read_accept(rx_read_accept),
        .load_complete(load_complete)
    );
    wire _unused_load_complete = &{load_complete, din_consume, rx_read_accept};
    assign rst_n = drive[25];
    assign run = drive[24];

    pio_exec_chk u_pio_chk (
        .clk(clk), .rst_n(rst_n), .run(run),
        .div_reg(dut.div_reg), .div_lim(dut.div_lim), .div_cnt(dut.div_cnt),
        .tick(dut.tick), .use_prep(dut.use_prep), .pc(dut.pc),
        .x_reg(dut.x_reg), .osr(dut.osr), .isr(isr), .pins(pins),
        .pindirs(pindirs), .hold(dut.hold), .rx_data(rx_data),
        .rx_valid(rx_valid), .din_valid(drive[14]), .din_consume(din_consume),
        .take_din(dut.take_din)
    );
    assign actual = {ready, dut.pc, dut.x_reg, dut.osr, dut.hold, pindirs, pins,
                     isr, rx_data, rx_valid};

    initial begin
        fd = $fopen("obj_dir/pio_trace.txt", "r");
        if (fd == 0) $fatal(1, "Cannot open trace");
        count = 0;
        drive = '0;
        @(negedge clk);
        fields = $fscanf(fd, "%h %h", drive, expected);
        while (fields == 2) begin
            @(negedge clk);
            count++;
            if (actual !== expected)
                $fatal(1, "trace line %0d drive=%h expected=%h actual=%h",
                       count, drive, expected, actual);
            // Update stimulus after the negedge checker sample so run/reset
            // changes cannot race the settled observation of the completed cycle.
            #1;
            fields = $fscanf(fd, "%h %h", drive, expected);
        end
        if (!$feof(fd) || fields == 1 || count == 0) $fatal(1, "Invalid trace");
        $fclose(fd);
        $display(" TEST PASSED: %0d model/RTL clocks", count);
        $finish;
    end
endmodule
