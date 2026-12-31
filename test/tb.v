`default_nettype none
`timescale 1ns / 1ps

/* This testbench just instantiates the module and makes some convenient wires
   that can be driven / tested by the cocotb test.py.
*/
module tb ();

  // Dump the signals to a FST file. You can view it with gtkwave or surfer.
  initial begin
    $dumpfile("tb.fst");
    $dumpvars(0, tb);
    #1;
  end

  // Wire up the inputs and outputs:
  reg clk;
  reg rst_n;
  reg ena;
  reg [7:0] ui_in;
  reg [7:0] uio_in;
  wire [7:0] uo_out;
  wire [7:0] uio_out;
  wire [7:0] uio_oe;

  tt_um_abhictrl_protocol_emulator user_project (
      .ui_in  (ui_in),    // Dedicated inputs
      .uo_out (uo_out),   // Dedicated outputs
      .uio_in (uio_in),   // IOs: Input path
      .uio_out(uio_out),  // IOs: Output path
      .uio_oe (uio_oe),   // IOs: Enable path (active high: 0=input, 1=output)
      .ena    (ena),      // enable - goes high when design is selected
      .clk    (clk),      // clock
      .rst_n  (rst_n)     // not reset
  );

`ifndef GL_TEST
  // RTL-only simulation checkers. Gate-level netlists do not expose the
  // internal probes required by the conservation and engine properties.
  shell_h7_chk u_h7_chk (
      .clk(clk),
      .rst_n(rst_n),
      .ui_in(ui_in),
      .uo_out(uo_out),
      .uio_in(uio_in),
      .uio_out(uio_out),
      .uio_oe(uio_oe),
      .rst_n_int(user_project.rst_n_int),
      .req_sync(user_project.req_sync),
      .rx_ack_sync(user_project.rx_ack_sync),
      .host_ready(user_project.host_ready),
      .load_wr_stb(user_project.load_wr_stb),
      .host_ack(user_project.host_ack),
      .run(user_project.run),
      .tx_accept(user_project.tx_accept),
      .tx_data(user_project.tx_data),
      .tx_full(user_project.tx_full),
      .din_ready(user_project.din_ready),
      .din_consume(user_project.din_consume),
      .rx_valid(user_project.rx_valid),
      .rx_read(user_project.rx_read),
      .rx_read_accept(user_project.rx_read_accept),
      .rx_full(user_project.rx_full),
      .rx_data(user_project.rx_data),
      .load_complete(user_project.load_complete),
      .nwritten(user_project.u_pio.nwritten),
      .pc(user_project.u_pio.pc),
      .x_reg(user_project.u_pio.x_reg),
      .osr(user_project.u_pio.osr),
      .isr(user_project.isr),
      .pins(user_project.pins),
      .pindirs(user_project.pindirs),
      .hold(user_project.u_pio.hold),
      .div_reg(user_project.u_pio.div_reg),
      .div_lim(user_project.u_pio.div_lim),
      .div_cnt(user_project.u_pio.div_cnt),
      .tick(user_project.u_pio.tick),
      .use_prep(user_project.u_pio.use_prep),
      .take_din(user_project.u_pio.take_din)
  );
`endif

endmodule
