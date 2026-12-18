// Tap controller: chooses 3 or 7 correlator taps for the next window.
//
// Third stage of the spoofing detector (detector_channel.v). Checking the
// correlation peak with all seven taps costs more tap-sample operations than with
// E, P, L alone, so in adaptive mode the channel normally runs 3 taps and switches
// to 7 when it has a reason:
//   - a scheduled scan: run window 0, SCAN, 2*SCAN, ... (keeps the outer-tap
//     references current and bounds how long a 3-tap-invisible distortion lasts)
//   - a trigger from sqm_engine.v (suspicion, an exceeded threshold, CUSUM past
//     half its limit, an alarm); 7 taps then stay on for at least DWELL windows.
// Hysteresis comes from the suspicion threshold sitting below the alarm threshold
// plus the dwell: one borderline window cannot make the mode flicker.
// mode_sel: 0 always 3 taps, 1 always 7, 2 adaptive (3 is treated as adaptive).
// Settling and learning use 7 taps unless mode_sel = 0. mode_sel is meant to be
// static; change it together with a reset.
// The decision is registered on run_update/enter_run, i.e. at a window boundary;
// window_accum.v and accum_dump.v then apply it from the next window.
`default_nettype none

module tap_controller #(parameter SCAN = 10, DWELL = 5) (
    input  wire       clk,
    input  wire       rst,
    input  wire [1:0] mode_sel,
    input  wire       enter_run,
    input  wire       run_update,
    input  wire       trigger,
    output reg        mode7
);
    reg [$clog2(DWELL+1)-1:0] dwell;
    reg [$clog2(SCAN)-1:0]    index;     // run windows since the last scheduled scan

    wire [$clog2(DWELL+1)-1:0] dwell_next =
        trigger ? DWELL[$clog2(DWELL+1)-1:0] : (dwell != 0 ? dwell - 1'b1 : dwell);
    wire [$clog2(SCAN)-1:0] index_next = (index == SCAN - 1) ? 0 : index + 1'b1;

    always @(posedge clk) begin
        if (rst || enter_run) begin
            dwell <= 0;
            index <= 0;
            mode7 <= mode_sel != 2'd0;           // learning, then run window 0 (a scan)
        end else if (run_update) begin
            dwell <= dwell_next;
            index <= index_next;
            case (mode_sel)
                2'd0:    mode7 <= 1'b0;
                2'd1:    mode7 <= 1'b1;
                default: mode7 <= dwell_next != 0 || index_next == 0;
            endcase
        end
    end
endmodule
