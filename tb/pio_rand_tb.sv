`timescale 1ns/1ps
/* verilator lint_off SYNCASYNCNET */
/* verilator lint_off UNUSEDSIGNAL */

// Randomized standalone-engine differential bench. Expected architectural
// state comes from the Python tick model. Combinational consume/accept events
// are sampled before the committing posedge; registered state is compared on
// the following negedge. pio_exec_chk remains enabled.
module pio_rand_tb;
    logic clk;
    logic rst_n;
    logic run;
    logic [25:0] drive;
    logic [51:0] expected;
    logic [2:0] events;
    logic [51:0] actual;
    logic [3:0] pins, pindirs;
    logic [7:0] isr, rx_data;
    logic ready, rx_valid;
    logic load_complete;
    logic din_consume;
    logic rx_read_accept;
    logic consume_pre, accept_pre;
    integer fd, fail_fd, count, fields;
    integer obs_clocks, obs_ready, obs_consume, obs_accept, obs_wrap, obs_wrap_reset;
    integer cov_fd;
    string cov_path;
    logic [4:0] pc_d;
    logic hist;
    string trace_path;
    string fail_path;
    string field;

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

    function automatic string first_diff(input logic [51:0] exp, input logic [51:0] got);
        if (got[51] !== exp[51]) return "din_ready";
        if (got[50:46] !== exp[50:46]) return "pc";
        if (got[45:38] !== exp[45:38]) return "x";
        if (got[37:30] !== exp[37:30]) return "osr";
        if (got[29:25] !== exp[29:25]) return "hold";
        if (got[24:21] !== exp[24:21]) return "pindirs";
        if (got[20:17] !== exp[20:17]) return "pins";
        if (got[16:9] !== exp[16:9]) return "isr";
        if (got[8:1] !== exp[8:1]) return "rx_data";
        if (got[0] !== exp[0]) return "rx_valid";
        return "none";
    endfunction

    task automatic dump_fail(input string why);
        fail_fd = $fopen(fail_path, "w");
        $display("RAND FAIL clock=%0d field=%s drive=%h expected=%h actual=%h events=%h consume_pre=%0b accept_pre=%0b load_complete=%0b",
                 count, why, drive, expected, actual, events, consume_pre, accept_pre, load_complete);
        $display("  pc exp=%0d got=%0d x exp=%0d got=%0d osr exp=%0h got=%0h hold exp=%0d got=%0d",
                 expected[50:46], actual[50:46], expected[45:38], actual[45:38],
                 expected[37:30], actual[37:30], expected[29:25], actual[29:25]);
        $display("  pins exp=%0h got=%0h dirs exp=%0h got=%0h isr exp=%0h got=%0h rx exp=%0h/%0b got=%0h/%0b ready exp=%0b got=%0b",
                 expected[20:17], actual[20:17], expected[24:21], actual[24:21],
                 expected[16:9], actual[16:9], expected[8:1], expected[0],
                 rx_data, rx_valid, expected[51], ready);
        if (fail_fd != 0) begin
            $fwrite(fail_fd, "clock=%0d field=%s drive=%h expected=%h actual=%h events=%h consume_pre=%0b accept_pre=%0b load_complete=%0b\n",
                    count, why, drive, expected, actual, events, consume_pre, accept_pre, load_complete);
            $fclose(fail_fd);
        end
        $fatal(1, "randomized differential mismatch at clock %0d field %s", count, why);
    endtask

    initial begin
        if (!$value$plusargs("TRACE=%s", trace_path))
            trace_path = "obj_dir/pio_rand/trace.txt";
        if (!$value$plusargs("FAIL=%s", fail_path))
            fail_path = "obj_dir/pio_rand/fail.txt";
        if (!$value$plusargs("COV=%s", cov_path))
            cov_path = "obj_dir/pio_rand/rtl_coverage.txt";
        fd = $fopen(trace_path, "r");
        if (fd == 0) $fatal(1, "Cannot open randomized trace %s", trace_path);
        count = 0;
        drive = '0;
        expected = '0;
        events = '0;
        consume_pre = 1'b0;
        accept_pre = 1'b0;
        obs_clocks = 0;
        obs_ready = 0;
        obs_consume = 0;
        obs_accept = 0;
        obs_wrap = 0;
        obs_wrap_reset = 0;
        hist = 1'b0;
        pc_d = 5'd0;
        @(negedge clk);
        fields = $fscanf(fd, "%h %h %h", drive, expected, events);
        while (fields == 3) begin
            // Sample combinational consume/accept after stimulus is stable and
            // before the next posedge. Registered results are compared later.
            #8;
            consume_pre = din_consume;
            accept_pre = rx_read_accept;
            @(negedge clk);
            count++;
            obs_clocks++;
            if (ready) obs_ready++;
            if (consume_pre) obs_consume++;
            if (accept_pre) obs_accept++;
            if (hist && pc_d == 5'd31 && dut.pc == 5'd0) begin
                if (!rst_n)
                    obs_wrap_reset++;
                else
                    obs_wrap++;
            end
            if (actual !== expected)
                dump_fail(first_diff(expected, actual));
            if (load_complete !== events[2])
                dump_fail("load_complete");
            if (consume_pre !== events[0])
                dump_fail("din_consume");
            if (accept_pre !== events[1])
                dump_fail("rx_read_accept");
            pc_d = dut.pc;
            hist = 1'b1;
            #1;
            fields = $fscanf(fd, "%h %h %h", drive, expected, events);
        end
        if (!$feof(fd) || fields == 1 || fields == 2 || count == 0)
            $fatal(1, "Invalid randomized trace");
        $fclose(fd);
        $display(" RAND PASSED: %0d clocks ready=%0d consume=%0d accept=%0d wrap_running=%0d wrap_reset=%0d",
                 count, obs_ready, obs_consume, obs_accept, obs_wrap, obs_wrap_reset);
        cov_fd = $fopen(cov_path, "w");
        if (cov_fd != 0) begin
            $fwrite(cov_fd, "clocks=%0d\nready=%0d\nconsume=%0d\naccept=%0d\nwrap_running=%0d\nwrap_reset=%0d\n",
                    count, obs_ready, obs_consume, obs_accept, obs_wrap, obs_wrap_reset);
            $fclose(cov_fd);
        end
        $finish;
    end

    initial begin
        #200ms;
        $fatal(1, "randomized watchdog timeout at %0t", $time);
    end
endmodule
