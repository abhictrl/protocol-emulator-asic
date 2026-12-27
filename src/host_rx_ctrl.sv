`default_nettype none

// host_rx_ctrl.sv
// Four-phase host RX handshake around the existing one-byte engine store.
//
// pio_sm retains the RX payload and occupancy. This module presents a
// registered external rx_valid, consumes synchronized rx_ack, and holds
// rx_read until the engine reports rx_read_accept. It does not keep a
// second payload register.
//
// Occupancy is the registered engine flag. After that flag is observed,
// the payload has already been stable for one complete ASIC clock, so
// IDLE may raise rx_valid on that observing edge. Same-tick replacement
// is recognized from rx_read_accept while occupancy remains high; the
// controller then returns to IDLE for a fresh preparation interval.
//
// rx_read is combinational from registered state and synchronized ACK.
// That lets WAIT_ACK_LOW present the retirement request as soon as
// rx_ack_sync falls, including on the cycle before an eligible tick.
// rx_read does not depend on rx_read_accept.

module host_rx_ctrl (
    input  wire clk,
    input  wire rst_n_int,
    input  wire host_ready,
    input  wire run,
    input  wire rx_full,
    input  wire rx_ack_sync,
    input  wire rx_read_accept,
    output wire rx_valid,
    output wire rx_read
);

    localparam logic [1:0] IDLE         = 2'd0;
    localparam logic [1:0] VALID        = 2'd1;
    localparam logic [1:0] WAIT_ACK_LOW = 2'd2;
    localparam logic [1:0] RETIRE       = 2'd3;

    logic [1:0] state_q;
    logic       rx_valid_q;

    assign rx_valid = rx_valid_q;
    assign rx_read  = rst_n_int && host_ready && run &&
                      (((state_q == WAIT_ACK_LOW) && !rx_ack_sync) ||
                       (state_q == RETIRE));

    always_ff @(posedge clk or negedge rst_n_int) begin
        if (!rst_n_int) begin
            state_q    <= IDLE;
            rx_valid_q <= 1'b0;
        end else if (!host_ready || !run) begin
            state_q    <= IDLE;
            rx_valid_q <= 1'b0;
        end else begin
            unique case (state_q)
                IDLE: begin
                    rx_valid_q <= 1'b0;
                    // rx_full is registered engine occupancy. Observing it
                    // here is already one clock after the payload became
                    // visible on the engine data register.
                    if (rx_full && !rx_ack_sync) begin
                        rx_valid_q <= 1'b1;
                        state_q    <= VALID;
                    end
                end
                VALID: begin
                    rx_valid_q <= 1'b1;
                    if (rx_ack_sync) begin
                        rx_valid_q <= 1'b0;
                        state_q    <= WAIT_ACK_LOW;
                    end
                end
                WAIT_ACK_LOW: begin
                    rx_valid_q <= 1'b0;
                    if (!rx_ack_sync) begin
                        if (rx_read_accept) begin
                            state_q <= IDLE;
                        end else begin
                            state_q <= RETIRE;
                        end
                    end
                end
                RETIRE: begin
                    rx_valid_q <= 1'b0;
                    if (rx_read_accept) begin
                        state_q <= IDLE;
                    end
                end
                default: begin
                    state_q    <= IDLE;
                    rx_valid_q <= 1'b0;
                end
            endcase
        end
    end

endmodule

`default_nettype wire
