"""Bit-exact model of the FPGA spoofing detector (detector_channel.v and its parts).

The float detector (detector.py, adaptive.py) chose the method; this file pins down
the integer arithmetic the RTL performs, so the cocotb tests can compare the RTL
window by window and so we can measure what fixed point changes.

Per 1 ms dump (window_accum.v): add sign(I_P) * I_k into 26-bit window sums for
the taps the current window needs. A dump whose sum_en lacks one of those taps
(the single dump after a 3->7 switch) is skipped, never read as zeros. After WIN
counted dumps the window goes to the engine.

Per window (sqm_engine.v), all integers:
  metrics   X = trunc(N * 2^16 / (2 S_P)), saturated to +-(2^19 - 1)   (Q3.16)
            N = S_e - S_l (delta) or S_e + S_l (ratio); amp X = S_P >> 6
  validity  lock held for the whole window and S_P >= p_min (>= 1): weak prompts
            and divisions near zero never produce a metric
  learning  32 valid windows: M = sum X (mean with 5 fraction bits),
            V = (32 sum X^2 - (sum X)^2) >> 4 (variance with 6 fraction bits)
  z-test    d = X - (M >> 5); |z| > h  <=>  d^2 * 2^14 > H2 * V, H2 = h^2 in Q8.8
  update    only if the path did not exceed: M += ((X << 5) - M) >> 5,
            V += ((d^2 << 6) - V) >> 6        (the 1/32 and 1/64 averages)
  CUSUM     on delta E-L with the learned mean c = M >> 2 and sigma8 = isqrt(V)
            (sigma with 3 fraction bits): e = (X << 3) - c,
            U = sat(max(0, U + e - K)), D = sat(max(0, D - e - K)), K = sigma8 >> 1,
            alarm when U or D > LAM = (LIM * sigma8) >> 8, LIM in Q8.8
  flags     alarm_shape = (shape exceed PERSIST windows in a row) or CUSUM;
            alarm_power = (amp exceed PERSIST windows in a row): separate path,
            separate references, so shape-only performance can be read off alone
  control   tap_controller.v, as adaptive.py: scan every SCAN run windows, DWELL
            after a trigger; the decision applies from the next window.
Invalid windows change nothing (no learning, no update, no counters, same mode).
"""
from math import isqrt

import numpy as np

TAP_P = 3
THREE, SEVEN = 0b0101010, 0b1111111
F, XMAX, AMP_SHIFT = 16, (1 << 19) - 1, 6
LEARN, MEAN_SHIFT, VAR_SHIFT = 32, 5, 6
UMAX = (1 << 32) - 1
METRICS = ["dEL", "rEL", "dEM", "rEM", "dVE", "rVE", "amp"]
PAIR = {"EL": (1, 5), "EM": (2, 4), "VE": (0, 6)}        # (early, late) tap index
SHAPE3, SHAPE7, AMP, DEL = [0, 1], [0, 1, 2, 3, 4, 5], 6, 0
MODES = {"always3": 0, "always7": 1, "adaptive": 2}


def q88(x):
    return int(round(x * 256))


def metric(S, k):
    """One metric from window sums (S_P >= 1 is guaranteed by validity)."""
    if k == AMP:
        return S[TAP_P] >> AMP_SHIFT
    name = METRICS[k]
    e, l = PAIR[name[1:]]
    n = S[e] - S[l] if name[0] == "d" else S[e] + S[l]
    d = 2 * S[TAP_P]
    mag = abs(n)
    q = XMAX if mag >= d << 3 else (mag << F) // d     # q >= 2^19 <=> |n| >= 8 d
    return -q if n < 0 else q


class Registers:
    """Host-programmed settings (detector_channel.v inputs)."""

    def __init__(self, h3=4.16, h7=4.36, suspect=3.20, hp=4.0, limit=14.3, p_min=1,
                 mode="adaptive", power_trigger=True):
        self.h3_2, self.h7_2 = q88(h3 * h3), q88(h7 * h7)
        self.s3_2, self.hp_2 = q88(suspect * suspect), q88(hp * hp)
        self.lim = q88(limit)
        self.p_min = max(p_min, 1)
        self.mode = MODES[mode]
        self.power_trigger = power_trigger


