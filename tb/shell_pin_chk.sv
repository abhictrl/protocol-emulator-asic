`default_nettype none
`timescale 1ns/1ps
/* verilator lint_off SYNCASYNCNET */
/* verilator lint_off UNUSEDSIGNAL */

// Simulation-only shell pin-ownership checker.
module shell_pin_chk (
    input wire       clk,
    input wire       rst_n,
    input wire       rst_n_int,
    input wire       run,
    input wire [7:0] uio_out,
    input wire [7:0] uio_oe,
    input wire [7:0] uo_out,
    input wire [7:0] rx_data,
    input wire       host_ack,
    input wire       rx_valid,
    input wire [3:0] pins,
    input wire [3:0] pindirs
);
    logic rst_d;
    logic rst_dd;
    initial begin
        rst_d = 1'b1;
        rst_dd = 1'b1;
        $display("H7 checker enabled: shell_pin_chk");
    end

    always @(negedge clk or negedge rst_n or negedge rst_n_int) begin
        if (!rst_n || !rst_n_int) begin
            if (!clk && !rst_dd) begin
                if (uio_oe !== 8'h42)
                    $fatal(1, "F_RESET_OE: reset output-enable is 0x%02h, expected 0x42", uio_oe);
                if (uio_out[1] !== 1'b0 || uio_out[6] !== 1'b0)
                    $fatal(1, "F_RESET_HS: acknowledge or rx_valid high during reset");
                if (uo_out !== 8'h00)
                    $fatal(1, "F_RESET_UO: uo_out not zero during reset");
                if (uio_oe[5:2] !== 4'b0)
                    $fatal(1, "F_RESET_PROTO: protocol pins not released during reset");
            end
            rst_dd <= rst_d;
            rst_d <= 1'b0;
        end else begin
            rst_d <= 1'b1;
            rst_dd <= 1'b1;
        end
    end

    always @(negedge clk) begin
        if (uio_oe[0] !== 1'b0)
            $fatal(1, "F_OE_REQ: uio[0] is ASIC-driven");
        if (uio_oe[7] !== 1'b0)
            $fatal(1, "F_OE_RXACK: uio[7] is ASIC-driven");
        if (uio_oe[1] !== 1'b1)
            $fatal(1, "F_OE_ACK: uio[1] is not ASIC-driven");
        if (uio_oe[6] !== 1'b1)
            $fatal(1, "F_OE_VALID: uio[6] is not ASIC-driven");
        if (uio_oe[5:2] !== pindirs)
            $fatal(1, "F_OE_PROTO: protocol enables escaped uio[5:2] mapping");
        if (uio_out[5:2] !== pins)
            $fatal(1, "F_OUT_PROTO: protocol outputs escaped uio[5:2] mapping");
        if (uio_out[1] !== host_ack)
            $fatal(1, "F_OUT_ACK: uio[1] does not match host_ack");
        if (uio_out[6] !== rx_valid)
            $fatal(1, "F_OUT_VALID: uio[6] does not match rx_valid");
        if (uo_out !== rx_data)
            $fatal(1, "F_UO_RX: uo_out does not match RX data");
        if ((!rst_n_int || !run) && uio_oe[5:2] !== 4'b0)
            $fatal(1, "F_LOAD_PROTO: protocol pins driven during reset or loading");
    end

`ifdef VERILATOR
    ap_oe_inputs: assert property (
        @(negedge clk) (uio_oe[0] == 1'b0) && (uio_oe[7] == 1'b0)
    ) else $fatal(1, "F_OE_SVA: host input pins became ASIC-driven");
`endif
endmodule

/* verilator lint_on UNUSEDSIGNAL */
/* verilator lint_on SYNCASYNCNET */
`default_nettype wire
