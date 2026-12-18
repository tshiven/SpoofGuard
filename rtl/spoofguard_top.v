// Board top level for the Tang Primer 25K Dock: 50 MHz clock, the BL616 debugger's
// UART on two pins, and button S1 as reset. The button and the serial input are
// asynchronous, so both go through synchronizers (the reset also gets a short
// power-on hold so every register starts from a known state). All real work is in
// spoofguard_core.v; this file only adds uart_rx/uart_tx and the pins.
`default_nettype none

module spoofguard_top #(parameter CLKS_PER_BIT = 434, BUF_AW = 15, DET_WIN = 1000, DET_SETTLE = 5,
                        DET_SCAN = 10, DET_DWELL = 5, DET_PERSIST = 2) (
    input  wire clk,
    input  wire rst_btn,       // S1, active high
    input  wire uart_rx,
    output wire uart_tx
);
    // reset: asserted by the button or for 16 clocks after power-up; released synchronously
    reg [3:0] por;
    reg [1:0] rst_sync;
    initial begin por = 4'd0; rst_sync = 2'b11; end
    always @(posedge clk) begin
        if (por != 4'hF) por <= por + 1'b1;
        rst_sync <= {rst_sync[0], rst_btn | (por != 4'hF)};
    end
    wire rst = rst_sync[1];

    wire       rx_valid, rx_frame_err, tx_valid, tx_ready;
    wire [7:0] rx_data, tx_data;

    uart_rx #(.CLKS_PER_BIT(CLKS_PER_BIT)) urx (.clk(clk), .rst(rst), .rxd(uart_rx),
        .data(rx_data), .valid(rx_valid), .frame_err(rx_frame_err));
    uart_tx #(.CLKS_PER_BIT(CLKS_PER_BIT)) utx (.clk(clk), .rst(rst), .data(tx_data),
        .valid(tx_valid), .ready(tx_ready), .txd(uart_tx));

    spoofguard_core #(.BUF_AW(BUF_AW), .DET_WIN(DET_WIN), .DET_SETTLE(DET_SETTLE),
                      .DET_SCAN(DET_SCAN), .DET_DWELL(DET_DWELL), .DET_PERSIST(DET_PERSIST)) core (.clk(clk), .rst(rst),
        .rx_valid(rx_valid), .rx_data(rx_data), .rx_frame_err(rx_frame_err),
        .tx_valid(tx_valid), .tx_data(tx_data), .tx_ready(tx_ready));
endmodule

`default_nettype wire
