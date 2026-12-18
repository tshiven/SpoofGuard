// UART receiver (8N1). The serial line is asynchronous to our clock, so it first
// passes through a 2-flop synchronizer (the first flop may go metastable; the
// second gives it a clock to settle). A falling edge starts a bit timer; we wait
// half a bit, re-check that the line is still low (a shorter glitch is not a
// start bit), then sample each data bit in its middle, where it is most stable.
// The stop bit must be high, otherwise frame_err pulses (noise, wrong baud, or a
// break). data/valid pulse for one clock per good byte; the consumer must take it
// that clock (our protocol parser always does, so there is no overrun case).
// Feeds proto_rx.v; its counterpart is uart_tx.v.
`default_nettype none

module uart_rx #(parameter CLKS_PER_BIT = 434) (   // 50 MHz / 115200 = 434
    input  wire       clk,
    input  wire       rst,
    input  wire       rxd,
    output reg  [7:0] data,
    output reg        valid,
    output reg        frame_err
);
    localparam CW = $clog2(CLKS_PER_BIT + 1);
    localparam [1:0] IDLE = 0, START = 1, DATA = 2, STOP = 3;

    reg sync1, sync2;
    always @(posedge clk) begin
        sync1 <= rxd;
        sync2 <= sync1;
    end

    reg [1:0]    state;
    reg [CW-1:0] cnt;
    reg [2:0]    bit_idx;
    reg [7:0]    shift;

    always @(posedge clk) begin
        valid     <= 1'b0;
        frame_err <= 1'b0;
        if (rst) begin
            state <= IDLE;
            cnt   <= 0;
        end else case (state)
            IDLE: if (!sync2) begin
                state <= START;
                cnt   <= 0;
            end
            START: if (cnt == (CLKS_PER_BIT >> 1) - 1) begin   // middle of start bit
                cnt <= 0;
                if (!sync2) begin
                    state   <= DATA;
                    bit_idx <= 0;
                end else state <= IDLE;                         // glitch
            end else cnt <= cnt + 1'b1;
            DATA: if (cnt == CLKS_PER_BIT - 1) begin            // middle of each data bit
                cnt   <= 0;
                shift <= {sync2, shift[7:1]};                   // LSB first
                if (bit_idx == 3'd7) state <= STOP;
                bit_idx <= bit_idx + 1'b1;
            end else cnt <= cnt + 1'b1;
            STOP: if (cnt == CLKS_PER_BIT - 1) begin
                state <= IDLE;
                data  <= shift;
                if (sync2) valid <= 1'b1;
                else       frame_err <= 1'b1;
            end else cnt <= cnt + 1'b1;
        endcase
    end
endmodule

`default_nettype wire
