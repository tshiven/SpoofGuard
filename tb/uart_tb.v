// Test wrapper: uart_tx wired to uart_rx. With force_en the cocotb test drives the
// receiver's input line itself (to inject glitches, bad stop bits, odd baud rates).
`default_nettype none
module uart_tb #(parameter CLKS_PER_BIT = 8) (
    input  wire       clk, rst,
    input  wire [7:0] tx_data,
    input  wire       tx_valid,
    output wire       tx_ready,
    output wire       txd,
    input  wire       force_en, force_val,
    output wire [7:0] rx_data,
    output wire       rx_valid, rx_frame_err
);
    wire rxd = force_en ? force_val : txd;
    uart_tx #(.CLKS_PER_BIT(CLKS_PER_BIT)) tx (.clk(clk), .rst(rst), .data(tx_data),
        .valid(tx_valid), .ready(tx_ready), .txd(txd));
    uart_rx #(.CLKS_PER_BIT(CLKS_PER_BIT)) rx (.clk(clk), .rst(rst), .rxd(rxd),
        .data(rx_data), .valid(rx_valid), .frame_err(rx_frame_err));
endmodule
`default_nettype wire
