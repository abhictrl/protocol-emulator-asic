`default_nettype none
`timescale 1ns/1ps

// Test-only pin handshake fixture. Not a behavioral ASIC.
module host_smoke_fixture (
    input  wire [7:0] ui_in,
    output reg  [7:0] uo_out,
    input  wire [7:0] uio_in,
    output reg  [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);
    assign uio_oe = 8'b0100_0010; // uio[1] ack, uio[6] rx_valid

    reg        captured;
    reg        ack_pending;
    reg        ack_drop_pending;
    reg        rx_armed;
    reg        rx_done;
    reg        rx_drop_pending;
    reg [7:0]  rx_hold;
    integer    rx_stable;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            uio_out   <= 8'h00;
            uo_out    <= 8'h00;
            captured  <= 1'b0;
            ack_pending <= 1'b0;
            ack_drop_pending <= 1'b0;
            rx_armed  <= 1'b0;
            rx_done   <= 1'b0;
            rx_drop_pending <= 1'b0;
            rx_hold   <= 8'h3C;
            rx_stable <= 0;
        end else begin
            if (uio_in[0] && !uio_out[1] && !captured && !ack_pending) begin
                ack_pending <= 1'b1;
            end else if (ack_pending && uio_in[0] && !uio_out[1]) begin
                captured <= 1'b1;
                ack_pending <= 1'b0;
                uio_out[1] <= 1'b1;
            end else if (!uio_in[0] && uio_out[1] && !ack_drop_pending) begin
                ack_drop_pending <= 1'b1;
            end else if (ack_drop_pending && !uio_in[0] && uio_out[1]) begin
                uio_out[1] <= 1'b0;
                captured <= 1'b0;
                ack_drop_pending <= 1'b0;
            end

            if (!rx_done && !rx_armed && !uio_out[6] && !uio_in[7]) begin
                uo_out    <= rx_hold;
                rx_armed  <= 1'b1;
                rx_stable <= 0;
            end else if (rx_armed && !uio_out[6]) begin
                if (rx_stable >= 1) begin
                    uio_out[6] <= 1'b1;
                end else begin
                    rx_stable <= rx_stable + 1;
                end
            end else if (uio_out[6] && uio_in[7] && !rx_drop_pending) begin
                rx_drop_pending <= 1'b1;
            end else if (rx_drop_pending && uio_out[6]) begin
                uio_out[6] <= 1'b0;
                rx_armed   <= 1'b0;
                rx_done    <= 1'b1;
                rx_drop_pending <= 1'b0;
            end
        end
    end

    wire _unused = &{ena, ui_in, 1'b0};
endmodule

module tb_host_smoke;
    reg clk;
    reg rst_n;
    reg ena;
    reg [7:0] ui_in;
    reg [7:0] uio_in;
    wire [7:0] uo_out;
    wire [7:0] uio_out;
    wire [7:0] uio_oe;

    host_smoke_fixture dut (
        .ui_in  (ui_in),
        .uo_out (uo_out),
        .uio_in (uio_in),
        .uio_out(uio_out),
        .uio_oe (uio_oe),
        .ena    (ena),
        .clk    (clk),
        .rst_n  (rst_n)
    );
endmodule
