"""Adaptive 3/7-tap correlation: watch cheaply, look closely only when needed.

Seven taps see more of the correlation peak than three (+-0.25 and +-1 chip as well
as +-0.5), but cost more accumulators switching, more bits to send and, in a
time-shared datapath, more cycles per channel. This file runs one satellite's
detector window by window with a tap mode chosen per window:

  always3   E, P, L only
  always7   all seven taps
  adaptive  3 taps normally; 7 taps (from the next window) when
              - the 3-tap statistic passes a lower "suspicion" threshold,
              - the window's own statistic passed its alarm threshold (a scan
                saw something only the extra taps can see),
              - or the slow CUSUM passes half its alarm limit,
              - or an alarm is active,
              - or a scheduled scan is due (1 window in SCAN),
            staying in 7-tap for at least DWELL windows. Learning uses 7 taps.

The references of the extra 7-tap metrics only update in 7-tap windows, so they
go stale between scans; scans exist partly to keep them current. Alarm thresholds
are the ones calibrated for always3 / always7 (whichever mode the window ran in).

This is a model of the on-FPGA controller: every decision uses only the current
and past windows, and a mode change takes effect at the next window boundary.
"""
import numpy as np

from detector import (CUSUM_K, LEARN, MEAN_N, METRICS, PERSIST, VAR_N, WHITE, window_metrics,
                      window_sums)

SCAN = 10         # windows: one scheduled 7-tap window in every SCAN
DWELL = 5         # windows in 7-tap after a trigger
SUSPECT_RATE = 0.02


def run(r, mode, h3, h7, limit, suspect=np.inf, power=False):
    """Returns dict of per-window arrays: t, taps (3/7), stat, alarm."""
    t, S = window_sums(r["I"], r["time"])
    m = window_metrics(S)
    extra = ["amp"] if power else []
    names3 = METRICS["3tap"] + extra
    names7 = METRICS["7tap"] + extra
    x = np.stack([m[n] for n in names7], axis=1)
    in3 = np.array([n in names3 for n in names7])
    count = len(t)

    mean, var = x[:LEARN].mean(0), x[:LEARN].var(0)
    white = [names7.index(n) for n in WHITE]
    c_mean, c_std = x[:LEARN, white].mean(0), x[:LEARN, white].std(0)
    up = down = np.zeros(len(white))

    taps = np.full(count, 7)
    stat = np.zeros(count)
    alarm = np.zeros(count, bool)
    slow = np.zeros(count)
    above_run, dwell = 0, 0
    for w in range(LEARN, count):
        seven = mode == "always7" or (mode == "adaptive" and taps[w] == 7)
        taps[w] = 7 if seven else 3
        active = np.ones(len(names7), bool) if seven else in3
        z = (x[w] - mean) / np.sqrt(var)
        stat[w] = np.abs(z[active]).max()
        h = h7 if seven else h3
        if stat[w] <= h:   # freeze references while above threshold
            d = x[w] - mean
            mean = np.where(active, mean + d / MEAN_N, mean)
            var = np.where(active, var + (d * d - var) / VAR_N, var)
            above_run = 0
        else:
            above_run += 1
        zc = (x[w, white] - c_mean) / c_std
        up = np.maximum(0, up + zc - CUSUM_K)
        down = np.maximum(0, down - zc - CUSUM_K)
        slow[w] = max(up.max(), down.max())
        alarm[w] = above_run >= PERSIST or slow[w] > limit

        if mode == "adaptive" and w + 1 < count:
            stat3 = np.abs(z[in3]).max()
            # stat[w] > h: a scan saw something only 7 taps can see; keep looking
            trigger = stat3 > suspect or stat[w] > h or slow[w] > limit / 2 or alarm[w]
            dwell = DWELL if trigger else max(dwell - 1, 0)
            scan = (w + 1 - LEARN) % SCAN == 0
            taps[w + 1] = 7 if (dwell > 0 or scan) else 3
    return dict(t=t, taps=taps, stat=stat, alarm=alarm, slow=slow)
