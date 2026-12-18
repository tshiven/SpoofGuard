// Playback engine: turns the buffered recording into sample_en pulses for the
// correlator and applies new FCWs exactly at code-period boundaries.
//
// Samples: a byte holds two samples, {I[1:0],Q[1:0]} per nibble, high nibble first.
// One sample is released every `rate` clocks (rate 1 = every clock = the correlator's
// real-time capability; slower values model a slower input).
//
// FCWs are double-buffered with a 2-deep queue. The host pushes FCW pairs (cmd_fcw).
// The correlator's period_next says "the sample released at the next edge starts a
// new code period" (see nco_channel.v); in that same clock this module muxes the
// queue head onto code_fcw/carr_fcw, so the NCO step of that first sample already
// uses the new FCW, and pops it when the sample is released. Within a period the
// FCW is held in `act_*`. Queue depth 2 = the one-period host feedback delay of
// hw_tracker.py: the host answers the dump of period k with the FCW for period k+2.
//
// Stalls (sample release is held at a period boundary, never mid-period):
//   - lockstep mode and no FCW queued (deterministic replay, however slow the host);
//     also in free-run mode if no FCW was ever loaded;
//   - the previous result has not been fully sent (so no result is ever lost).
// load (cmd_load) restarts the channel; it is never on the same clock as sample_en.
// Connects proto_rx.v (commands), sample_buf.v (data) and correlator_channel.v.
`default_nettype none

module replay_ctrl (
    input  wire        clk,
    input  wire        rst,
    // commands from proto_rx
    input  wire        cmd_load, cmd_fcw, cmd_ctrl, cmd_taps,
    input  wire [63:0] pay,
    // sample buffer
    input  wire [7:0]  buf_data,
    input  wire        buf_empty,
    output wire        buf_adv,
    output reg         buf_flush,
    output reg         clr_err,
    // correlator
    input  wire        period_next,
    input  wire        res_busy,
    output wire        sample_en,
    output wire [1:0]  sample_i, sample_q,
    output wire        load,
    output reg  [5:0]  prn,
    output wire [31:0] code_fcw, carr_fcw,
    output reg  [6:0]  tap_en,
    // status / errors
    output wire        fcw_ovf,
    output wire [7:0]  status
);
    reg        play, lockstep, half, load_pend, active_valid;
    reg [15:0] rate, rate_cnt;
    reg [63:0] q0, q1;
    reg [1:0]  qn;
    reg [31:0] act_code, act_carr;

    // ---- commands ----
    always @(posedge clk) begin
        buf_flush <= 1'b0;
        clr_err   <= 1'b0;
        load_pend <= cmd_load;
        if (rst) begin
            play <= 1'b0;  lockstep <= 1'b1;  rate <= 16'd1;
            prn <= 6'd1;   tap_en <= 7'b1111111;
        end else begin
            if (cmd_load) begin
                prn    <= pay[13:8];
                tap_en <= pay[6:0];
            end
            if (cmd_taps) tap_en <= pay[6:0];
            if (cmd_ctrl) begin
                play      <= pay[16];
                lockstep  <= pay[17];
                buf_flush <= pay[18];
                clr_err   <= pay[19];
                rate      <= pay[15:0];
            end
        end
    end
    assign load = load_pend;

    // ---- boundary FCW queue ----
    wire        have_q = (qn != 2'd0);
    wire        use_q  = period_next & have_q;
    wire        pop    = sample_en & use_q;
    wire [1:0]  n_pop  = qn - {1'b0, pop};
    wire        push   = cmd_fcw & (n_pop < 2'd2);
    assign fcw_ovf = cmd_fcw & ~push;

    always @(posedge clk) begin
        if (rst | load_pend) begin
            qn <= 2'd0;
            active_valid <= 1'b0;
        end else begin
            if (pop) q0 <= q1;
            if (push) begin
                if (n_pop == 2'd0) q0 <= pay;
                else               q1 <= pay;
            end
            qn <= n_pop + {1'b0, push};
            if (pop) active_valid <= 1'b1;
        end
        if (sample_en) begin
            act_code <= code_fcw;
            act_carr <= carr_fcw;
        end
    end
    assign code_fcw = use_q ? q0[63:32] : act_code;
    assign carr_fcw = use_q ? q0[31:0]  : act_carr;

    // ---- sample release ----
    wire stall_fcw = period_next & ~have_q & (lockstep | ~active_valid);
    wire stall_res = period_next & res_busy;
    wire stall     = stall_fcw | stall_res;
    wire tick      = (rate_cnt == 16'd0);
    assign sample_en = play & ~buf_empty & tick & ~load_pend & ~stall;

    wire [3:0] nib = half ? buf_data[3:0] : buf_data[7:4];
    assign sample_i = nib[3:2];
    assign sample_q = nib[1:0];
    assign buf_adv  = sample_en & half;

    always @(posedge clk) begin
        if (rst | buf_flush) begin
            half <= 1'b0;
            rate_cnt <= 16'd0;
        end else begin
            if (sample_en) begin
                half <= ~half;
                rate_cnt <= (rate == 16'd0) ? 16'd0 : rate - 1'b1;
            end else if (!tick) rate_cnt <= rate_cnt - 1'b1;
        end
    end

    assign status = {1'b0, active_valid, qn, stall, buf_empty, lockstep, play};
endmodule

`default_nettype wire
