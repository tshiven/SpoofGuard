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
`default_nettype none

module spoofguard_core #(parameter BUF_AW = 15, TIMEOUT_BITS = 22) (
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
    wire [7:0]    wr_data, buf_data, err, ack_type, status;
    wire [BUF_AW:0] buf_free;
    wire          cmd_load, cmd_fcw, cmd_ctrl, cmd_taps, ack_req;
    wire [63:0]   pay;
    wire          fcw_ovf, res_busy, res_lost;

    wire          sample_en, load, period_next, dump_valid;
    wire [1:0]    sample_i, sample_q;
    wire [5:0]    prn;
    wire [31:0]   code_fcw, carr_fcw;
    wire [6:0]    tap_en, sum_en;
    wire [111:0]  i_sum, q_sum;

    wire [15:0] free16 = buf_free;      // zero-extended

    proto_rx #(.FW(16), .TIMEOUT_BITS(TIMEOUT_BITS)) rx (
        .clk(clk), .rst(rst), .in_valid(rx_valid), .in_data(rx_data), .uart_err(rx_frame_err),
        .ext_err({res_lost, fcw_ovf}), .clr_err(clr_err), .buf_free(free16),
        .wr_en(wr_en), .wr_data(wr_data), .commit(commit), .abort(abort),
        .cmd_load(cmd_load), .cmd_fcw(cmd_fcw), .cmd_ctrl(cmd_ctrl), .cmd_taps(cmd_taps),
        .pay(pay), .ack_req(ack_req), .ack_type(ack_type), .err(err));

    sample_buf #(.AW(BUF_AW)) buffer (
        .clk(clk), .rst(rst), .flush(buf_flush), .wr_en(wr_en), .wr_data(wr_data),
        .commit(commit), .abort(abort), .rd_adv(buf_adv), .rd_data(buf_data),
        .empty(buf_empty), .free(buf_free));

    replay_ctrl replay (
        .clk(clk), .rst(rst), .cmd_load(cmd_load), .cmd_fcw(cmd_fcw), .cmd_ctrl(cmd_ctrl),
        .cmd_taps(cmd_taps), .pay(pay), .buf_data(buf_data), .buf_empty(buf_empty),
        .buf_adv(buf_adv), .buf_flush(buf_flush), .clr_err(clr_err),
        .period_next(period_next), .res_busy(res_busy), .sample_en(sample_en),
        .sample_i(sample_i), .sample_q(sample_q), .load(load), .prn(prn),
        .code_fcw(code_fcw), .carr_fcw(carr_fcw), .tap_en(tap_en),
        .fcw_ovf(fcw_ovf), .status(status));

    correlator_channel #(.AW(16)) corr (
        .clk(clk), .rst(rst), .sample_en(sample_en), .sample_i(sample_i), .sample_q(sample_q),
        .load(load), .prn(prn), .code_fcw(code_fcw), .carr_fcw(carr_fcw), .tap_en(tap_en),
        .i_sum(i_sum), .q_sum(q_sum), .sum_en(sum_en), .period_next(period_next),
        .dump_valid(dump_valid));

    proto_tx #(.FW(16)) tx (
        .clk(clk), .rst(rst), .dump_valid(dump_valid), .i_sum(i_sum), .q_sum(q_sum),
        .sum_en(sum_en), .load(load), .ack_req(ack_req), .ack_type(ack_type),
        .status(status), .err(err), .free(free16), .tx_data(tx_data), .tx_valid(tx_valid),
        .tx_ready(tx_ready), .res_busy(res_busy), .res_lost(res_lost));
endmodule

`default_nettype wire
