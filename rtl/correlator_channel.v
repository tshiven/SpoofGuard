// One tracking channel: NCOs + C/A code -> carrier mixer -> 7 taps -> 1 ms sums.
//
//  cycle c   : sample_en with sample_i/q            (NCO steps, sample registered)
//  cycle c+1 : NCO outputs for that sample           (nco_channel, L = 1)
//  cycle c+2 : mixed I/Q + chips/quarter/epoch       (carrier_mixer, L = 1, side band)
//              -> tap_select (comb) -> accum_dump captures at the end of c+2
//  cycle c+3 : dump_valid + sums, if that sample started a new code period
//
// A new period starts at the first sample whose prompt chip is 0 after one whose
// prompt chip was 1022 (epoch high -> low). The first period after load starts
// at sample 0 and is not preceded by a dump.
//
// load (never on the same clock as sample_en): restarts the code at chip 0 with
// zero phases, clears the running sums and the dumped sums, and drops the samples
// still in the pipeline (sample_en in the 2 clocks before load). tap_en is
// captured at load/reset and at each period boundary (see accum_dump).
`default_nettype none

module correlator_channel #(parameter AW = 16) (
    input  wire              clk,
    input  wire              rst,
    input  wire              sample_en,
    input  wire [1:0]        sample_i,    // {sign, mag}: -3, -1, +1, +3
    input  wire [1:0]        sample_q,
    input  wire              load,
    input  wire [5:0]        prn,
    input  wire [31:0]       code_fcw,
    input  wire [31:0]       carr_fcw,
    input  wire [6:0]        tap_en,      // VE, E, EM, P, LM, L, VL = bits 0..6
    output wire [7*AW-1:0]   i_sum,
    output wire [7*AW-1:0]   q_sum,
    output wire              period_next, // 1 in the clock before a sample_en edge that starts a code period (see nco_channel.v)
    output wire [6:0]        sum_en,
    output wire              dump_valid
);
    wire clear = rst | load;

    // The sample waits one clock for its NCO outputs.
    reg [1:0] s_i, s_q;
    always @(posedge clk)
        if (sample_en) begin
            s_i <= sample_i;
            s_q <= sample_q;
        end

    wire              nco_valid, chip, chip_prev, chip_next, epoch;
    /* verilator lint_off UNUSEDSIGNAL */
    wire [31:0]       code_phase;   // only the quarter (top 2 bits) picks the taps
    /* verilator lint_on UNUSEDSIGNAL */
    wire signed [2:0] cos_v, sin_v;

    nco_channel nco (
        .clk(clk), .rst(rst), .sample_en(sample_en), .load(load), .prn(prn),
        .code_fcw(code_fcw), .carr_fcw(carr_fcw),
        .period_next(period_next),
        .out_valid(nco_valid), .chip(chip), .epoch(epoch),
        .chip_prev(chip_prev), .chip_next(chip_next),
        .code_phase(code_phase), .cos_out(cos_v), .sin_out(sin_v)
    );

    // Side band: everything the taps need, kept with the sample through the mixer.
    localparam SB = 6;
    wire [SB-1:0]     side_in = {chip_prev, chip, chip_next, epoch, code_phase[31:30]};
    wire [SB-1:0]     side;
    wire              mix_valid;
    wire signed [4:0] mix_i, mix_q;

    carrier_mixer #(.SB(SB)) mixer (
        .clk(clk), .rst(clear), .in_valid(nco_valid),
        .i_in(s_i), .q_in(s_q), .cos_in(cos_v), .sin_in(sin_v), .side_in(side_in),
        .out_valid(mix_valid), .i_out(mix_i), .q_out(mix_q), .side_out(side)
    );

    wire       m_prev = side[5], m_chip = side[4], m_next = side[3], m_epoch = side[2];
    wire [1:0] m_quarter = side[1:0];
    wire [6:0] tap_chip;

    tap_select taps (
        .chip_prev(m_prev), .chip(m_chip), .chip_next(m_next),
        .quarter(m_quarter), .tap_chip(tap_chip)
    );

    // Period boundary: epoch was high on the previous sample and is low now.
    reg last_epoch;
    always @(posedge clk)
        if (clear)          last_epoch <= 1'b0;
        else if (mix_valid) last_epoch <= m_epoch;
    wire dump = last_epoch & ~m_epoch;

    /* verilator lint_off PINCONNECTEMPTY */
    accum_dump #(.N(7), .AW(AW)) acc (
        .clk(clk), .rst(clear), .in_valid(mix_valid),
        .i_in(mix_i), .q_in(mix_q), .tap_chip(tap_chip), .tap_en(tap_en), .dump(dump),
        .i_sum(i_sum), .q_sum(q_sum), .sum_en(sum_en), .dump_valid(dump_valid),
        .en_active()
    );
    /* verilator lint_on PINCONNECTEMPTY */
endmodule

`default_nettype wire
