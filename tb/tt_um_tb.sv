`timescale 1ns/1ps

// tt_um_tb.sv
// Loads the UART program through the host port, then checks one 8-N-1 frame.
// Reset clears the program: a later byte does not transmit until the host
// loads the engine again.

module tt_um_tb;

    localparam int CLK_DIV      = 434;
    localparam int BITS_PER_FRM = 10;
    localparam int NBYTES       = 66;

    logic       clk;
    logic       rst_n;
    logic       ena;
    logic [7:0] ui_in;
    logic [7:0] uio_in;
    logic [7:0] uo_out;
    logic [7:0] uio_out;
    logic [7:0] uio_oe;

    int unsigned errors;

    // clk_div 434, then the UART program, low byte first. Words 7..31 are jmp 0.
    logic [7:0] image [0:NBYTES-1];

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

    initial clk = 1'b0;
    always #10 clk <= ~clk;

    initial begin
        #(30ms);
        $fatal(1, "Watchdog timeout at %0t", $time);
    end

    task automatic check_bit(
        input logic  actual,
        input logic  expected,
        input string what
    );
        if (actual !== expected) begin
            errors++;
            if (errors <= 20) begin
                $display("ERROR @%0t: %s got=%0b expected=%0b",
                         $time, what, actual, expected);
            end
            if (errors >= 50) begin
                $fatal(1, "Too many errors");
            end
        end
    endtask

    task automatic write_byte(input logic [7:0] data);
        ui_in     = data;
        uio_in    = 8'h01; // strobe, run low
        @(negedge clk);
        uio_in    = 8'h00;
        @(negedge clk);
    endtask

    task automatic load_image();
        for (int i = 0; i < NBYTES; i++) begin
            write_byte(image[i]);
        end
    endtask

    // Called on the first start-bit sample. Returns on the last stop sample.
    task automatic check_frame(input logic [7:0] data);
        logic [9:0] exp_frame;
        logic       exp_bit;
        exp_frame = {1'b1, data, 1'b0};
        for (int bit_i = 0; bit_i < BITS_PER_FRM; bit_i++) begin
            exp_bit = exp_frame[bit_i];
            for (int c = 0; c < CLK_DIV; c++) begin
                if ((bit_i != 0) || (c != 0)) begin
                    @(negedge clk);
                end
                check_bit(uo_out[0], exp_bit, "tx");
                check_bit(uo_out[4:1] == 4'b0, 1'b1, "uo_out[4:1]");
                check_bit(uo_out[7:5] == 3'b0, 1'b1, "uo_out[7:5]");
                check_bit(uio_out[2], exp_bit, "uio tx");
                check_bit(uio_out[7:3] == 5'b0 && uio_out[1:0] == 2'b0, 1'b1, "uio_out host");
                check_bit(uio_oe == 8'h04, 1'b1, "uio_oe");
                check_bit(uio_oe[1:0] == 2'b0 && uio_oe[7] == 1'b0, 1'b1, "host pins released");
            end
        end
    endtask

    task automatic send(input logic [7:0] data);
        int guard;
        ui_in  = data;
        uio_in = 8'h03; // run and valid
        guard  = 0;
        do begin
            @(negedge clk);
            guard++;
            if (guard > (6 * CLK_DIV)) begin
                $fatal(1, "start bit missing for 0x%02h", data);
            end
        end while (uo_out[0] !== 1'b0);
        uio_in = 8'h02; // keep running, drop valid
        check_frame(data);
    endtask

    initial begin
        errors = 0;
        rst_n  = 1'b0;
        ena    = 1'b1;
        ui_in  = 8'h00;
        uio_in = 8'h00;

        image[0] = 8'hB2;
        image[1] = 8'h01;
        image[2] = 8'h21; image[3] = 8'h20; // set pindirs, 1
        image[4] = 8'h00; image[5] = 8'h60; // pull
        image[6] = 8'h00; image[7] = 8'h20; // set pins, 0
        image[8] = 8'h47; image[9] = 8'h20; // set x, 7
        image[10] = 8'h00; image[11] = 8'h40; // out
        image[12] = 8'h44; image[13] = 8'h00; // jmp x--, 4
        image[14] = 8'h01; image[15] = 8'h20; // set pins, 1
        image[16] = 8'h01; image[17] = 8'h00; // jmp 1
        for (int i = 18; i < NBYTES; i++) begin
            image[i] = 8'h00;
        end

        $display("==============================================");
        $display(" tt shell host load");
        $display("==============================================");

        repeat (4) @(negedge clk);
        rst_n = 1'b1;
        repeat (2) @(negedge clk);
        check_bit(uo_out[0], 1'b1, "reset idle");

        load_image();
        send(8'hA5);
        @(negedge clk);
        check_bit(uo_out[0], 1'b1, "after frame");

        // Reset drops the program. A byte must not leave the idle line.
        rst_n = 1'b0;
        @(negedge clk);
        rst_n  = 1'b1;
        uio_in = 8'h00;
        ui_in  = 8'h00;
        repeat (4) @(negedge clk);
        ui_in  = 8'h55;
        uio_in = 8'h03;
        repeat (2 * CLK_DIV) @(negedge clk);
        check_bit(uo_out[0], 1'b1, "no transmit before reload");

        uio_in = 8'h00;
        load_image();
        send(8'h55);
        @(negedge clk);
        check_bit(uo_out[0], 1'b1, "after reload frame");

        // Receive path: sample pin 1, push the byte, then host-read it.
        rst_n = 1'b0;
        @(negedge clk);
        rst_n  = 1'b1;
        uio_in = 8'h00;
        ui_in  = 8'h00;
        repeat (4) @(negedge clk);
        write_byte(8'h05); // divider 5
        write_byte(8'h00);
        write_byte(8'h47); write_byte(8'h20); // set x, 7
        write_byte(8'h01); write_byte(8'h80); // in pin 1
        write_byte(8'h41); write_byte(8'h00); // jmp x--, 1
        write_byte(8'h00); write_byte(8'ha0); // push
        write_byte(8'h04); write_byte(8'h00); // jmp 4
        for (int i = 12; i < 64; i++) begin
            write_byte(8'h00);
        end
        uio_in = 8'h08; // pin 1 high before run so the synchronizer settles
        repeat (4) @(negedge clk);
        uio_in = 8'h0a; // run, pin 1 high on uio[3]
        begin
            int guard;
            guard = 0;
            do begin
                @(negedge clk);
                guard++;
                if (guard > 200) begin
                    $fatal(1, "push did not present a received byte");
                end
            end while (uo_out !== 8'hff);
        end
        check_bit(uio_oe[1:0] == 2'b0 && uio_oe[7] == 1'b0, 1'b1, "rx host pins");
        uio_in = 8'h8a; // rx_read
        repeat (12) @(negedge clk);
        uio_in = 8'h0a;
        @(negedge clk);
        check_bit(uo_out == 8'h01, 1'b1, "rx_read returns the pin view");

        if (errors == 0) begin
            $display(" TEST PASSED");
            $finish;
        end else begin
            $fatal(1, "TEST FAILED with %0d error(s)", errors);
        end
    end

endmodule
