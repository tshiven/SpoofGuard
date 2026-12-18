// Accumulate-and-dump bank: N taps x (I, Q) running sums over one code period.
//
// Each valid sample adds +x (tap_chip = 0) or -x (tap_chip = 1) to every enabled
// tap, the same as tracking.py's chips = 1 - 2 * code.
// dump (with in_valid) marks the FIRST sample of a new period: on that clock the
// finished sums are copied to i_sum/q_sum and the new sums start from this
// sample's term, so no sample is lost or counted twice.
//
// tap_en policy: the host may change tap_en at any time; it is captured only at a
// period boundary (dump) and at reset, into en_active. A period is therefore
// always integrated with one fixed set of taps. A disabled tap's accumulator
// does not change (no toggling = the activity saving of 3-tap mode) and its
// dumped sum is 0. sum_en tells the host which taps the dumped sums came from.
//
// Widths: inputs are 5-bit signed (the mixer gives at most +-9). With AW = 16 a
// period can hold 32767 / 9 = 3640 samples, 1.8 ms at 2.048 MS/s, so 1 ms never
// overflows. Past that the sums wrap (two's complement), they do not saturate.
// Sums are flattened: tap n is bits [n*AW +: AW]. AW must be at least 6.
// Latency: sums and dump_valid appear the clock after the dump sample.
`default_nettype none

module accum_dump #(parameter N = 7, AW = 16) (
    input  wire                 clk,
    input  wire                 rst,
    input  wire                 in_valid,
    input  wire signed [4:0]    i_in,
    input  wire signed [4:0]    q_in,
    input  wire [N-1:0]         tap_chip,
    input  wire [N-1:0]         tap_en,
    input  wire                 dump,
    output reg  [N*AW-1:0]      i_sum,
    output reg  [N*AW-1:0]      q_sum,
    output reg  [N-1:0]         sum_en,     // taps that were enabled for i_sum/q_sum
    output reg                  dump_valid,
    output reg  [N-1:0]         en_active   // taps enabled in the current period
);
    // +x and -x are made once and shared by all taps; each tap just picks one.
    wire [AW-1:0] i_pos = {{(AW-5){i_in[4]}}, i_in};
    wire [AW-1:0] q_pos = {{(AW-5){q_in[4]}}, q_in};
    wire [AW-1:0] i_neg = -i_pos;
    wire [AW-1:0] q_neg = -q_pos;

    reg [N*AW-1:0] i_acc, q_acc;   // running sums, flattened like the outputs
    integer n;

    always @(posedge clk) begin
        dump_valid <= 1'b0;
        if (rst) begin
            i_acc     <= {N*AW{1'b0}};
            q_acc     <= {N*AW{1'b0}};
            i_sum     <= {N*AW{1'b0}};
            q_sum     <= {N*AW{1'b0}};
            sum_en    <= {N{1'b0}};
            en_active <= tap_en;
        end else if (in_valid) begin
            if (dump) begin
                dump_valid <= 1'b1;
                sum_en     <= en_active;
                en_active  <= tap_en;
            end
            for (n = 0; n < N; n = n + 1) begin
                if (dump) begin
                    // report the finished period, then start the new one
                    i_sum[n*AW +: AW] <= en_active[n] ? i_acc[n*AW +: AW] : {AW{1'b0}};
                    q_sum[n*AW +: AW] <= en_active[n] ? q_acc[n*AW +: AW] : {AW{1'b0}};
                    if (tap_en[n]) begin
                        i_acc[n*AW +: AW] <= tap_chip[n] ? i_neg : i_pos;
                        q_acc[n*AW +: AW] <= tap_chip[n] ? q_neg : q_pos;
                    end
                end else if (en_active[n]) begin
                    i_acc[n*AW +: AW] <= i_acc[n*AW +: AW] + (tap_chip[n] ? i_neg : i_pos);
                    q_acc[n*AW +: AW] <= q_acc[n*AW +: AW] + (tap_chip[n] ? q_neg : q_pos);
                end
            end
        end
    end
endmodule

`default_nettype wire
