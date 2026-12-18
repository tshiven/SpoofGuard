"""Calibrate the detector on clean data, then measure it on data it has never seen.

Protocol (fixed before looking at any detection result):
  calibration   clean300, 0-150 s: thresholds are set here and nowhere else, to the
                same raw false-alarm rate ALPHA per satellite-window in every mode.
  false alarms  clean300, 150-300 s (held out).
  detection     ds2 and ds3, all satellites. Onset = first second at which a
                satellite's prompt power differs from the same satellite in clean300
                by > 1 dB (ds2/ds3 are clean300's sky plus a spoofer, so clean300 is
                the oracle). Median over satellites. Independent of the detector.
ds2/ds3 before onset are the same sky as clean300 0-100 s, so their false alarms are
reported but are not independent evidence.

    python python/evaluate_detector.py          uses data/val_*_hw_prnNN.npz
"""
from glob import glob

import numpy as np
from scipy.stats import beta

from detector import LEARN, METRICS, Satellite, alarms, calibrate, calibrate_slow
from tracking import P

ALPHA = 0.01
CALIBRATE, HELD_OUT = (0, 150), (150, 300)
CONFIGS = {f"{mode}{'+power' if power else ''}": METRICS[mode] + (["amp"] if power else [])
           for power in (False, True) for mode in ("3tap", "7tap")}


def load_runs(name, mode="hw"):
    runs = {}
    for path in sorted(glob(f"data/val_{name}_{mode}_prn*.npz")):
        with np.load(path) as f:
            runs[int(f["prn"])] = {k: f[k] for k in ("I", "Q", "time")}
    return runs


def onset(clean, spoofed):
    """Median first second where |prompt power(spoofed) - power(clean)| moves > 1 dB."""
    firsts = []
    for prn, r in spoofed.items():
        c = clean[prn]
        n = min(len(r["I"]), len(c["I"])) // 1000 * 1000
        power = [10 * np.log10((x["I"][:n, P].astype(float) ** 2 +
                                x["Q"][:n, P].astype(float) ** 2).reshape(-1, 1000).mean(1))
                 for x in (r, c)]
        diff = power[0] - power[1]
        diff -= diff[10:80].mean()
        moved = np.flatnonzero(np.abs(diff[80:]) > 1)
        if len(moved):
            firsts.append(80 + moved[0])
    return float(np.median(firsts)), firsts


def interval(k, n, level=0.95):
    """Clopper-Pearson interval for a rate of k in n."""
    a = (1 - level) / 2
    return (beta.ppf(a, k, n - k + 1) if k else 0.0,
            beta.ppf(1 - a, k + 1, n - k) if k < n else 1.0)


class Rule:
    """v1: fast path only. v2: fast path OR CUSUM slow path, each given alpha / 2."""

    def __init__(self, sats, version):
        self.version = version
        share = ALPHA if version == "v1" else ALPHA / 2
        self.h, self.rate = calibrate(sats, CALIBRATE, share)
        self.limit = calibrate_slow(sats, CALIBRATE, share)[0] if version == "v2" else np.inf

    def raw(self, s):
        return (s.stat(self.h) > self.h) | (s.slow > self.limit)

    def state(self, s):
        return alarms(s.stat(self.h), self.h) | (s.slow > self.limit)


def false_alarms(sats, rule, span):
    raw = windows = events = declared = 0
    for s in sats:
        keep = (s.t > span[0]) & (s.t <= span[1])
        keep[:LEARN] = False
        state = rule.state(s)
        raw += rule.raw(s)[keep].sum()
        declared += state[keep].sum()
        rising = state & ~np.r_[False, state[:-1]]
        events += rising[keep].sum()
        windows += keep.sum()
    return raw, declared, events, windows


def detection(sats, rule, t0, quiet_until):
    """Per satellite: latency (s) of the first declared alarm after onset (None if
    never), declared windows while the sky was certainly clean (before
    quiet_until), and the share of windows after onset in alarm."""
    out = []
    for s in sats:
        state = rule.state(s)
        after = np.flatnonzero(state & (s.t > t0))
        before = state & (s.t <= quiet_until)
        before[:LEARN] = False
        frac = state[s.t > t0].mean()
        out.append((s.t[after[0]] - t0 if len(after) else None, before.sum(), frac))
    return out


def main():
    clean = load_runs("clean300")
    attacks = {name: load_runs(name) for name in ("ds2", "ds3")}
    onsets = {}
    for name, runs in attacks.items():
        onsets[name] = onset(clean, runs)
        print(f"{name}: onset {onsets[name][0]:.0f} s "
              f"(per satellite: {[int(f) for f in onsets[name][1]]})")

    for version in ("v1", "v2"):
        for config, names in CONFIGS.items():
            evaluate(version, config, names, clean, attacks, onsets)


def evaluate(version, config, names, clean, attacks, onsets):
    sats = [Satellite(r, names) for r in clean.values()]
    rule = Rule(sats, version)
    raw, declared, events, n = false_alarms(sats, rule, HELD_OUT)
    lo, hi = interval(raw, n)
    print(f"\n== {version} {config}: threshold {rule.h:.2f}, CUSUM limit {rule.limit:.1f}")
    print(f"   held-out clean: raw {raw}/{n} = {raw / n:.4f} [95% {lo:.4f}-{hi:.4f}], "
          f"declared windows {declared}, alarm events {events} "
          f"({events / (n / 3600):.1f} per satellite-hour)")
    for name, runs in attacks.items():
        t0, firsts = onsets[name]
        res = detection([Satellite(r, names) for r in runs.values()], rule, t0, min(firsts) - 5)
        lat = [r[0] for r in res if r[0] is not None]
        print(f"   {name}: detected {len(lat)}/{len(res)}; latency median "
              f"{np.median(lat) if lat else float('nan'):.0f} s, first "
              f"{min(lat) if lat else float('nan'):.0f} s; windows in alarm after onset "
              f"{np.mean([r[2] for r in res]):.0%}; false-alarm windows before "
              f"{min(firsts) - 5:.0f} s: {sum(r[1] for r in res)} | latency per PRN "
              f"{dict(zip(runs, [None if r[0] is None else int(r[0]) for r in res]))}")


if __name__ == "__main__":
    main()
