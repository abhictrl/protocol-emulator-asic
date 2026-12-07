`default_nettype none

// pio_sm.sv
// One pin state machine. Encoding and the UART program: docs/isa.md.
//
// On each tick (every CLK_DIV clocks) at most MAX_CHAIN instructions run,
// instant ones first, then one scheduling instruction that holds the pins
// for 1+delay ticks. pull stalls without moving pc when din_valid is low.
//
// MAX_CHAIN is 4 because that chain is one cycle of logic. The UART program
// uses three (jmp, pull, set pins). A 32-deep chain synthesizes to tens of
// thousands of gates and does not place on an 8x4 tile.

module pio_sm #(
    parameter int CLK_DIV = 434,
    parameter bit LOAD_UART_IMAGE = 1'b1
) (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       run,
    input  logic       wr_stb,
    input  logic [7:0] wr_data,
    input  logic [7:0] din,
    input  logic       din_valid,
    output logic       din_ready,
    output logic [4:0] pins,
    output logic [4:0] pindirs
);

    logic [15:0]       imem [0:31];
    logic [4:0]        pc;
    logic [7:0]        x_reg;
    logic [7:0]        osr;
    logic [4:0]        pins_q;
    logic [4:0]        dirs_q;
    logic [4:0]        hold;
    logic [15:0]       div_cnt;
    logic [15:0]       div_reg;
    logic [6:0]        nwritten;
    logic [4:0]        word_i;
    logic [15:0]       div_lim;

    // Longest UART chain is jmp + pull + set pins. Four leaves one spare step.
    localparam int MAX_CHAIN = 4;

    logic [4:0]        pc_n;
    logic [7:0]        x_n;
    logic [7:0]        osr_n;
    logic [4:0]        pins_n;
    logic [4:0]        dirs_n;
    logic [4:0]        hold_n;
    logic              take_din;
    logic              stepped;
    logic [15:0]       iw;

    assign pins    = pins_q;
    assign pindirs = dirs_q;
    assign div_lim = (div_reg == 16'd0) ? 16'd1 : div_reg;
    assign word_i  = nwritten[5:1] - 5'd1;

    always_comb begin
        pc_n     = pc;
        x_n      = x_reg;
        osr_n    = osr;
        pins_n   = pins_q;
        dirs_n   = dirs_q;
        hold_n   = '0;
        take_din = 1'b0;
        stepped  = 1'b0;
        iw       = '0;

        if (hold != 5'd0) begin
            hold_n  = hold - 5'd1;
            stepped = 1'b1;
        end else begin
            for (int step = 0; step < MAX_CHAIN; step++) begin
                if (!stepped) begin
                    iw = imem[pc_n];
                    unique case (iw[15:13])
                        3'b000: begin
                            if (iw[7:5] == 3'b001) begin
                                pc_n = (x_n == 8'd0) ? iw[4:0] : (pc_n + 5'd1);
                            end else if (iw[7:5] == 3'b010) begin
                                if (x_n != 8'd0) begin
                                    x_n  = x_n - 8'd1;
                                    pc_n = iw[4:0];
                                end else begin
                                    pc_n = pc_n + 5'd1;
                                end
                            end else begin
                                pc_n = iw[4:0];
                            end
                        end
                        3'b001: begin
                            if (iw[7:5] == 3'b000) begin
                                pins_n  = iw[4:0];
                                pc_n    = pc_n + 5'd1;
                                hold_n  = iw[12:8];
                                stepped = 1'b1;
                            end else if (iw[7:5] == 3'b001) begin
                                dirs_n  = iw[4:0];
                                pc_n    = pc_n + 5'd1;
                                hold_n  = iw[12:8];
                                stepped = 1'b1;
                            end else if (iw[7:5] == 3'b010) begin
                                x_n  = {3'b000, iw[4:0]};
                                pc_n = pc_n + 5'd1;
                            end else begin
                                pc_n = pc_n + 5'd1;
                            end
                        end
                        3'b010: begin
                            pins_n[0] = osr_n[0];
                            osr_n     = {1'b0, osr_n[7:1]};
                            pc_n      = pc_n + 5'd1;
                            hold_n    = iw[12:8];
                            stepped   = 1'b1;
                        end
                        3'b011: begin
                            if (!din_valid) begin
                                stepped = 1'b1;
                            end else begin
                                osr_n    = din;
                                take_din = 1'b1;
                                pc_n     = pc_n + 5'd1;
                            end
                        end
                        default: begin
                            pc_n = pc_n + 5'd1;
                        end
                    endcase
                end
            end
        end
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            pc        <= '0;
            x_reg     <= '0;
            osr       <= '0;
            pins_q    <= 5'b00001;
            dirs_q    <= '0;
            hold      <= '0;
            div_cnt   <= '0;
            div_reg   <= CLK_DIV[15:0];
            nwritten  <= '0;
            din_ready <= 1'b0;
            for (int i = 0; i < 32; i++) begin
                imem[i] <= 16'h0000;
            end
            if (LOAD_UART_IMAGE) begin
                imem[0] <= 16'h6000; // pull
                imem[1] <= 16'h2000; // set pins, 0
                imem[2] <= 16'h2047; // set x, 7
                imem[3] <= 16'h4000; // out
                imem[4] <= 16'h0043; // jmp x--, 3
                imem[5] <= 16'h2001; // set pins, 1
                imem[6] <= 16'h0000; // jmp 0
            end
        end else begin
            din_ready <= 1'b0;
            if (!run && wr_stb && (nwritten < 7'd66)) begin
                if (nwritten == 7'd0) begin
                    div_reg[7:0] <= wr_data;
                end else if (nwritten == 7'd1) begin
                    div_reg[15:8] <= wr_data;
                end else if (nwritten[0] == 1'b0) begin
                    imem[word_i][7:0] <= wr_data;
                end else begin
                    imem[word_i][15:8] <= wr_data;
                end
                nwritten <= nwritten + 7'd1;
            end
            if (run) begin
                if (div_cnt == div_lim - 16'd1) begin
                    div_cnt   <= '0;
                    pc        <= pc_n;
                    x_reg     <= x_n;
                    osr       <= osr_n;
                    pins_q    <= pins_n;
                    dirs_q    <= dirs_n;
                    hold      <= hold_n;
                    din_ready <= take_din;
                end else begin
                    div_cnt <= div_cnt + 16'd1;
                end
            end else begin
                div_cnt <= '0;
            end
        end
    end

endmodule

`default_nettype wire
