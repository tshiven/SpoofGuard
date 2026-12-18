// period_next (look-ahead for double-buffered FCWs): during the clock BEFORE a
// rising edge at which sample_en would be the first sample of a new code period
// (the sample whose chip index wraps 1022 -> 0, or the first sample after
// load/reset), period_next = 1. That is the edge whose NCO step must already use
// the new FCW, so the wrapper muxes the shadow FCW in on period_next and commits
// it when sample_en fires. It is combinational from registers (carry & epoch),
// plus a held flag so it stays high through gaps until that sample arrives.
// Latency L = 1: outputs for sample k are valid the clock after its sample_en.
// The phases are captured before the step (= sample k); the chip lags the phase
// by one clock, so after the same edge it also belongs to sample k.
`default_nettype none

module nco_channel (
    input wire clk,
    input wire rst,
    input wire sample_en,
    input wire load,
    input wire [5:0] prn,
    input wire [31:0] code_fcw,
    input wire [31:0] carr_fcw,

    output wire period_next,
    output wire out_valid,
    output wire chip,
    output wire epoch,
    output wire chip_prev,       // neighbours of chip, same sample (for E/L taps)
    output wire chip_next,
    output wire [31:0] code_phase,
    output wire signed [2:0] cos_out,
    output wire signed [2:0] sin_out
);

    // 1. Declare internal connections
    wire code_carry;
    /* verilator lint_off UNUSEDSIGNAL */
    wire carrier_carry;          // unused: carry means nothing for a signed carrier FCW
    wire [31:0] carrier_phase;   // only the top 3 bits are used
    /* verilator lint_on UNUSEDSIGNAL */
    wire [31:0] raw_code_phase;
    reg [31:0] aligned_code_phase;
    reg [2:0] aligned_carrier_idx;
    reg valid;
    phase_acc #(.W(32)) code_nco (
    .clk(clk),
    .rst(rst | load),
    .en(sample_en),
    .fcw(code_fcw),
    .phase(raw_code_phase),
    .carry(code_carry)
);
phase_acc #(.W(32)) carrier_nco (
    .clk(clk),
    .rst(rst | load),
    .en(sample_en),
    .fcw(carr_fcw),
    .phase(carrier_phase),
    .carry(carrier_carry)
);

ca_code_gen code_generator (
    .clk(clk),
    .rst(rst),
    .prn(prn),
    .load(load),
    .chip_en(code_carry),
    .chip(chip),
    .epoch(epoch),
    .chip_prev(chip_prev),
    .chip_next(chip_next)
);

 carrier_lut lut_generator (
        .idx(aligned_carrier_idx),  // top 3 phase bits of sample k
        .cos_out(cos_out),          // Connect cosine output
        .sin_out(sin_out)           // Connect sine output
);


    // 6. Implement timing alignment and out_valid


always @(posedge clk) begin
if (rst | load) begin
    aligned_code_phase <= 32'd0;
    aligned_carrier_idx <= 3'd0;
    valid <= 1'd0;
end
else if (sample_en) begin
   aligned_code_phase <=  raw_code_phase;
   aligned_carrier_idx <= carrier_phase[31:29];
   valid <= 1'b1;
end
else valid <= 0;
end

// Carry (registered) and epoch (chip 1022) both high: the code counter wraps at the
// coming edge, so the next sample starts a period. Held in period_pending if no
// sample_en arrives at that edge; a sample_en at the edge consumes it.
reg period_pending;
wire wrap_now = code_carry & epoch;
always @(posedge clk)
    if (rst | load)     period_pending <= 1'b1;
    else if (sample_en) period_pending <= 1'b0;
    else if (wrap_now)  period_pending <= 1'b1;
assign period_next = period_pending | wrap_now;

assign code_phase = aligned_code_phase;
assign out_valid = valid;
endmodule

`default_nettype wire
