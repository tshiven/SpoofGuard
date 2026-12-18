// UART transmitter (8N1). Handshake: when ready is high, pulse valid with data for
// one clock; the byte is copied and ready drops until the stop bit has finished,
// so back-to-back bytes leave no gap beyond the consumer's reaction time. The line
// idles high; a byte is start (0), 8 data bits LSB first, stop (1), each
// CLKS_PER_BIT clocks long. Driven by proto_tx.v; counterpart of uart_rx.v.
`default_nettype none

module uart_tx #(parameter CLKS_PER_BIT = 434) (
    input  wire       clk,
    input  wire       rst,
    input  wire [7:0] data,
    input  wire       valid,
    output wire       ready,
    output reg        txd
);
    localparam CW = $clog2(CLKS_PER_BIT + 1);

    reg          busy;
    reg [CW-1:0] cnt;
    reg [3:0]    idx;       // 0 = start, 1..8 = data, 9 = stop
    reg [7:0]    shift;
    assign ready = ~busy;

    always @(posedge clk) begin
        if (rst) begin
            busy <= 1'b0;
            txd  <= 1'b1;
            cnt  <= 0;
            idx  <= 0;
        end else if (!busy) begin
            if (valid) begin
                busy  <= 1'b1;
                shift <= data;
                txd   <= 1'b0;              // start bit
                idx   <= 0;
                cnt   <= 0;
            end
        end else if (cnt == CLKS_PER_BIT - 1) begin
            cnt <= 0;
            idx <= idx + 1'b1;
            if (idx == 4'd9) begin
                busy <= 1'b0;               // stop bit finished
            end else if (idx == 4'd8) begin
                txd <= 1'b1;                // stop bit
            end else begin
                txd   <= shift[0];
                shift <= {1'b1, shift[7:1]};
            end
        end else cnt <= cnt + 1'b1;
    end
endmodule

`default_nettype wire
