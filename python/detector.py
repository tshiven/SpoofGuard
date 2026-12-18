"""Spoofing detector on 1 ms correlator dumps: what the FPGA will run per satellite.

A spoofer that drags the receiver off the true signal must, for a while, put a
second correlation peak near the true one. That bends the correlation triangle:
it becomes lopsided (delta) or wider/narrower (ratio), and prompt amplitude may
jump. This file turns each satellite's 1 ms dumps into those shape metrics once
per second and raises an alarm when they move further than that satellite's own
recent behaviour allows.

Per satellite, per 1 s window (1000 dumps):
  1. Remove the navigation bits: S_k = sum over ms of sign(I_P) * I_k for each tap.
     (Per-ms sign instead of 20 ms bit sync: one comparator, no bit-edge search.)
  2. Metrics, for each symmetric tap pair (early e, late l):
        delta = (S_e - S_l) / (2 S_P)      lopsidedness
        ratio = (S_e + S_l) / (2 S_P)      width
     plus amplitude S_P / 1000 if power is used.
     3-tap mode has only the E-L pair; 7-tap adds EM-LM (+-0.25) and VE-VL (+-1).
  3. Each metric has a reference mean and variance that follow slow drift
     (multipath and elevation change, measured in validate_hw/compare_hw): an
     exponential average over ~32 windows (mean) and ~64 windows (variance),
     started from a 32-window learning phase. z = (m - mean) / sqrt(var).
  4. The statistic is max |z| over the metrics the mode has. Above the threshold
     in PERSIST consecutive windows -> alarm. While a satellite is above the
     threshold its references freeze, so an attack cannot be learned as normal.

Thresholds come only from clean data (calibrate()), set so every mode has the same
raw false-alarm rate; then modes are compared at equal false alarms.
"""
import numpy as np

from tracking import P, TAP_NAMES

WINDOW = 1000                 # ms per decision
LEARN = 32                    # windows of learning before alarms
MEAN_N, VAR_N = 32, 64        # exponential-average lengths (powers of 2: shifts in RTL)
PERSIST = 2                   # consecutive windows above threshold to declare
START = 5                     # s: first window used (after the tracking loops settle)

PAIRS = {"EL": ("E", "L"), "EM": ("EM", "LM"), "VE": ("VE", "VL")}
METRICS = {"3tap": ["dEL", "rEL"],
           "7tap": ["dEL", "rEL", "dEM", "rEM", "dVE", "rVE"]}


def window_sums(I, time):
    """Bit-wiped tap sums per whole 1 s window: (t_end [w], S [w, 7])."""
    first = np.searchsorted(time, START)
    count = max((len(I) - first) // WINDOW, 0)
    I = I[first:first + count * WINDOW].astype(np.int64)
    sign = np.where(I[:, P] < 0, -1, 1)
    S = (I * sign[:, None]).reshape(count, WINDOW, I.shape[1]).sum(axis=1)
    t_end = time[first + WINDOW - 1:first + count * WINDOW:WINDOW] + 1e-3
    return t_end, S


def window_metrics(S):
    """{name: [w]} for every metric, from bit-wiped sums."""
    out = {"amp": S[:, P] / WINDOW}
    two_p = 2.0 * S[:, P]
    for name, (e, l) in PAIRS.items():
        se, sl = S[:, TAP_NAMES.index(e)], S[:, TAP_NAMES.index(l)]
        out["d" + name] = (se - sl) / two_p
        out["r" + name] = (se + sl) / two_p
    return out


def z_scores(m, names):
    """Return (z [w, metrics]) with references that freeze while |z| is high.

    Freezing depends on the threshold, so this returns a function of it.
    """
    x = np.stack([m[n] for n in names], axis=1)

    def run(threshold):
        z = np.zeros_like(x)
        mean = x[:LEARN].mean(axis=0)
        var = x[:LEARN].var(axis=0)
        for w in range(LEARN, len(x)):
            z[w] = (x[w] - mean) / np.sqrt(var)
            if np.abs(z[w]).max() <= threshold:
                d = x[w] - mean
                mean = mean + d / MEAN_N
                var = var + (d * d - var) / VAR_N
        return z
    return run


def statistic(z):
    return np.abs(z).max(axis=1)


CUSUM_K = 0.5    # drift allowance in noise units: tuned to shifts of about 1 noise unit
WHITE = ("dEL",)   # the only metric measured white on clean data (EM-LM, VE-VL, ratios drift)


def cusum(m, names):
    """Slow path: two-sided CUSUM on delta E-L against a FIXED reference.

    Clean data shows delta E-L is white (lag-1 autocorrelation -0.5..+0.3; the DLL
    nulls it), so its learning-phase mean and spread stay valid, and a slow
    drag-off that an adapting reference would absorb keeps accumulating here:
    g+ = max(0, g+ + z - k), g- = max(0, g- - z - k). Returns max over metrics.
    """
    deltas = [n for n in names if n in WHITE]
    x = np.stack([m[n] for n in deltas], axis=1)
    z = (x - x[:LEARN].mean(axis=0)) / x[:LEARN].std(axis=0)
    up, down = np.zeros(x.shape[1]), np.zeros(x.shape[1])
    out = np.zeros(len(x))
    for w in range(LEARN, len(x)):
        up = np.maximum(0, up + z[w] - CUSUM_K)
        down = np.maximum(0, down - z[w] - CUSUM_K)
        out[w] = max(up.max(), down.max())
    return out


def alarms(stat, threshold, persist=PERSIST):
    """Window-by-window alarm state: above threshold for `persist` windows in a row."""
    above = stat > threshold
    run = np.zeros(len(above), int)
    for w in range(len(above)):
        run[w] = run[w - 1] + 1 if above[w] and w else int(above[w])
    return run >= persist


class Satellite:
    """One satellite's windows, ready for any mode and threshold."""

    def __init__(self, r, names):
        self.t, S = window_sums(r["I"], r["time"])
        self.m = window_metrics(S)
        self.names = names
        self.runner = z_scores(self.m, names)
        self.slow = cusum(self.m, names)
        self._cache = {}

    def stat(self, threshold):
        key = round(float(threshold), 6)
        if key not in self._cache:
            self._cache[key] = statistic(self.runner(threshold))
        return self._cache[key]


def calibrate(sats, span, alpha, lo=1.0, hi=60.0):
    """Threshold whose raw exceedance rate on clean windows in `span` is alpha.

    The statistic depends on the threshold (references freeze above it), so
    bisect on the threshold itself rather than taking one quantile.
    """
    def rate(h):
        hits = total = 0
        for s in sats:
            keep = (s.t > span[0]) & (s.t <= span[1])
            keep[:LEARN] = False
            hits += (s.stat(h)[keep] > h).sum()
            total += keep.sum()
        return hits / total
    for _ in range(40):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if rate(mid) > alpha else (lo, mid)
    return hi, rate(hi)


def calibrate_slow(sats, span, alpha):
    """CUSUM limit whose exceedance rate on clean windows in `span` is alpha."""
    values = np.concatenate([s.slow[(s.t > span[0]) & (s.t <= span[1]) &
                                    (np.arange(len(s.t)) >= LEARN)] for s in sats])
    limit = np.quantile(values, 1 - alpha)
    return limit, (values > limit).mean()
