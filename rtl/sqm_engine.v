// SQM engine: turns one window's tap sums into shape metrics, z-tests and alarms.
//
// Second stage of the spoofing detector (detector_channel.v), after
// window_accum.v. Runs once per 1 s window and finishes in ~1100 clocks, well
// before the next dump (>= 2047 clocks), so it can be fully sequential: one
// multiplier, one divider and one square root are shared by every step.
// Bit-exact with python/hw_detector.py; the arithmetic is documented there.
//
// Per window, in order:
//   validity   lock held and S_P >= p_min (p_min 0 acts as 1). Invalid windows
//              change no state at all (missing measurement, not a zero).
//   metrics    X_k = trunc((S_e -+ S_l) * 2^16 / (2 S_P)), saturated at
//              +-(2^19 - 1) when |N| >= 8 * 2 S_P; amp = S_P >> 6.  Only the
//              metrics whose taps the window had (win_mode7) are computed.
//   learn      32 valid windows: M_k += X, V_k += X^2 (M, V reused as sums),
//              then M = mean * 2^5, V = (32 sum X^2 - (sum X)^2) >> 4 = var * 2^6,
//              sigma8 = isqrt(V_dEL), K = sigma8 >> 1, LAM = (LIM * sigma8) >> 8.
//   run        d = X - (M >>> 5); exceed when d^2 * 2^14 > H2 * V (|z| > h with
//              H2 = h^2 in Q8.8, no square roots); suspicion likewise with S3.
//              CUSUM on delta E-L: e = (X << 3) - (M0 >>> 2) (sigma units * 8).
//              Then, per path not exceeded (shape / power), the averages:
//              M += ((X << 5) - M) >>> 5, V += ((d^2 << 6) - V) >>> 6.
//   flags      alarm_shape = shape exceed PERSIST windows running, or CUSUM > LAM;
//              alarm_power likewise for amp; trigger for tap_controller.v.
//
// Widths (worst case): S 26b; N, 2 S_P 27b; dividend 43b; X 20b (Q3.16);
// M 25b signed (5 fraction bits; holds sum X < 2^24 while learning);
// V 46b unsigned (6 fraction bits; holds sum X^2 < 2^44 while learning;
// |d| < 2^20 so d^2 << 6 < 2^46); H2 * V < 2^62; e 24b; U, D 32b saturating.
`default_nettype none

module sqm_engine #(parameter N = 7, SW = 26, SETTLE = 5, PERSIST = 2, P = 3) (
    input  wire              clk,
    input  wire              rst,
    // window from window_accum
    input  wire              win_done,
    input  wire [N*SW-1:0]   win_s,
    input  wire              win_lock_ok,
    input  wire              win_mode7,
    // host settings
    input  wire [15:0]       h3_2, h7_2, s3_2, hp_2,   // squared thresholds, Q8.8
    input  wire [15:0]       lim,                      // CUSUM limit in sigmas, Q8.8
    input  wire [SW-1:0]     p_min,
    input  wire              power_trigger,
    // to tap_controller
    output reg               enter_run,
    output reg               run_update,
    output reg               trigger,
    // results (valid with res_valid; alarms stay until the next valid run window)
    output wire              busy,
    output reg               res_valid,
    output reg               res_ok,
    output reg  [1:0]        res_phase,
    output reg               res_mode7,
    output reg               exceed_shape,
    output reg               exceed_amp,
    output reg               suspect,
    output reg               half,
    output reg               slow,
    output reg               alarm_shape,
    output reg               alarm_power,
    output reg  [31:0]       cusum_u,
    output reg  [31:0]       cusum_d,
    // each metric as it is computed (for tests and the host)
    output reg               x_strobe,
    output reg  [2:0]        x_index,
    output reg signed [19:0] x_value
);
    localparam [1:0] SETTLING = 2'd0, LEARNING = 2'd1, RUNNING = 2'd2;
    localparam [19:0] XMAX = 20'h7FFFF;
    localparam [6:0] MET7 = 7'b1111111, MET3 = 7'b1000011;   // dEL rEL ... amp
    localparam AMP = 6, LEARN = 32;

    localparam [4:0] IDLE = 0, START = 1, MET = 2, DIVW = 3, POST = 4, LMULW = 5,
                     DDW = 6, THW = 7, SUW = 8, AFTER = 9, INIT = 10, INITW = 11,
                     SQRTW = 12, LAMW = 13, UPD = 14, UPDW = 15, FLAGS = 16, ALARMS = 17,
                     DONE = 18;
    reg [4:0] state;
    assign busy = state != IDLE;

    // ---- state -----------------------------------------------------------------
    reg  [1:0]  phase;
    reg  [5:0]  count;              // settle or learning windows so far
    reg  [2:0]  k;
    reg  [6:0]  present;            // metrics this window has
    reg signed [24:0] M [0:N-1];
    reg  [45:0] V [0:N-1];
    reg signed [20:0] dmem [0:N-1];
    reg signed [19:0] xk;
    reg  [39:0] ddk;
    reg  [21:0] cus_k;
    reg  [29:0] LAM;
    reg signed [22:0] c_ref;
    reg  [1:0]  run_shape, run_amp;
    wire [45:0] v0 = V[0];          // learned variance of delta E-L, for the CUSUM scale

    // ---- shared arithmetic -----------------------------------------------------
    reg         mul_go, div_go, sqrt_go;
    reg  [45:0] mul_a;
    reg  [24:0] mul_b;
    /* verilator lint_off UNUSEDSIGNAL */
    wire [70:0] mul_p;              // every product used here is < 2^62
    wire        mul_busy, div_busy, sqrt_busy;   // the FSM waits on done instead
    wire [42:0] div_q;              // < 2^19 whenever the divider is used (sat checked first)
    /* verilator lint_on UNUSEDSIGNAL */
    wire        mul_done, div_done, sqrt_done;
    reg  [42:0] div_n;
    reg  [26:0] div_d;
    wire [22:0] sqrt_r;
    seq_mul  #(.AW(46), .BW(25)) u_mul (.clk(clk), .rst(rst), .start(mul_go), .a(mul_a),
             .b(mul_b), .p(mul_p), .busy(mul_busy), .done(mul_done));
    seq_div  #(.NW(43), .DW(27)) u_div (.clk(clk), .rst(rst), .start(div_go), .n(div_n),
             .d(div_d), .q(div_q), .busy(div_busy), .done(div_done));
    seq_sqrt #(.W(46)) u_sqrt (.clk(clk), .rst(rst), .start(sqrt_go), .x(v0),
             .r(sqrt_r), .busy(sqrt_busy), .done(sqrt_done));

    // ---- window sums and this metric's numerator -------------------------------
    wire signed [SW-1:0] sp = win_s[P*SW +: SW];
    wire [SW-1:0] pmin1 = (p_min == 0) ? {{(SW-1){1'b0}}, 1'b1} : p_min;
    wire window_ok = win_lock_ok && (sp >= $signed(pmin1));

    reg [2:0] e_tap, l_tap;
    always @* begin
        case (k[2:1])
            2'd0:    begin e_tap = 3'd1; l_tap = 3'd5; end     // E, L
            2'd1:    begin e_tap = 3'd2; l_tap = 3'd4; end     // EM, LM
            default: begin e_tap = 3'd0; l_tap = 3'd6; end     // VE, VL
        endcase
    end
    wire signed [SW:0] se = {win_s[e_tap*SW + SW-1], win_s[e_tap*SW +: SW]};
    wire signed [SW:0] sl = {win_s[l_tap*SW + SW-1], win_s[l_tap*SW +: SW]};
    wire signed [SW:0] num = k[0] ? se + sl : se - sl;           // ratio : delta
    wire [SW:0]  mag  = num[SW] ? -num : num;                    // |N| < 2^26
    wire [SW:0]  twop = {sp, 1'b0};                              // 2 S_P, positive
    wire         sat  = {3'b000, mag} >= {twop, 3'b000};         // quotient >= 2^19
    wire signed [19:0] amp_x = sp[SW-1:6];                       // S_P >> 6 < 2^19

    // ---- run-time arithmetic ----------------------------------------------------
    wire signed [24:0] mk = M[k];
    wire signed [20:0] dk = {xk[19], xk} - {{1{mk[24]}}, mk[24:5]};      // X - (M >>> 5)
    wire [20:0] dk_abs = dk[20] ? -dk : dk;
    wire signed [20:0] dk_mem = dmem[k];
    wire [20:0] dmem_abs = dk_mem[20] ? -dk_mem : dk_mem;
    wire [19:0] xk_abs = xk[19] ? -xk : xk;
    wire [23:0] mk_abs = mk[24] ? -mk[23:0] : mk[23:0];
    wire [15:0] h2_sel = (k == AMP) ? hp_2 : (win_mode7 ? h7_2 : h3_2);
    wire        over   = {8'd0, ddk, 14'd0} > mul_p[61:0];          // d^2 2^14 > H2 V

    // CUSUM step for delta E-L (k = 0): 34-bit signed covers U + |e| + K
    wire signed [23:0] e_cus = {xk[19], xk, 3'b000} - {c_ref[22], c_ref};
    wire signed [34:0] e_ext  = {{11{e_cus[23]}}, e_cus};
    wire signed [34:0] u_next = $signed({3'b000, cusum_u}) + e_ext - $signed({13'd0, cus_k});
    wire signed [34:0] d_next = $signed({3'b000, cusum_d}) - e_ext - $signed({13'd0, cus_k});
    function [31:0] clamp(input signed [34:0] v);
        clamp = v[34] ? 32'd0 : (|v[33:32] ? 32'hFFFF_FFFF : v[31:0]);
    endfunction

    // mean / variance updates (one metric per clock in UPDW)
    wire signed [25:0] m_step = {dk_mem, 5'b0} - {21'd0, mk[4:0]};       // (X<<5) - M
    wire signed [46:0] v_step = $signed({1'b0, mul_p[39:0], 6'b0}) - $signed({1'b0, V[k]});
    /* verilator lint_off UNUSEDSIGNAL */
    wire signed [46:0] v_shift = v_step >>> 6;           // bit 46 equals bit 45 here
    wire signed [25:0] m_new = M[k] + (m_step >>> 5);   // stays a mean of 20-bit X: fits 25b
    // end of learning: (32 sum X^2 - (sum X)^2) >> 4, never negative (Cauchy-Schwarz)
    wire [54:0] v_init = ({4'd0, V[k], 5'b0} - {6'd0, mul_p[48:0]}) >> 4;
    /* verilator lint_on UNUSEDSIGNAL */

    integer i;
    always @(posedge clk) begin
        mul_go <= 1'b0; div_go <= 1'b0; sqrt_go <= 1'b0;
        enter_run <= 1'b0; run_update <= 1'b0; res_valid <= 1'b0; x_strobe <= 1'b0;
        if (rst) begin
            state <= IDLE;
            phase <= (SETTLE == 0) ? LEARNING : SETTLING;
            count <= 0;
            for (i = 0; i < N; i = i + 1) begin
                M[i] <= 0; V[i] <= 0; dmem[i] <= 0;
            end
            cusum_u <= 0; cusum_d <= 0; cus_k <= 0; LAM <= 0; c_ref <= 0;
            run_shape <= 0; run_amp <= 0;
            alarm_shape <= 1'b0; alarm_power <= 1'b0; trigger <= 1'b0;
            res_ok <= 1'b0; res_phase <= 0; res_mode7 <= 1'b0;
            exceed_shape <= 1'b0; exceed_amp <= 1'b0; suspect <= 1'b0;
            half <= 1'b0; slow <= 1'b0;
        end else case (state)
            IDLE: if (win_done) state <= START;

            START: begin
                res_phase <= phase; res_mode7 <= win_mode7; res_ok <= window_ok;
                exceed_shape <= 1'b0; exceed_amp <= 1'b0; suspect <= 1'b0;
                half <= 1'b0; slow <= 1'b0;
                present <= win_mode7 ? MET7 : MET3;
                k <= 0;
                if (phase == SETTLING) begin
                    count <= (count == SETTLE - 1) ? 6'd0 : count + 1'b1;
                    if (count == SETTLE - 1) phase <= LEARNING;
                    state <= DONE;
                end else
                    state <= window_ok ? MET : DONE;
            end

            MET: if (!present[k]) begin
                k <= k + 1'b1;                       // metrics 2..5 skipped in 3-tap
            end else if (k == AMP) begin
                xk <= amp_x; state <= POST;
            end else if (sat) begin
                xk <= num[SW] ? -$signed(XMAX) : $signed(XMAX); state <= POST;
            end else begin
                div_n <= {mag[26:0], 16'b0}; div_d <= twop[26:0]; div_go <= 1'b1;
                state <= DIVW;
            end

            DIVW: if (div_done) begin
                xk <= num[SW] ? -$signed(div_q[19:0]) : $signed(div_q[19:0]);
                state <= POST;
            end

            POST: begin
                x_strobe <= 1'b1; x_index <= k; x_value <= xk;
                if (phase == LEARNING) begin
                    M[k] <= M[k] + {{5{xk[19]}}, xk};
                    mul_a <= {26'd0, xk_abs}; mul_b <= {5'd0, xk_abs}; mul_go <= 1'b1;
                    state <= LMULW;
                end else begin
                    if (k == 0) begin
                        cusum_u <= clamp(u_next);
                        cusum_d <= clamp(d_next);
                    end
                    dmem[k] <= dk;
                    mul_a <= {25'd0, dk_abs}; mul_b <= {4'd0, dk_abs}; mul_go <= 1'b1;
                    state <= DDW;
                end
            end

            LMULW: if (mul_done) begin
                V[k] <= V[k] + mul_p[45:0];
                k <= k + 1'b1;
                state <= (k == AMP) ? AFTER : MET;
            end

            DDW: if (mul_done) begin
                ddk <= mul_p[39:0];
                mul_a <= V[k]; mul_b <= {9'd0, h2_sel}; mul_go <= 1'b1;
                state <= THW;
            end

            THW: if (mul_done) begin
                if (k == AMP) exceed_amp <= over;
                else if (over) exceed_shape <= 1'b1;
                if (k < 2) begin
                    mul_a <= V[k]; mul_b <= {9'd0, s3_2}; mul_go <= 1'b1;
                    state <= SUW;
                end else begin
                    k <= k + 1'b1;
                    state <= (k == AMP) ? AFTER : MET;
                end
            end

            SUW: if (mul_done) begin
                if (over) suspect <= 1'b1;
                k <= k + 1'b1;
                state <= MET;
            end

            AFTER: begin
                k <= 0;
                if (phase == LEARNING) begin
                    count <= count + 1'b1;
                    state <= (count == LEARN - 1) ? INIT : DONE;
                end else
                    state <= UPD;
            end

            // ---- end of learning: sums -> mean and variance, CUSUM scale ----------
            INIT: if (k == N) begin
                sqrt_go <= 1'b1; state <= SQRTW;
            end else if (!present[k]) begin
                k <= k + 1'b1;
            end else begin
                mul_a <= {22'd0, mk_abs}; mul_b <= {1'b0, mk_abs}; mul_go <= 1'b1;
                state <= INITW;
            end

            INITW: if (mul_done) begin
                V[k] <= v_init[45:0];                  // < 2^44
                k <= k + 1'b1;
                state <= INIT;
            end

            SQRTW: if (sqrt_done) begin
                cus_k <= sqrt_r[22:1];
                mul_a <= {23'd0, sqrt_r}; mul_b <= {9'd0, lim}; mul_go <= 1'b1;
                state <= LAMW;
            end

            LAMW: if (mul_done) begin
                LAM <= mul_p[37:8];
                c_ref <= M[0][24:2];
                cusum_u <= 0; cusum_d <= 0;
                phase <= RUNNING; count <= 0;
                enter_run <= 1'b1;
                state <= DONE;
            end

            // ---- run: update the averages of each path that did not exceed --------
            UPD: if (k == N) begin
                state <= FLAGS;
            end else if (!present[k] || (k == AMP ? exceed_amp : exceed_shape)) begin
                k <= k + 1'b1;
            end else begin
                mul_a <= {25'd0, dmem_abs}; mul_b <= {4'd0, dmem_abs}; mul_go <= 1'b1;
                state <= UPDW;
            end

            UPDW: if (mul_done) begin
                M[k] <= m_new[24:0];
                V[k] <= V[k] + v_shift[45:0];
                k <= k + 1'b1;
                state <= UPD;
            end

            FLAGS: begin
                slow <= (cusum_u > {2'b00, LAM}) || (cusum_d > {2'b00, LAM});
                half <= (cusum_u > {3'b000, LAM[29:1]}) || (cusum_d > {3'b000, LAM[29:1]});
                run_shape <= exceed_shape ? (run_shape == 2'd3 ? 2'd3 : run_shape + 1'b1) : 2'd0;
                run_amp   <= exceed_amp   ? (run_amp   == 2'd3 ? 2'd3 : run_amp   + 1'b1) : 2'd0;
                state <= ALARMS;             // alarms use the counters just updated
            end

            ALARMS: begin
                alarm_shape <= run_shape >= PERSIST || slow;
                alarm_power <= run_amp >= PERSIST;
                trigger <= suspect || exceed_shape || half || run_shape >= PERSIST || slow
                           || (power_trigger && (exceed_amp || run_amp >= PERSIST));
                run_update <= 1'b1;
                state <= DONE;
            end

            DONE: begin
                res_valid <= 1'b1;
                state <= IDLE;
            end

            default: state <= IDLE;
        endcase
    end
endmodule
