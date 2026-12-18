// Board bring-up design, no correlator: checks the clock, the debugger's UART path and
// the button before the real design is loaded. Every byte received is sent straight
// back (echo), so the laptop can verify both directions and the baud rate; a press of
// button S1 sends the byte 0x55 on its own (alternating bits: easy to see on a scope
// and a good baud test), which proves the TX path and the button without any RX.
// If a byte arrives while the previous echo is still being sent it is dropped and
// counted in `lost` (it cannot happen when sender and FPGA use the same baud).
// Same pins as spoofguard_top.v (constraints/tangprimer25k.cst); built with
// `python fpga/build.py --top bringup_top`.
`default_nettype none

module bringup_top #(parameter CLKS_PER_BIT = 434) (
    input  wire clk,
    input  wire rst_btn,
    input  wire uart_rx,
    output wire uart_tx
);
    // The button is the user's "send 0x55" key here, not a reset. It is asynchronous
    // and bouncy: synchronize, then ignore it for ~10 ms after each press.
    reg [1:0]  btn_sync;
    reg [19:0] hold;
    reg        btn_prev, press;
    reg [3:0]  por;
    initial begin btn_sync = 0; hold = 0; btn_prev = 0; press = 0; por = 0; end

    always @(posedge clk) begin
        if (por != 4'hF) por <= por + 1'b1;
        btn_sync <= {btn_sync[0], rst_btn};
        press    <= 1'b0;
        if (hold != 0) hold <= hold - 1'b1;
        else if (btn_sync[1] && !btn_prev) begin
            press <= 1'b1;
            hold  <= 20'd500000;                   // 10 ms at 50 MHz
        end
        btn_prev <= btn_sync[1];
    end
    wire rst = (por != 4'hF);

    wire [7:0] rx_data;
    /* verilator lint_off UNUSEDSIGNAL */
    wire       rx_frame_err;                  // ignored here: a bad byte is simply not echoed
    /* verilator lint_on UNUSEDSIGNAL */
    wire       rx_valid, tx_ready;
    reg  [7:0] tx_data;
    reg        tx_valid, pending;
    reg  [7:0] held;
    reg        send_55;
    /* verilator lint_off UNUSEDSIGNAL */
    reg  [7:0] lost;                          // dropped-byte count, for the waveform viewer
    /* verilator lint_on UNUSEDSIGNAL */

    uart_rx #(.CLKS_PER_BIT(CLKS_PER_BIT)) urx (.clk(clk), .rst(rst), .rxd(uart_rx),
        .data(rx_data), .valid(rx_valid), .frame_err(rx_frame_err));
    uart_tx #(.CLKS_PER_BIT(CLKS_PER_BIT)) utx (.clk(clk), .rst(rst), .data(tx_data),
        .valid(tx_valid), .ready(tx_ready), .txd(uart_tx));

    always @(posedge clk) begin
        tx_valid <= 1'b0;
        if (rst) begin
            pending <= 1'b0; send_55 <= 1'b0; lost <= 8'd0;
        end else begin
            if (press) send_55 <= 1'b1;
            if (rx_valid) begin
                if (pending) lost <= lost + 1'b1;
                else begin held <= rx_data; pending <= 1'b1; end
            end
            if (tx_ready && !tx_valid) begin
                if (pending) begin
                    tx_data <= held; tx_valid <= 1'b1; pending <= 1'b0;
                end else if (send_55) begin
                    tx_data <= 8'h55; tx_valid <= 1'b1; send_55 <= 1'b0;
                end
            end
        end
    end
endmodule

`default_nettype wire
