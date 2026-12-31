`default_nettype none
`timescale 1ns/1ps
/* verilator lint_off SYNCASYNCNET */
/* verilator lint_off UNUSEDSIGNAL */

// Integrated simulation-only checker for the Tiny Tapeout shell.
// Instantiated only by RTL benches. Gate-level flows must not compile this file.
module shell_h7_chk (
    input wire       clk,
    input wire       rst_n,
    input wire [7:0] ui_in,
    input wire [7:0] uo_out,
    input wire [7:0] uio_in,
    input wire [7:0] uio_out,
    input wire [7:0] uio_oe,
    input wire       rst_n_int,
    input wire       req_sync,
    input wire       rx_ack_sync,
    input wire       host_ready,
    input wire       load_wr_stb,
    input wire       host_ack,
    input wire       run,
    input wire       tx_accept,
    input wire [7:0] tx_data,
    input wire       tx_full,
    input wire       din_ready,
    input wire       din_consume,
    input wire       rx_valid,
    input wire       rx_read,
    input wire       rx_read_accept,
    input wire       rx_full,
    input wire [7:0] rx_data,
    input wire       load_complete,
    input wire [6:0] nwritten,
    input wire [4:0] pc,
    input wire [7:0] x_reg,
    input wire [7:0] osr,
    input wire [7:0] isr,
    input wire [3:0] pins,
    input wire [3:0] pindirs,
    input wire [4:0] hold,
    input wire [15:0] div_reg,
    input wire [15:0] div_lim,
    input wire [15:0] div_cnt,
    input wire       tick,
    input wire       use_prep,
    input wire       take_din
);
    initial $display("H7 checker enabled: shell_h7_chk");

    cdc_startup_chk u_cdc_chk (
        .clk(clk),
        .rst_n(rst_n),
        .rst_n_int(rst_n_int),
        .tx_req_async(uio_in[0]),
        .rx_ack_async(uio_in[7]),
        .tx_req_sync(req_sync),
        .rx_ack_sync(rx_ack_sync),
        .host_ready(host_ready),
        .load_wr_stb(load_wr_stb),
        .tx_accept(tx_accept),
        .rx_read_accept(rx_read_accept)
    );

    load_exec_chk u_load_chk (
        .clk(clk),
        .rst_n_int(rst_n_int),
        .host_ready(host_ready),
        .req_sync(req_sync),
        .load_wr_stb(load_wr_stb),
        .host_ack(host_ack),
        .run(run),
        .load_complete(load_complete),
        .nwritten(nwritten),
        .tx_full(tx_full),
        .tx_accept(tx_accept),
        .pc(pc),
        .tick(tick)
    );

    tx_buf_chk u_tx_chk (
        .clk(clk),
        .rst_n_int(rst_n_int),
        .host_ready(host_ready),
        .run(run),
        .req_sync(req_sync),
        .host_ack(host_ack),
        .ui_in(ui_in),
        .tx_accept(tx_accept),
        .tx_data(tx_data),
        .tx_full(tx_full),
        .din_valid(tx_full),
        .din_consume(din_consume),
        .din_ready(din_ready),
        .tick(tick),
        .take_din(take_din),
        .use_prep(use_prep)
    );

    rx_path_chk u_rx_chk (
        .clk(clk),
        .rst_n_int(rst_n_int),
        .run(run),
        .rx_full(rx_full),
        .rx_data(rx_data),
        .uo_out(uo_out),
        .rx_valid(rx_valid),
        .rx_ack_sync(rx_ack_sync),
        .rx_read(rx_read),
        .rx_read_accept(rx_read_accept),
        .tick(tick)
    );

    pio_exec_chk u_pio_chk (
        .clk(clk),
        .rst_n(rst_n_int),
        .run(run),
        .div_reg(div_reg),
        .div_lim(div_lim),
        .div_cnt(div_cnt),
        .tick(tick),
        .use_prep(use_prep),
        .pc(pc),
        .x_reg(x_reg),
        .osr(osr),
        .isr(isr),
        .pins(pins),
        .pindirs(pindirs),
        .hold(hold),
        .rx_data(rx_data),
        .rx_valid(rx_full),
        .din_valid(tx_full),
        .din_consume(din_consume),
        .take_din(take_din)
    );

    shell_pin_chk u_pin_chk (
        .clk(clk),
        .rst_n(rst_n),
        .rst_n_int(rst_n_int),
        .run(run),
        .uio_out(uio_out),
        .uio_oe(uio_oe),
        .uo_out(uo_out),
        .rx_data(rx_data),
        .host_ack(host_ack),
        .rx_valid(rx_valid),
        .pins(pins),
        .pindirs(pindirs)
    );
endmodule

/* verilator lint_on UNUSEDSIGNAL */
/* verilator lint_on SYNCASYNCNET */
`default_nettype wire
