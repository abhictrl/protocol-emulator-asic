`timescale 1ns/1ps

// RTL-only differential test. The tick model does not know how the engine
// prepares instructions; compare committed state and handshakes every clock.
module pio_trace_tb;
    logic clk;
    logic [19:0] drive;
    logic [36:0] expected;
    logic [36:0] actual;
    logic [4:0] pins, pindirs;
    logic ready;
    integer fd, count, fields;

    initial clk = 1'b0;
    always #10 clk <= ~clk;

    pio_sm #(.LOAD_UART_IMAGE(1'b0)) dut (
        .clk(clk), .rst_n(drive[19]), .run(drive[18]),
        .wr_stb(drive[17]), .wr_data(drive[16:9]),
        .din_valid(drive[8]), .din(drive[7:0]), .din_ready(ready),
        .pins(pins), .pindirs(pindirs)
    );
    assign actual = {ready, dut.pc, dut.x_reg, dut.osr, dut.hold, pindirs, pins};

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
            fields = $fscanf(fd, "%h %h", drive, expected);
        end
        if (!$feof(fd) || fields == 1 || count == 0) $fatal(1, "Invalid trace");
        $fclose(fd);
        $display(" TEST PASSED: %0d model/RTL clocks", count);
        $finish;
    end
endmodule