class HwDetector:
    def __init__(self, regs, win=1000, settle=5, scan=10, dwell=5, persist=2):
        self.r, self.win, self.settle = regs, win, settle
        self.scan, self.dwell_len, self.persist = scan, dwell, persist
        self.reset()

    def reset(self):
        # settle windows seen / learning windows; settle = 0 means start learning at once
        self.phase, self.count = ("settle" if self.settle else "learn"), 0
        self.mode7 = self.r.mode != MODES["always3"]
        self.SX, self.SXX = [0] * 7, [0] * 7
        self.M, self.V = [0] * 7, [0] * 7
        self.c_ref = self.K = self.LAM = 0
        self.U = self.D = 0
        self.run_shape = self.run_amp = 0
        self.dwell = self.index = 0
        self.alarm_shape = self.alarm_power = False
        # per-dump window accumulation (feed interface)
        self.acc, self.n, self.lock_ok = [0] * 7, 0, True

    def required(self):
        return SEVEN if self.mode7 else THREE

    # ---- per dump (window_accum.v) -------------------------------------------------
    def feed(self, I, sum_en, lock=True):
        """One 1 ms dump: I = 7 signed sums. Returns the window result or None."""
        need = self.required()
        if sum_en & need != need:
            return None                                  # skipped dump (taps missing)
        sign = -1 if I[TAP_P] < 0 else 1
        for k in range(7):
            if need >> k & 1:
                self.acc[k] += sign * I[k]
        self.lock_ok &= bool(lock)
        self.n += 1
        if self.n < self.win:
            return None
        S, ok = self.acc, self.lock_ok
        self.acc, self.n, self.lock_ok = [0] * 7, 0, True
        return self.window(S, ok)

    # ---- per window (sqm_engine.v + tap_controller.v) -------------------------------
    def window(self, S, lock_ok):
        mode7 = self.mode7
        present = SHAPE7 + [AMP] if mode7 else SHAPE3 + [AMP]
        valid = lock_ok and S[TAP_P] >= self.r.p_min
        out = dict(phase=self.phase, mode7=mode7, valid=valid, X=[None] * 7,
                   exceed_shape=False, exceed_amp=False, suspect=False, half=False,
                   slow=False)
        if self.phase == "settle":
            self.count += 1
            if self.count == self.settle:
                self.phase, self.count = "learn", 0
            return self._finish(out)
        if not valid:
            return self._finish(out)
        X = [metric(S, k) if k in present else None for k in range(7)]
        out["X"] = X

        if self.phase == "learn":
            for k in present:
                self.SX[k] += X[k]
                self.SXX[k] += X[k] * X[k]
            self.count += 1
            if self.count == LEARN:
                for k in present:
                    self.M[k] = self.SX[k]
                    self.V[k] = (LEARN * self.SXX[k] - self.SX[k] ** 2) >> 4
                sigma8 = isqrt(self.V[DEL])
                self.K, self.LAM = sigma8 >> 1, (self.r.lim * sigma8) >> 8
                self.c_ref = self.M[DEL] >> 2
                self.phase, self.index = "run", 0
                self.mode7 = self.r.mode != MODES["always3"]   # first run window: a scan
            return self._finish(out)

        d = {k: X[k] - (self.M[k] >> MEAN_SHIFT) for k in present}
        dd = {k: d[k] * d[k] for k in present}
        h2 = self.r.h7_2 if mode7 else self.r.h3_2
        shape = [k for k in present if k != AMP]
        exceed = {k: (dd[k] << 14) > h2 * self.V[k] for k in shape}
        exceed[AMP] = (dd[AMP] << 14) > self.r.hp_2 * self.V[AMP]
        out["exceed_shape"] = any(exceed[k] for k in shape)
        out["exceed_amp"] = exceed[AMP]
        out["suspect"] = any((dd[k] << 14) > self.r.s3_2 * self.V[k] for k in SHAPE3)
        groups = [(shape, out["exceed_shape"]), ([AMP], out["exceed_amp"])]
        for keys, frozen in groups:
            if not frozen:
                for k in keys:
                    self.M[k] += ((X[k] << MEAN_SHIFT) - self.M[k]) >> MEAN_SHIFT
                    self.V[k] += ((dd[k] << VAR_SHIFT) - self.V[k]) >> VAR_SHIFT
        e = (X[DEL] << 3) - self.c_ref
        self.U = min(max(0, self.U + e - self.K), UMAX)
        self.D = min(max(0, self.D - e - self.K), UMAX)
        out["slow"] = self.U > self.LAM or self.D > self.LAM
        out["half"] = self.U > self.LAM >> 1 or self.D > self.LAM >> 1
        self.run_shape = min(self.run_shape + 1, 3) if out["exceed_shape"] else 0
        self.run_amp = min(self.run_amp + 1, 3) if out["exceed_amp"] else 0
        self.alarm_shape = self.run_shape >= self.persist or out["slow"]
        self.alarm_power = self.run_amp >= self.persist

        trigger = (out["suspect"] or out["exceed_shape"] or out["half"] or self.alarm_shape
                   or (self.r.power_trigger and (out["exceed_amp"] or self.alarm_power)))
        self.dwell = self.dwell_len if trigger else max(self.dwell - 1, 0)
        self.index = (self.index + 1) % self.scan
        if self.r.mode == MODES["adaptive"]:
            self.mode7 = self.dwell > 0 or self.index == 0
        return self._finish(out)

    def _finish(self, out):
        out.update(alarm_shape=self.alarm_shape, alarm_power=self.alarm_power,
                   next_mode7=self.mode7, U=self.U, D=self.D)
        return out


def run_recording(I, det, lock=None):
    """Whole recording of 1 ms dumps (7-tap, as hw_tracker gives) through the
    detector, emulating accum_dump: a new tap set reaches the dumps two dumps after
    the window that chose it (one dump in the old mode, then the new one).
    Returns (list of window results, dump index where each window ended)."""
    I = np.asarray(I).astype(np.int64)
    sign = np.where(I[:, TAP_P] < 0, -1, 1)
    wiped = I * sign[:, None]
    results, ends = [], []
    start, old_mode7 = 0, det.mode7
    while True:
        need7 = det.mode7
        if need7 and not old_mode7:
            start += 1                     # the dump still in 3-tap mode is skipped
        if start + det.win > len(I):
            break
        S = wiped[start:start + det.win].sum(axis=0)
        mask = SEVEN if need7 else THREE
        S = [int(S[k]) if mask >> k & 1 else 0 for k in range(7)]
        ok = True if lock is None else bool(np.all(lock[start:start + det.win]))
        before = det.mode7
        results.append(det.window(S, ok))
        ends.append(start + det.win - 1)
        start += det.win
        old_mode7 = before
    return results, ends
