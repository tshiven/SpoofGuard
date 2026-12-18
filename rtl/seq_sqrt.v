// Sequential integer square root: r = floor(sqrt(x)), one result bit per clock.
//
// Used once per learning phase by sqm_engine.v: the CUSUM needs the learned
// standard deviation of delta E-L, and the engine stores variance. Digit by digit:
// try setting the next result bit (worth `bit`, a power of four in the square);
// if (result + bit) still fits under what is left of x, keep it.
`default_nettype none

module seq_sqrt #(parameter W = 46) (     // W even
    input  wire              clk,
    input  wire              rst,
    input  wire              start,
    input  wire [W-1:0]      x,
    output wire [W/2-1:0]    r,
    output reg               busy,
    output reg               done
);
    reg [W-1:0] num, res, bit_;
    wire [W-1:0] trial = res + bit_;
    wire         keep  = num >= trial;

    assign r = res[W/2-1:0];

    always @(posedge clk) begin
        done <= 1'b0;
        if (rst) begin
            busy <= 1'b0;
            res  <= 0;
        end else if (start && !busy) begin
            busy <= 1'b1;
            num  <= x;
            res  <= 0;
            bit_ <= {2'b01, {(W-2){1'b0}}};       // 4^(W/2 - 1)
        end else if (busy) begin
            num  <= keep ? num - trial : num;
            res  <= keep ? (res >> 1) + bit_ : res >> 1;
            bit_ <= bit_ >> 2;
            if (bit_[0]) begin                    // the last power of four was 1
                busy <= 1'b0;
                done <= 1'b1;
            end
        end
    end
endmodule
