// Sequential unsigned multiplier: p = a * b in BW clocks, one adder.
//
// The spoofing detector only needs a handful of products per 1 s window, so a
// shift-and-add multiplier (one AW-bit adder) is far smaller than a parallel
// array, and nothing depends on a DSP block being inferred. Used by sqm_engine.v
// for squares (d^2, X^2, (sum X)^2) and threshold scaling (h^2 * V, LIM * sigma).
//
// Each clock looks at the low bit of the multiplier held in the bottom of `acc`:
// if set, add `a` to the top half; then shift everything right by one. After BW
// steps the top and bottom halves together are the full product.
// start is ignored while busy; done pulses for one clock when p is valid.
`default_nettype none

module seq_mul #(parameter AW = 46, BW = 25) (
    input  wire               clk,
    input  wire               rst,
    input  wire               start,
    input  wire [AW-1:0]      a,
    input  wire [BW-1:0]      b,
    output wire [AW+BW-1:0]   p,
    output reg                busy,
    output reg                done
);
    reg [AW+BW:0] acc;        // one extra bit holds the adder carry before the shift
    reg [AW-1:0]  mcand;
    reg [$clog2(BW+1)-1:0] left;
    wire [AW:0] top = acc[AW+BW:BW] + (acc[0] ? {1'b0, mcand} : {(AW+1){1'b0}});

    assign p = acc[AW+BW-1:0];

    always @(posedge clk) begin
        done <= 1'b0;
        if (rst) begin
            busy <= 1'b0;
            acc  <= 0;
        end else if (start && !busy) begin
            busy  <= 1'b1;
            mcand <= a;
            acc   <= {{(AW+1){1'b0}}, b};
            left  <= BW[$clog2(BW+1)-1:0];
        end else if (busy) begin
            acc  <= {1'b0, top, acc[BW-1:1]};      // add, then shift right one
            left <= left - 1'b1;
            if (left == 1) begin
                busy <= 1'b0;
                done <= 1'b1;
            end
        end
    end
endmodule
