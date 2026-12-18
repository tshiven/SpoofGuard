"""Compare always-3-tap, always-7-tap and adaptive 3/7-tap on every recording.

Same protocol as evaluate_detector.py: thresholds and the suspicion level come only
from clean300 0-150 s; false alarms are counted on clean300 150-300 s; detection on
ds2, ds3 and the injected attacks (inject.py, onset 70 s exactly).

For each mode: satellites detected, latency (s from onset to the first declared
alarm), share of windows run with 7 taps after learning, false alarms.

    python python/evaluate_adaptive.py
"""
from glob import glob

import numpy as np

from adaptive import SUSPECT_RATE, run
from detector import LEARN, METRICS, Satellite
from evaluate_detector import CALIBRATE, HELD_OUT, Rule, load_runs, onset

MODES = ("always3", "always7", "adaptive")
SCENARIOS = ("off025", "off05", "off10", "off15", "drag")


def load_injected(name):
    runs = {}
    for path in sorted(glob(f"data/inj_{name}_prn*.npz")):
        with np.load(path) as f:
            runs[int(f["prn"])] = {k: f[k] for k in ("I", "Q", "time")}
    return runs


def thresholds(clean, power):
    extra = ["amp"] if power else []
    rules = {n: Rule([Satellite(r, METRICS[n] + extra) for r in clean.values()], "v2")
             for n in ("3tap", "7tap")}
    h3, h7, limit = rules["3tap"].h, rules["7tap"].h, rules["3tap"].limit
    stats = []
    for r in clean.values():
        out = run(r, "always3", h3, h7, limit, power=power)
        keep = (out["t"] > CALIBRATE[0]) & (out["t"] <= CALIBRATE[1])
        keep[:LEARN] = False
        stats.append(out["stat"][keep])
    suspect = np.quantile(np.concatenate(stats), 1 - SUSPECT_RATE)
    return h3, h7, limit, suspect


def summarize(runs, mode, th, power, t0, fa_span=None):
    latencies, seven, fa, windows, detected = [], [], 0, 0, 0
    for r in runs.values():
        out = run(r, mode, *th, power=power)
        t, alarm = out["t"], out["alarm"]
        steady = np.arange(len(t)) >= LEARN
        seven.append((out["taps"][steady] == 7).mean())
        if fa_span is not None:
            keep = steady & (t > fa_span[0]) & (t <= fa_span[1])
            rising = alarm & ~np.r_[False, alarm[:-1]]
            fa += rising[keep].sum()
            windows += keep.sum()
        if t0 is not None:
            hit = np.flatnonzero(alarm & (t > t0))
            if len(hit):
                detected += 1
                latencies.append(t[hit[0]] - t0)
    return dict(detected=detected, total=len(runs), latency=latencies,
                seven=float(np.mean(seven)), fa=fa, windows=windows)


def cell(s, attack=True):
    seven = f"7tap {s['seven']:4.0%}"
    if not attack:
        return f"FA events {s['fa']} in {s['windows']} win, {seven}"
    lat = np.median(s["latency"]) if s["latency"] else float("nan")
    return f"{s['detected']:2d}/{s['total']:<2d} lat {lat:4.0f}s, {seven}"


def main():
    clean = load_runs("clean300")
    attacks = {name: (load_runs(name), onset(clean, load_runs(name))[0]) for name in ("ds2", "ds3")}
    for name in SCENARIOS:
        runs = load_injected(name)
        if runs:
            attacks[name] = runs, 70.0
    for power in (False, True):
        th = thresholds(clean, power)
        print(f"\n=== {'SQM + power' if power else 'SQM only'}: h3 {th[0]:.2f}, h7 {th[1]:.2f}, "
              f"CUSUM {th[2]:.1f}, suspicion {th[3]:.2f}")
        print(f"{'data':10s} | " + " | ".join(f"{m:^30s}" for m in MODES))
        print(f"{'clean held':10s} | " + " | ".join(
            cell(summarize(clean, m, th, power, None, HELD_OUT), attack=False) for m in MODES))
        for name, (runs, t0) in attacks.items():
            fa_span = (LEARN, t0 - 5)
            results = [summarize(runs, m, th, power, t0, fa_span) for m in MODES]
            print(f"{name:10s} | " + " | ".join(cell(s) for s in results)
                  + f" | FA before onset {[s['fa'] for s in results]}")


if __name__ == "__main__":
    main()
