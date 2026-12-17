// Smallest useful circuit to check the tools: an 8-bit counter with enable.
module smoke_counter (
    input  wire       clk,
    input  wire       rst,   // synchronous, active high
    input  wire       en,
    output reg  [7:0] count
);
    always @(posedge clk) begin
        if (rst)     count <= 8'd0;
        else if (en) count <= count + 8'd1;
    end
endmodule
