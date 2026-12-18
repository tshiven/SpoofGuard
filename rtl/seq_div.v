// Sequential unsigned divider: q = n / d (floor), one quotient bit per clock.
//
// sqm_engine.v divides each window's numerator (E - L or E + L, shifted left 16
// for the fraction bits) by 2 * Prompt. Long division in binary: bring down the
// next dividend bit into the remainder; if the remainder now holds the divisor,
// subtract it and write a 1 into the quotient. NW clocks per division.
// d must be nonzero (the engine only divides when Prompt passed p_min >= 1).
`default_nettype none

module seq_div #(parameter NW = 43, DW = 27) (
    input  wire            clk,
    input  wire            rst,
    input  wire            start,
    input  wire [NW-1:0]   n,
    input  wire [DW-1:0]   d,
    output reg  [NW-1:0]   q,
    output reg             busy,
    output reg             done
);
    reg [DW:0]   rem;
    reg [NW-1:0] num;
    reg [DW-1:0] div;
    reg [$clog2(NW+1)-1:0] left;
    wire [DW+1:0] trial = {rem, num[NW-1]};       // remainder with the next bit brought down
    wire          fits  = trial >= {2'b00, div};

    always @(posedge clk) begin
        done <= 1'b0;
        if (rst) begin
            busy <= 1'b0;
        end else if (start && !busy) begin
            busy <= 1'b1;
            num  <= n;
            div  <= d;
            rem  <= 0;
            q    <= 0;
            left <= NW[$clog2(NW+1)-1:0];
        end else if (busy) begin
            // trial < 2 * div, so after a subtraction the remainder fits DW+1 bits
            rem  <= fits ? trial[DW:0] - {1'b0, div} : trial[DW:0];
            num  <= num << 1;
            q    <= {q[NW-2:0], fits};
            left <= left - 1'b1;
            if (left == 1) begin
                busy <= 1'b0;
                done <= 1'b1;
            end
        end
    end
endmodule
