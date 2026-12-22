// Frame parser for the laptop -> FPGA direction. A frame is
//     A5 | TYPE | LEN | PAYLOAD (LEN bytes) | CHK        CHK = XOR of TYPE..PAYLOAD
// The parser hunts for A5, reads TYPE and LEN, checks that LEN makes sense for that
// type, collects the payload and only acts once the checksum matches: command
// payloads sit in `pay` until then, and DATA bytes go to sample_buf's tentative
// pointer, which is committed (good) or rolled back (bad). Every frame that is
// received to its end (checksum byte) is answered with one ACK, good or bad. A frame
// that stalls mid-way is dropped after the timeout WITHOUT an ACK: its error bit
// (timeout) shows in the next ACK, so the host learns of it by sending a PING.
// A frame with a bad length is skipped by its LEN (so its payload bytes are not
// misread as new frames). Errors are sticky bits in `err` until the host clears them.
// Outputs one-clock strobes to
// replay_ctrl.v and proto_tx.v; reads bytes from uart_rx.v.
//   types: 1 LOAD[prn,tap_en] 2 FCW[code32,carr32] 3 CTRL[flags,rate16]
//          4 DATA[bytes]  5 PING[]  6 TAPS[tap_en]
//          7 DETCFG[15 B, detector settings; see detector_regs.v]  8 LOCK[flags]
//   err bits: 0 checksum, 1 length/type, 2 no buffer room, 3 UART framing,
//             4 timeout, 5 FCW queue full, 6 result lost
`default_nettype none

module proto_rx #(parameter FW = 16, TIMEOUT_BITS = 22) (
    input  wire          clk,
    input  wire          rst,
    input  wire          in_valid,
    input  wire [7:0]    in_data,
    input  wire          uart_err,
    input  wire [1:0]    ext_err,         // pulses: [0] FCW queue full, [1] result lost
    input  wire          clr_err,
    input  wire [FW-1:0] buf_free,
    // sample buffer write side
    output wire          wr_en,
    output wire [7:0]    wr_data,
    output reg           commit,
    output reg           abort,
    // decoded commands (valid for one clock; payload in `pay`)
    output reg           cmd_load, cmd_fcw, cmd_ctrl, cmd_taps, cmd_det, cmd_lock,
    output reg  [127:0]  pay,
    output reg           ack_req,
    output reg  [7:0]    ack_type,
    output reg  [7:0]    err
);
    localparam [2:0] HUNT = 0, TYPE = 1, LEN = 2, PAY = 3, CHK = 4, SKIP = 5;
    localparam [7:0] SYNC = 8'hA5;

    reg [2:0]  state;
    reg [7:0]  ftype, xr;
    reg [8:0]  cnt;                        // bytes left in PAY / SKIP
    reg [TIMEOUT_BITS-1:0] idle;
    reg [7:0]  ep;                         // error events, folded into err one clock later
    reg        ack_d;                      // ack_req waits a clock so err/free/status are settled

    wire is_data = (ftype == 8'd4);
    assign wr_en   = in_valid & (state == PAY) & is_data;
    assign wr_data = in_data;

    // expected payload length per type; DATA only needs 1..255 bytes that fit
    wire [8:0] len_in = {1'b0, in_data};
    reg        len_ok, len_nobuf;
    always @* begin
        len_ok = 1'b0;
        len_nobuf = 1'b0;
        case (ftype)
            8'd1: len_ok = (in_data == 8'd2);
            8'd2: len_ok = (in_data == 8'd8);
            8'd3: len_ok = (in_data == 8'd3);
            8'd5: len_ok = (in_data == 8'd0);
            8'd6: len_ok = (in_data == 8'd1);
            8'd7: len_ok = (in_data == 8'd15);
            8'd8: len_ok = (in_data == 8'd1);
            8'd4: begin
                len_ok    = (in_data != 8'd0);
                len_nobuf = len_ok && ({{(FW-9){1'b0}}, len_in} > buf_free);
            end
            default: ;
        endcase
    end

    always @(posedge clk) begin
        commit <= 1'b0;  abort <= 1'b0;  ack_d <= 1'b0;  ack_req <= ack_d;
        cmd_load <= 1'b0; cmd_fcw <= 1'b0; cmd_ctrl <= 1'b0; cmd_taps <= 1'b0;
        cmd_det <= 1'b0; cmd_lock <= 1'b0;
        ep <= 8'd0;

        if (rst) begin
            state <= HUNT;
            err   <= 8'd0;
            ack_d <= 1'b0;
            idle  <= 0;
            pay   <= 128'd0;
            ack_type <= 8'd0;
        end else begin
            idle <= in_valid ? {TIMEOUT_BITS{1'b0}} : idle + 1'b1;
            if (state != HUNT && (&idle)) begin          // sender went quiet mid-frame
                state <= HUNT;
                abort <= 1'b1;
                ep[4] <= 1'b1;
            end else if (in_valid) case (state)
                HUNT: if (in_data == SYNC) state <= TYPE;
                TYPE: begin
                    ftype  <= in_data;
                    xr    <= in_data;
                    state <= LEN;
                end
                LEN: begin
                    xr <= xr ^ in_data;
                    if (len_ok && !len_nobuf) begin
                        cnt   <= len_in;
                        state <= (in_data == 8'd0) ? CHK : PAY;
                    end else begin
                        ep[1] <= !len_ok;
                        ep[2] <= len_nobuf;
                        cnt   <= len_in + 9'd1;           // payload plus the CHK byte
                        state <= SKIP;
                    end
                end
                PAY: begin
                    xr  <= xr ^ in_data;
                    cnt <= cnt - 1'b1;
                    if (!is_data) pay <= {pay[119:0], in_data};
                    if (cnt == 9'd1) state <= CHK;
                end
                CHK: begin
                    state   <= HUNT;
                    ack_d   <= 1'b1;
                    if ((xr ^ in_data) == 8'd0) begin
                        ack_type <= ftype;
                        case (ftype)
                            8'd1: cmd_load <= 1'b1;
                            8'd2: cmd_fcw  <= 1'b1;
                            8'd3: cmd_ctrl <= 1'b1;
                            8'd4: commit   <= 1'b1;
                            8'd6: cmd_taps <= 1'b1;
                            8'd7: cmd_det  <= 1'b1;
                            8'd8: cmd_lock <= 1'b1;
                            default: ;
                        endcase
                    end else begin
                        ack_type <= 8'd0;
                        abort <= 1'b1;
                        ep[0] <= 1'b1;
                    end
                end
                SKIP: begin
                    cnt <= cnt - 1'b1;
                    if (cnt == 9'd1) begin
                        state    <= HUNT;
                        ack_d    <= 1'b1;
                        ack_type <= 8'd0;
                    end
                end
                default: state <= HUNT;
            endcase
            err <= (clr_err ? 8'd0 : err) | ep | {1'b0, ext_err[1], ext_err[0], 1'b0, uart_err, 3'b000};
        end
    end
endmodule

`default_nettype wire
