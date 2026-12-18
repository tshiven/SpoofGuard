// Tap selection: which chip each of the 7 correlator taps sees for one sample.
//
// Tap n uses the chip at floor(P + offset_n), where P = chip index + code_phase / 2^32
// and offsets are +1, +0.5, +0.25, 0, -0.25, -0.5, -1 chip (+ = early), as in
// tracking.py. Every offset is a whole number of quarter chips, so only the
// quarter of the chip we are in (code_phase[31:30]) matters, and the answer is
// always the previous, current or next chip:
//
//   quarter q:        0     1     2     3
//   VE  (+1)        next  next  next  next
//   E   (+0.5)      cur   cur   next  next
//   EM  (+0.25)     cur   cur   cur   next
//   P   (0)         cur   cur   cur   cur
//   LM  (-0.25)     prev  cur   cur   cur
//   L   (-0.5)      prev  prev  cur   cur
//   VL  (-1)        prev  prev  prev  prev
//
// Output bit n = tap n in the order VE, E, EM, P, LM, L, VL (tracking.TAP_NAMES).
// Combinational: a 2-input mux per tap at most.
`default_nettype none

module tap_select (
    input  wire       chip_prev,
    input  wire       chip,
    input  wire       chip_next,
    input  wire [1:0] quarter,
    output wire [6:0] tap_chip
);
    assign tap_chip[0] = chip_next;                              // VE
    assign tap_chip[1] = quarter[1]          ? chip_next : chip;  // E
    assign tap_chip[2] = (quarter == 2'd3)   ? chip_next : chip;  // EM
    assign tap_chip[3] = chip;                                   // P
    assign tap_chip[4] = (quarter == 2'd0)   ? chip_prev : chip;  // LM
    assign tap_chip[5] = quarter[1]          ? chip : chip_prev;  // L
    assign tap_chip[6] = chip_prev;                              // VL
endmodule

`default_nettype wire
