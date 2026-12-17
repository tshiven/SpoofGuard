// Carrier lookup table: 3-bit carrier phase -> cos and sin, each in {-2, -1, +1, +2}.
//
// idx is the top 3 bits of the carrier phase accumulator, so each entry covers
// 45 degrees. The value is taken at the middle of its slice (22.5 + 45*idx deg),
// so no entry is 0. Magnitudes: |x| > 0.6 -> 2, otherwise 1.
// Loss against an ideal carrier, computed numerically: 0.25 dB.
// Purely combinational (a few LUTs); the caller registers the result.

module carrier_lut (
    input  wire [2:0]        idx,
    output reg  signed [2:0] cos_out,
    output reg  signed [2:0] sin_out
);
    always @(*) begin
        case (idx)
            3'd0: begin cos_out =  3'sd2; sin_out =  3'sd1; end   //  22.5 deg
            3'd1: begin cos_out =  3'sd1; sin_out =  3'sd2; end   //  67.5
            3'd2: begin cos_out = -3'sd1; sin_out =  3'sd2; end   // 112.5
            3'd3: begin cos_out = -3'sd2; sin_out =  3'sd1; end   // 157.5
            3'd4: begin cos_out = -3'sd2; sin_out = -3'sd1; end   // 202.5
            3'd5: begin cos_out = -3'sd1; sin_out = -3'sd2; end   // 247.5
            3'd6: begin cos_out =  3'sd1; sin_out = -3'sd2; end   // 292.5
            default: begin cos_out = 3'sd2; sin_out = -3'sd1; end // 337.5
        endcase
    end
endmodule
