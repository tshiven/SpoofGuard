// Window accumulator: 1 ms correlator dumps -> one set of bit-wiped 1 s tap sums.
//
// First stage of the spoofing detector (detector_channel.v). The correlator dumps
// I and Q per tap every code period; navigation bits flip the sign of all taps
// together, so each dump is multiplied by the sign of its own Prompt I before it is
// added: S_k += sign(I_P) * I_k. After WIN counted dumps the sums are handed to
// sqm_engine.v (win_done) and a new window starts.
//
// Missing data: need7 (from tap_controller.v) says which taps this window needs
// (E, P, L or all seven). A dump whose sum_en lacks any of them - the one dump
// after a 3 -> 7 switch, which was integrated before the new tap_en took effect -
// is skipped, not counted, so a disabled tap's 0 is never read as a measurement.
// Taps the window does not need are reported as 0 and flagged by win_mode7.
// lock (from the host) must stay high for every counted dump, else win_lock_ok = 0.
// A dump that arrives while the engine is still busy is dropped and sets the
// sticky overrun flag (cannot happen when a code period >= 2047 clocks).
//
// Widths: |I_k| <= 18441 per dump (2049 samples * 9), WIN <= 1024, so
// |S_k| < 2^25: 26-bit signed sums (SW). Negation is done after sign extension,
// so -(-32768) cannot wrap.
`default_nettype none

module window_accum #(parameter N = 7, AW = 16, SW = 26, WIN = 1000, P = 3) (
    input  wire              clk,
    input  wire              rst,
    input  wire              dump_valid,
    input  wire [N*AW-1:0]   i_sum,
    input  wire [N-1:0]      sum_en,
    input  wire              lock,
    input  wire              need7,
    input  wire              engine_busy,
    output reg               win_done,
    output reg  [N*SW-1:0]   win_s,
    output reg               win_lock_ok,
    output reg               win_mode7,
    output reg               overrun
);
    localparam [N-1:0] SEVEN = {N{1'b1}};
    localparam [N-1:0] THREE = 7'b0101010;       // E, P, L

    wire [N-1:0] need   = need7 ? SEVEN : THREE;
    wire         usable = (sum_en & need) == need;
    wire         negate = i_sum[P*AW + AW-1];     // Prompt I < 0

    reg  [N*SW-1:0] acc;
    reg  [$clog2(WIN+1)-1:0] count;
    reg             lock_ok;
    wire            last = count == WIN - 1;

    // this dump's contribution to each tap, already in SW bits
    reg  [N*SW-1:0] next;
    integer k;
    always @* begin
        for (k = 0; k < N; k = k + 1) begin : add
            reg [SW-1:0] x;
            x = {{(SW-AW){i_sum[k*AW + AW-1]}}, i_sum[k*AW +: AW]};
            next[k*SW +: SW] = need[k] ? acc[k*SW +: SW] + (negate ? -x : x) : {SW{1'b0}};
        end
    end

    always @(posedge clk) begin
        win_done <= 1'b0;
        if (rst) begin
            acc <= 0;
            count <= 0;
            lock_ok <= 1'b1;
            overrun <= 1'b0;
            win_s <= 0;
            win_lock_ok <= 1'b0;
            win_mode7 <= 1'b0;
        end else if (dump_valid) begin
            if (engine_busy) begin
                overrun <= 1'b1;
            end else if (usable) begin
                if (last) begin
                    win_s <= next;
                    win_lock_ok <= lock_ok & lock;
                    win_mode7 <= need7;
                    win_done <= 1'b1;
                    acc <= 0;
                    count <= 0;
                    lock_ok <= 1'b1;
                end else begin
                    acc <= next;
                    count <= count + 1'b1;
                    lock_ok <= lock_ok & lock;
                end
            end
        end
    end
endmodule
