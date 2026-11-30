`default_nettype none

// tt_um_abhictrl_protocol_emulator.sv
// Tiny Tapeout CMOS5L 8x4 bring-up top-level shell (wrapping Milestone 1 uart_tx).
//
// Clock:     50 MHz (CLOCK_PERIOD = 20 ns in src/config.json)
// Baud:      115200 (CLKS_PER_BIT = round(50e6 / 115200) = 434; 115207.4 Hz, 64 ppm)
//
// Pinout (bring-up baseline prior to Milestone 2 programmable I/O engine):
//   ui_in[7:0]  : tx_data_in[7:0]
//   uio_in[0]   : tx_start (1-cycle active-high pulse, honored in IDLE)
//   uo_out[0]   : tx (registered, async reset high)
//   uo_out[1]   : tx_busy (registered, async reset low)
//   uo_out[7:2] : 0
//   uio_out     : 0
//   uio_oe      : 0 (all bidirectional pins configured as inputs)
//
// Output registering adds 1 clock of pipeline latency relative to uart_tx's
// combinational Moore outputs, eliminating state-transition glitches on chip pins.

module tt_um_abhictrl_protocol_emulator (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered, so you can ignore it
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);

    localparam int CLKS_PER_BIT = 434;

    logic tx_raw;
    logic tx_busy_raw;
    logic tx_q;
    logic tx_busy_q;

    uart_tx #(
        .CLKS_PER_BIT(CLKS_PER_BIT)
    ) u_uart_tx (
        .clk       (clk),
        .rst_n     (rst_n),
        .tx_start  (uio_in[0]),
        .tx_data_in(ui_in),
        .tx        (tx_raw),
        .tx_busy   (tx_busy_raw)
    );

    // Register pin outputs to avoid combinational glitches during FSM transitions.
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            tx_q      <= 1'b1;
            tx_busy_q <= 1'b0;
        end else begin
            tx_q      <= tx_raw;
            tx_busy_q <= tx_busy_raw;
        end
    end

    assign uo_out  = {6'b0, tx_busy_q, tx_q};
    assign uio_out = 8'b0;
    assign uio_oe  = 8'b0;

    wire _unused = &{ena, uio_in[7:1], 1'b0};

endmodule

`default_nettype wire
