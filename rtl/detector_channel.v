// Detector channel: spoofing detection and adaptive tap control for one satellite.
//
// Sits beside correlator_channel.v in the SpoofGuard core (spoofguard_core.v,
// owned by the infrastructure work, instantiates both). It reads the correlator's
// 1 ms dumps, decides once per window (WIN dumps, 1 s) whether the correlation
// peak looks spoofed, and drives the correlator's tap_en:
//
//   i_sum, sum_en, dump_valid --> window_accum --> sqm_engine --> alarms, metrics
//                                     ^   (seq_mul, seq_div, seq_sqrt)  |
//                                     |                              trigger
//                                     +------ need7 <-- tap_controller <-+
//                                                           |
//                                                  tap_en --> correlator_channel
//
// Only the I sums are used (Prompt-sign bit wipe, metrics from I). Reset with
// (rst | correlator load): a reacquired satellite must relearn its baseline.
// Settings (thresholds, p_min, mode_sel, power_trigger) come from host registers;
// change them together with a reset.
// Latency: alarms and next_mode7 update ~1100 clocks after a window's last dump;
// the new tap_en is captured by accum_dump at the next dump and the window after
// skips that one old-mode dump (see window_accum.v).
`default_nettype none

module detector_channel #(parameter AW = 16, WIN = 1000, SETTLE = 5, SCAN = 10,
                          DWELL = 5, PERSIST = 2) (
    input  wire            clk,
    input  wire            rst,
    // from correlator_channel
    input  wire [7*AW-1:0] i_sum,
    input  wire [6:0]      sum_en,
    input  wire            dump_valid,
    // to correlator_channel
    output wire [6:0]      tap_en,
    // host settings
    input  wire            lock,
    input  wire [1:0]      mode_sel,
    input  wire [15:0]     h3_2, h7_2, s3_2, hp_2, lim,
    input  wire [25:0]     p_min,
    input  wire            power_trigger,
    // status
    output wire            alarm_shape,
    output wire            alarm_power,
    output wire            window_done,      // one pulse per processed window
    output wire            window_ok,
    output wire [1:0]      phase,            // 0 settle, 1 learn, 2 run
    output wire            mode7,            // taps for upcoming windows
    output wire            window_mode7,     // taps the reported window had
    output wire            overrun,
    // per-window detail
    output wire            exceed_shape, exceed_amp, suspect, half, slow,
    output wire [31:0]     cusum_u, cusum_d,
    output wire            x_strobe,
    output wire [2:0]      x_index,
    output wire [19:0]     x_value
);
    localparam SW = 26;
    wire          win_done, win_lock_ok, win_mode7, busy;
    wire [7*SW-1:0] win_s;
    wire          enter_run, run_update, trigger;

    assign tap_en = mode7 ? 7'b1111111 : 7'b0101010;

    window_accum #(.N(7), .AW(AW), .SW(SW), .WIN(WIN)) u_win (
        .clk(clk), .rst(rst), .dump_valid(dump_valid), .i_sum(i_sum), .sum_en(sum_en),
        .lock(lock), .need7(mode7), .engine_busy(busy), .win_done(win_done),
        .win_s(win_s), .win_lock_ok(win_lock_ok), .win_mode7(win_mode7), .overrun(overrun));

    sqm_engine #(.N(7), .SW(SW), .SETTLE(SETTLE), .PERSIST(PERSIST)) u_eng (
        .clk(clk), .rst(rst), .win_done(win_done), .win_s(win_s),
        .win_lock_ok(win_lock_ok), .win_mode7(win_mode7),
        .h3_2(h3_2), .h7_2(h7_2), .s3_2(s3_2), .hp_2(hp_2), .lim(lim), .p_min(p_min),
        .power_trigger(power_trigger),
        .enter_run(enter_run), .run_update(run_update), .trigger(trigger),
        .busy(busy), .res_valid(window_done), .res_ok(window_ok), .res_phase(phase),
        .res_mode7(window_mode7), .exceed_shape(exceed_shape), .exceed_amp(exceed_amp),
        .suspect(suspect), .half(half), .slow(slow), .alarm_shape(alarm_shape),
        .alarm_power(alarm_power), .cusum_u(cusum_u), .cusum_d(cusum_d),
        .x_strobe(x_strobe), .x_index(x_index), .x_value(x_value));

    tap_controller #(.SCAN(SCAN), .DWELL(DWELL)) u_ctl (
        .clk(clk), .rst(rst), .mode_sel(mode_sel), .enter_run(enter_run),
        .run_update(run_update), .trigger(trigger), .mode7(mode7));
endmodule
