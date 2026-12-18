// FPGA -> laptop framer. Same frame shape as the other direction,
//     A5 | TYPE | LEN | PAYLOAD | CHK (XOR of TYPE..PAYLOAD)
// and three frame types:
//   0x80 ACK    (6 B): last good type, status, err flags, free buffer bytes (16 bit),
//                      number of results fully sent so far (mod 256)
//   0x82 RESULT (30 B): result number, sum_en, then the seven I sums and seven Q sums
//                      as 16-bit big-endian two's complement, tap order VE..VL
//   0x84 DETECT (10 B): one per detector window: flags hi, flags lo, CUSUM U (32 bit),
//                      CUSUM D (32 bit). flags lo: 0 alarm_shape 1 alarm_power 2 window_ok
//                      3 window_mode7 4 mode7(next) 5 overrun 6 exceed_shape 7 exceed_amp;
//                      flags hi: 0 suspect 1 half 2 slow, 4:3 phase (0 settle 1 learn 2 run)
// A completed correlator dump is captured into a holding register (dump_valid pulses
// for one clock, the sums only stay valid until the next dump) and stays there until
// every byte has left; res_busy tells replay_ctrl to hold off the next period so
// this register is never overwritten (res_lost would flag it if it ever were).
// DETECT is held the same way (a window comes at most once per second of signal, so it
// never competes for long). An ACK waits for the frame in progress, then goes first,
// then RESULT, then DETECT. Bytes go to uart_tx.v.
`default_nettype none

module proto_tx #(parameter FW = 16) (
    input  wire          clk,
    input  wire          rst,
    // correlator dump
    input  wire          dump_valid,
    input  wire [111:0]  i_sum, q_sum,
    input  wire [6:0]    sum_en,
    input  wire          load,               // restarts the result counter
    // detector window report
    input  wire          det_done,
    input  wire [15:0]   det_flags,
    input  wire [31:0]   det_u, det_d,
    // ACK content
    input  wire          ack_req,
    input  wire [7:0]    ack_type,
    input  wire [7:0]    status, err,
    input  wire [FW-1:0] free,
    // uart_tx
    output reg  [7:0]    tx_data,
    output reg           tx_valid,
    input  wire          tx_ready,
    output wire          res_busy,
    output wire          res_lost
);
    reg [111:0] res_i, res_q;
    reg [6:0]   res_en;
    reg [7:0]   res_seq;
    reg         res_pend, ack_pend, det_pend;
    reg [15:0]  det_f;
    reg [31:0]  det_ru, det_rd;

    assign res_busy = res_pend;
    assign res_lost = (dump_valid & res_pend) | (det_done & det_pend);

    // frame in progress
    reg        busy, is_res, is_det;
    reg [5:0]  idx;
    reg [7:0]  xr;
    reg [7:0]  a_type, a_status, a_err;
    reg [15:0] a_free;
    reg [7:0]  a_n;

    wire [5:0] last = is_res ? 6'd33 : is_det ? 6'd13 : 6'd9;   // index of the CHK byte
    wire [5:0] j    = idx - 6'd5;                       // RESULT payload byte 0..27
    /* verilator lint_off UNUSEDSIGNAL */
    wire [5:0] jj   = (j >= 6'd14) ? j - 6'd14 : j;     // byte within the I or Q half
    wire [2:0] tap  = jj[3:1];
    wire       hi   = ~jj[0];
    wire [6:0] bit_lo = {tap, 4'b0000} + (hi ? 7'd8 : 7'd0);
    wire [111:0] sel = (j >= 6'd14) ? res_q : res_i;
    wire [111:0] sel_sh = sel >> bit_lo;
    wire [7:0] sum_byte = sel_sh[7:0];
    /* verilator lint_on UNUSEDSIGNAL */

    reg [7:0] body;
    always @* begin
        if (idx == 0)      body = 8'hA5;
        else if (idx == 1) body = is_res ? 8'h82 : is_det ? 8'h84 : 8'h80;
        else if (idx == 2) body = is_res ? 8'd30 : is_det ? 8'd10 : 8'd6;
        else if (idx == last) body = xr;
        else if (is_res) begin
            if (idx == 3)      body = res_seq;
            else if (idx == 4) body = {1'b0, res_en};
            else               body = sum_byte;
        end else if (is_det) case (idx)
            6'd3: body = det_f[15:8];
            6'd4: body = det_f[7:0];
            6'd5: body = det_ru[31:24];
            6'd6: body = det_ru[23:16];
            6'd7: body = det_ru[15:8];
            6'd8: body = det_ru[7:0];
            6'd9: body = det_rd[31:24];
            6'd10: body = det_rd[23:16];
            6'd11: body = det_rd[15:8];
            default: body = det_rd[7:0];
        endcase else case (idx)
            6'd3: body = a_type;
            6'd4: body = a_status;
            6'd5: body = a_err;
            6'd6: body = a_free[15:8];
            6'd7: body = a_free[7:0];
            default: body = a_n;
        endcase
    end

    always @(posedge clk) begin
        tx_valid <= 1'b0;
        if (rst) begin
            busy <= 1'b0; res_pend <= 1'b0; ack_pend <= 1'b0; det_pend <= 1'b0; is_det <= 1'b0; res_seq <= 8'd0;
            idx <= 0; xr <= 0;
        end else begin
            if (ack_req) ack_pend <= 1'b1;
            if (dump_valid && !res_pend) begin
                res_i <= i_sum;  res_q <= q_sum;  res_en <= sum_en;
                res_pend <= 1'b1;
            end
            if (det_done && !det_pend) begin
                det_f <= det_flags;  det_ru <= det_u;  det_rd <= det_d;
                det_pend <= 1'b1;
            end
            if (load) res_seq <= 8'd0;

            if (!busy) begin
                if (ack_pend | ack_req) begin
                    ack_pend <= ack_pend & ack_req; // a request arriving while one is served stays pending
                    a_type <= ack_type; a_status <= status; a_err <= err;
                    a_free <= free;     a_n <= res_seq;
                    busy <= 1'b1; is_res <= 1'b0; is_det <= 1'b0; idx <= 0; xr <= 0;
                end else if (res_pend) begin
                    busy <= 1'b1; is_res <= 1'b1; is_det <= 1'b0; idx <= 0; xr <= 0;
                end else if (det_pend) begin
                    busy <= 1'b1; is_res <= 1'b0; is_det <= 1'b1; idx <= 0; xr <= 0;
                end
            end else if (tx_ready && !tx_valid) begin
                tx_data  <= body;
                tx_valid <= 1'b1;
                if (idx >= 6'd1 && idx != last) xr <= xr ^ body;
                if (idx == last) begin
                    busy <= 1'b0;
                    if (is_det) det_pend <= 1'b0;
                    if (is_res) begin
                        res_pend <= 1'b0;
                        res_seq  <= res_seq + 1'b1;
                    end
                end
                idx <= idx + 1'b1;
            end
        end
    end
endmodule

`default_nettype wire
