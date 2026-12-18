// Everything between the UART bytes and the correlator, for one tracking channel:
//
//   rx bytes -> proto_rx -> sample_buf -> replay_ctrl -> correlator_channel
//                   |  commands ---------^                      |
//   tx bytes <- proto_tx <------------ dumped I/Q sums (RESULT frames) + ACKs
//
// The laptop downloads recorded samples into the block-RAM buffer, sets PRN, taps and
// FCWs, and starts playback; the FPGA runs the correlator on the samples and returns
// one RESULT frame per code period. Playback holds at period boundaries until the
// next FCW has arrived (lockstep), which reproduces the host feedback delay of
// hw_tracker.py. Byte-level ports keep the protocol testable without bit-banging a
// UART; spoofguard_top.v adds uart_rx/uart_tx and the board pins around this.
//
// The spoofing detector (detector_channel.v) sits beside the correlator and only READS its
// dumps; it never gates samples, FCWs or results, so tracking is the same with or without it.
// It is off after reset (held in reset, manual taps from LOAD/TAPS drive the correlator).
// The host enables it with DETCFG; with `adaptive` set it also drives the correlator's tap_en
// (3 or 7 taps per window), otherwise it only watches. It reports one DETECT frame per window
// and a sticky alarm bit (ACK status bit 7). Its reset is rst | load, asserted one clock
// before load reaches the correlator so the correlator captures the detector's new initial
// tap set, not a stale one. tap_en changes ~1000 clocks after a window's last dump and the
// correlator latches it at the next period start, at least 2047 clocks later: never racing.
`default_nettype none

module spoofguard_core #(parameter BUF_AW = 15, TIMEOUT_BITS = 22, DET_WIN = 1000, DET_SETTLE = 5,
                         DET_SCAN = 10, DET_DWELL = 5, DET_PERSIST = 2) (
    input  wire       clk,
    input  wire       rst,
    input  wire       rx_valid,
    input  wire [7:0] rx_data,
    input  wire       rx_frame_err,
    output wire       tx_valid,
    output wire [7:0] tx_data,
    input  wire       tx_ready
);
    wire          wr_en, commit, abort, buf_flush, clr_err, buf_adv, buf_empty;
    wire [7:0]    wr_data, buf_data, err, ack_type;
    /* verilator lint_off UNUSEDSIGNAL */
    wire [7:0]    status;               // bit 7 is replaced by the alarm latch below
    /* verilator lint_on UNUSEDSIGNAL */
    wire [BUF_AW:0] buf_free;
    wire          cmd_load, cmd_fcw, cmd_ctrl, cmd_taps, cmd_det, cmd_lock, ack_req;
    wire [127:0]  pay;
    wire          fcw_ovf, res_busy, res_lost;

    wire          sample_en, load, period_next, dump_valid;
    wire [1:0]    sample_i, sample_q;
    wire [5:0]    prn;
    wire [31:0]   code_fcw, carr_fcw;
    wire [6:0]    manual_tap_en, det_tap_en, tap_en, sum_en;
    wire [111:0]  i_sum, q_sum;

    wire [15:0] free16 = buf_free;      // zero-extended

    proto_rx #(.FW(16), .TIMEOUT_BITS(TIMEOUT_BITS)) rx (
        .clk(clk), .rst(rst), .in_valid(rx_valid), .in_data(rx_data), .uart_err(rx_frame_err),
        .ext_err({res_lost, fcw_ovf}), .clr_err(clr_err), .buf_free(free16),
        .wr_en(wr_en), .wr_data(wr_data), .commit(commit), .abort(abort),
        .cmd_load(cmd_load), .cmd_fcw(cmd_fcw), .cmd_ctrl(cmd_ctrl), .cmd_taps(cmd_taps),
        .cmd_det(cmd_det), .cmd_lock(cmd_lock), .pay(pay), .ack_req(ack_req), .ack_type(ack_type), .err(err));

    sample_buf #(.AW(BUF_AW)) buffer (
        .clk(clk), .rst(rst), .flush(buf_flush), .wr_en(wr_en), .wr_data(wr_data),
        .commit(commit), .abort(abort), .rd_adv(buf_adv), .rd_data(buf_data),
        .empty(buf_empty), .free(buf_free));

    replay_ctrl replay (
        .clk(clk), .rst(rst), .cmd_load(cmd_load), .cmd_fcw(cmd_fcw), .cmd_ctrl(cmd_ctrl),
        .cmd_taps(cmd_taps), .pay(pay[63:0]), .buf_data(buf_data), .buf_empty(buf_empty),
        .buf_adv(buf_adv), .buf_flush(buf_flush), .clr_err(clr_err),
        .period_next(period_next), .res_busy(res_busy), .sample_en(sample_en),
        .sample_i(sample_i), .sample_q(sample_q), .load(load), .prn(prn),
        .code_fcw(code_fcw), .carr_fcw(carr_fcw), .tap_en(manual_tap_en),
        .fcw_ovf(fcw_ovf), .status(status));

    correlator_channel #(.AW(16)) corr (
        .clk(clk), .rst(rst), .sample_en(sample_en), .sample_i(sample_i), .sample_q(sample_q),
        .load(load), .prn(prn), .code_fcw(code_fcw), .carr_fcw(carr_fcw), .tap_en(tap_en),
        .i_sum(i_sum), .q_sum(q_sum), .sum_en(sum_en), .period_next(period_next),
        .dump_valid(dump_valid));

    // ---- detector (passive reader of the dumps) ----
    wire        det_en, adaptive, det_lock, power_trigger, det_restart;
    wire [1:0]  mode_sel, phase;
    wire [15:0] h3_2, h7_2, s3_2, hp_2, lim;
    wire [25:0] p_min;
    wire        alarm_shape, alarm_power, window_done, window_ok, mode7, window_mode7, overrun;
    wire        exceed_shape, exceed_amp, suspect, half, slow;
    wire [31:0] cusum_u, cusum_d;

    detector_regs dregs (
        .clk(clk), .rst(rst), .cmd_det(cmd_det), .cmd_lock(cmd_lock), .pay(pay),
        .det_en(det_en), .adaptive(adaptive), .lock(det_lock), .power_trigger(power_trigger),
        .mode_sel(mode_sel), .h3_2(h3_2), .h7_2(h7_2), .s3_2(s3_2), .hp_2(hp_2), .lim(lim),
        .p_min(p_min), .det_restart(det_restart));

    wire det_rst = rst | cmd_load | load | det_restart | ~det_en;

    /* verilator lint_off PINCONNECTEMPTY */
    detector_channel #(.AW(16), .WIN(DET_WIN), .SETTLE(DET_SETTLE), .SCAN(DET_SCAN),
                       .DWELL(DET_DWELL), .PERSIST(DET_PERSIST)) det (
        .clk(clk), .rst(det_rst), .i_sum(i_sum), .sum_en(sum_en), .dump_valid(dump_valid),
        .tap_en(det_tap_en), .lock(det_lock), .mode_sel(mode_sel), .h3_2(h3_2), .h7_2(h7_2),
        .s3_2(s3_2), .hp_2(hp_2), .lim(lim), .p_min(p_min), .power_trigger(power_trigger),
        .alarm_shape(alarm_shape), .alarm_power(alarm_power), .window_done(window_done),
        .window_ok(window_ok), .phase(phase), .mode7(mode7), .window_mode7(window_mode7),
        .overrun(overrun), .exceed_shape(exceed_shape), .exceed_amp(exceed_amp),
        .suspect(suspect), .half(half), .slow(slow), .cusum_u(cusum_u), .cusum_d(cusum_d),
        .x_strobe(), .x_index(), .x_value());
    /* verilator lint_on PINCONNECTEMPTY */

    assign tap_en = (adaptive & det_en) ? det_tap_en : manual_tap_en;

    // sticky "an alarm was raised", for the ACK status; cleared with the error flags
    reg alarm_latch;
    always @(posedge clk)
        if (det_rst | clr_err)                                alarm_latch <= 1'b0;
        else if (window_done & (alarm_shape | alarm_power))   alarm_latch <= 1'b1;

    proto_tx #(.FW(16)) tx (
        .clk(clk), .rst(rst), .dump_valid(dump_valid), .i_sum(i_sum), .q_sum(q_sum),
        .sum_en(sum_en), .load(load),
        .det_done(window_done),
        .det_flags({3'b000, phase, slow, half, suspect, exceed_amp, exceed_shape, overrun, mode7,
                    window_mode7, window_ok, alarm_power, alarm_shape}),
        .det_u(cusum_u), .det_d(cusum_d), .ack_req(ack_req), .ack_type(ack_type),
        .status({alarm_latch, status[6:0]}), .err(err), .free(free16), .tx_data(tx_data), .tx_valid(tx_valid),
        .tx_ready(tx_ready), .res_busy(res_busy), .res_lost(res_lost));
endmodule

`default_nettype wire
