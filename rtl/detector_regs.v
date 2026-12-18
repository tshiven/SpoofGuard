// Host-programmed detector settings. DETCFG (one frame, 15 bytes) writes them all and
// restarts the detector, because the detector needs its settings fixed while it learns:
//   byte 0   ctl: [0] run the detector  [1] adaptive: the detector drives the correlator's
//                 taps (else the host's manual taps, the default)  [2] lock
//                 [3] power_trigger  [5:4] mode_sel (0 always-3, 1 always-7, 2 adaptive)
//   bytes 1-10  h3_2 h7_2 s3_2 hp_2 lim   (Q8.8, 16 bits each, big-endian)
//   bytes 11-14 p_min (26 bits)
// LOCK (1 byte, bit 0) updates the lock input alone, without a restart: the host's
// tracking-lock decision changes while the detector runs. After reset everything is off:
// the detector is held in reset and the manual taps drive the correlator, so the
// communication and correlation path can be checked without it. Fed by proto_rx.v,
// feeds detector_channel.v and the tap mux in spoofguard_core.v.
`default_nettype none

module detector_regs (
    input  wire         clk,
    input  wire         rst,
    input  wire         cmd_det, cmd_lock,
    /* verilator lint_off UNUSEDSIGNAL */
    input  wire [127:0] pay,                   // only the low 15 bytes are used
    /* verilator lint_on UNUSEDSIGNAL */
    output reg          det_en, adaptive, lock, power_trigger,
    output reg  [1:0]   mode_sel,
    output reg  [15:0]  h3_2, h7_2, s3_2, hp_2, lim,
    output reg  [25:0]  p_min,
    output reg          det_restart            // one clock after DETCFG
);
    always @(posedge clk) begin
        det_restart <= cmd_det;
        if (rst) begin
            det_en <= 1'b0;  adaptive <= 1'b0;  lock <= 1'b1;  power_trigger <= 1'b0;
            mode_sel <= 2'd2;
            h3_2 <= 16'd0; h7_2 <= 16'd0; s3_2 <= 16'd0; hp_2 <= 16'd0; lim <= 16'd0;
            p_min <= 26'd1;
        end else begin
            if (cmd_det) begin
                det_en        <= pay[112];
                adaptive      <= pay[113];
                lock          <= pay[114];
                power_trigger <= pay[115];
                mode_sel      <= pay[117:116];
                h3_2 <= pay[111:96];  h7_2 <= pay[95:80];  s3_2 <= pay[79:64];
                hp_2 <= pay[63:48];   lim  <= pay[47:32];  p_min <= pay[25:0];
            end
            if (cmd_lock) lock <= pay[0];
        end
    end
endmodule

`default_nettype wire
