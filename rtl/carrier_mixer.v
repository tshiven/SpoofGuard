// Carrier mixer: removes the carrier (Doppler) from one 2-bit complex sample.
//
//   (I + jQ) * (cos - j sin) = (I*cos + Q*sin) + j(Q*cos - I*sin)
//   same sign convention as tracking.py: x * exp(-j * theta)
//
// Inputs, all for the same sample (in_valid):
//   i_in, q_in : 2-bit {sign, mag}, value = (sign ? -1 : +1) * (mag ? 3 : 1)
//   cos_in, sin_in : signed, from carrier_lut, in {-2, -1, +1, +2} ONLY
//                    (other values give wrong products, see scale())
//   side_in : anything that must stay aligned with this sample (chip, code phase...)
// Widths: |product| <= 3*2 = 6; |sum| <= 12 for any +-2 inputs (9 for real LUT
// pairs, where one of cos/sin is always 1), so a 5-bit signed result (-16..15)
// can never overflow. No saturation logic is needed.
// Latency: 1 clock. Outputs and side_out are registered together.
`default_nettype none

module carrier_mixer #(parameter SB = 1) (
    input  wire                 clk,
    input  wire                 rst,
    input  wire                 in_valid,
    input  wire [1:0]           i_in,
    input  wire [1:0]           q_in,
    input  wire signed [2:0]    cos_in,
    input  wire signed [2:0]    sin_in,
    input  wire [SB-1:0]        side_in,
    output reg                  out_valid,
    output reg  signed [4:0]    i_out,
    output reg  signed [4:0]    q_out,
    output reg  [SB-1:0]        side_out
);
    // 2-bit code -> -3, -1, +1, +3
    wire signed [2:0] i_mag = i_in[0] ? 3'sd3 : 3'sd1;
    wire signed [2:0] q_mag = q_in[0] ? 3'sd3 : 3'sd1;
    wire signed [2:0] i_val = i_in[1] ? -i_mag : i_mag;
    wire signed [2:0] q_val = q_in[1] ? -q_mag : q_mag;

    // Multiply by a LUT level without a multiplier. Levels are only -2, -1, +1, +2:
    // bit 0 is 1 for |c| = 1 and 0 for |c| = 2, bit 2 is the sign. So the product
    // is "shift left if |c| = 2, then negate if c < 0". |product| <= 6 fits 4 bits.
    // (A plain * makes the tool build full 3x3 multipliers for all of -4..3:
    // Yosys gave ~184 LUTs + 131 wide muxes that way, 12 LUTs this way.)
    /* verilator lint_off UNUSEDSIGNAL */  // c[1] is implied by c[0] and c[2]
    function signed [3:0] scale(input signed [2:0] v, input signed [2:0] c);
        reg signed [3:0] m;
        begin
            m = c[0] ? {v[2], v} : {v, 1'b0};
            scale = c[2] ? -m : m;
        end
    endfunction
    /* verilator lint_on UNUSEDSIGNAL */

    wire signed [4:0] i_mix = scale(i_val, cos_in) + scale(q_val, sin_in);
    wire signed [4:0] q_mix = scale(q_val, cos_in) - scale(i_val, sin_in);

    always @(posedge clk) begin
        if (rst) begin
            out_valid <= 1'b0;
            i_out     <= 5'sd0;
            q_out     <= 5'sd0;
            side_out  <= {SB{1'b0}};
        end else begin
            out_valid <= in_valid;
            if (in_valid) begin
                i_out    <= i_mix;
                q_out    <= q_mix;
                side_out <= side_in;
            end
        end
    end
endmodule

`default_nettype wire
