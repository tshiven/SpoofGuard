"""How much does the fixed-point FPGA detector differ from the float detector?

Three levels, on the hardware-model tracking results (validate_hw.py, inject.py):
  metrics    always-7 windows line up exactly, so each fixed-point metric X / 2^16
             is compared with detector.py's float value from the same sums.
  decisions  window-by-window shape alarms of hw_detector (power not used) against
             adaptive.run(power=False), the validated float detector.
  outcomes   detection, latency, false alarms and 7-tap share per data set, for
             shape-only and for shape + the separate power flag.
The power path is new. Matching its raw exceedance to a target rate on clean300
0-150 s is unstable: the rate is set by a single 28-47 window episode on PRN 32 and
jumps from 1% to 0 between h = 3.96 and 3.97 (printed below). So the power path
uses the 3-tap shape threshold h3 (the same alpha/2 share), clear of that edge.
Shape thresholds are the float ones.

    python python/compare_detector.py
"""
import numpy as np

from adaptive import run as float_run
from detector import START, window_metrics, window_sums
from evaluate_adaptive import SCENARIOS, load_injected, thresholds
from evaluate_detector import CALIBRATE, HELD_OUT, load_runs
from hw_detector import F, HwDetector, Registers, run_recording

ONSETS = {"ds2": 110.0, "ds3": 116.0}    # estimates (evaluate_detector.onset)
MODES = ("always3", "always7", "adaptive")


def hw_run(r, regs):
    """Skip to START like the float detector, then run the fixed-point model."""
    first = int(np.searchsorted(r["time"], START))
    I = r["I"][first:].astype(np.int64)
    det = HwDetector(regs, settle=0)
    res, ends = run_recording(I, det)
    t = r["time"][first + np.array(ends)] + 1e-3
    return res, t


def power_rate(clean, base, hp):
    """Raw amp exceedance rate on clean calibration windows at threshold hp."""
    hits = total = 0
    for r in clean.values():
        res, t = hw_run(r, Registers(mode="always3", hp=hp, power_trigger=False, **base))
        keep = [i for i, x in enumerate(res) if x["phase"] == "run" and x["valid"]
                and CALIBRATE[0] < t[i] <= CALIBRATE[1]]
        hits += sum(res[i]["exceed_amp"] for i in keep)
        total += len(keep)
    return hits / total


def metric_errors(clean):
    names = ["dEL", "rEL", "dEM", "rEM", "dVE", "rVE"]
    worst = {n: 0.0 for n in names}
    for r in clean.values():
        res, _ = hw_run(r, Registers(mode="always7"))
        t, S = window_sums(r["I"], r["time"])
        m = window_metrics(S)
        for w, x in enumerate(res[:len(t)]):
            for k, n in enumerate(names):
                worst[n] = max(worst[n], abs(x["X"][k] / 2**F - m[n][w]))
    return worst


def outcome(runs, mode, regs_kw, t0, fa_span, use_power, power_trigger, float_th=None):
    """Per data set: detected, latencies, 7-tap share, FA events, window agreement."""
    stats = dict(detected=0, total=len(runs), lat=[], seven=[], ops=[], fa=0, agree=[])
    for r in runs.values():
        regs = Registers(mode=mode, power_trigger=power_trigger, **regs_kw)
        res, t = hw_run(r, regs)
        run = np.array([x["phase"] == "run" for x in res])
        alarm = np.array([x["alarm_shape"] or (use_power and x["alarm_power"]) for x in res])
        seven = np.array([x["mode7"] for x in res])
        stats["seven"].append(seven[run].mean())
        stats["ops"].append(np.where(seven[run], 7, 3).mean())
        rising = alarm & ~np.r_[False, alarm[:-1]]
        if fa_span:
            stats["fa"] += int((rising & run & (t > fa_span[0]) & (t <= fa_span[1])).sum())
        if t0 is not None:
            hit = np.flatnonzero(alarm & (t > t0))
            if len(hit):
                stats["detected"] += 1
                stats["lat"].append(t[hit[0]] - t0)
        if float_th is not None:           # shape alarms against the float detector
            f = float_run(r, mode, *float_th)
            n = min(len(f["alarm"]), len(alarm))
            stats["agree"].append((f["alarm"][32:n] == alarm[32:n]).mean())
    return stats


def fmt(s, attack):
    seven = f"7tap {np.mean(s['seven']):4.0%}"
    agree = f", agree {np.mean(s['agree']):.1%}" if s["agree"] else ""
    if not attack:
        return f"FA {s['fa']}, {seven}{agree}"
    lat = f"{np.median(s['lat']):4.0f}s" if s["lat"] else "   - "
    return f"{s['detected']:2d}/{s['total']:<2d} {lat} {seven}{agree}"


def main():
    clean = load_runs("clean300")
    print("Worst |fixed - float| per metric over all clean windows (always 7-tap):")
    print("  " + ", ".join(f"{n} {e:.2e}" for n, e in metric_errors(clean).items()))

    h3, h7, limit, suspect = thresholds(clean, power=False)
    base = dict(h3=h3, h7=h7, suspect=suspect, limit=limit)
    hp = h3
    print(f"\nShape thresholds (float calibration): h3 {h3:.3f} h7 {h7:.3f} suspicion "
          f"{suspect:.3f} CUSUM {limit:.2f}. Power: hp = h3 = {hp:.3f}")
    print("Power-path raw exceedance on clean calibration windows vs threshold:")
    for h in (3.5, 3.9, 3.96, 3.97, h3, 4.5):
        print(f"  hp {h:.3f}: {power_rate(clean, base, h):.4f}")
    regs_kw = dict(base, hp=hp)

    data = {"clean held": (clean, None, HELD_OUT)}
    for name, t0 in ONSETS.items():
        data[name] = (load_runs(name), t0, (32 + START, t0 - 5))
    for name in SCENARIOS:
        data[name] = (load_injected(name), 70.0, (32 + START, 65))
    float_th = (h3, h7, limit, suspect)
    for label, use_power, trig in (("SHAPE ONLY", False, False),
                                   ("SHAPE + POWER FLAG", True, True)):
        print(f"\n=== {label} (fixed point; 'agree' = window shape-alarm agreement with "
              f"the float detector)")
        print(f"{'data':10s} | " + " | ".join(f"{m:^34s}" for m in MODES))
        ops_rows = {}
        for name, (runs, t0, fa_span) in data.items():
            cells = []
            for mode in MODES:
                s = outcome(runs, mode, regs_kw, t0, fa_span, use_power, trig,
                            float_th if not use_power else None)
                cells.append(fmt(s, t0 is not None))
                ops_rows[name, mode] = np.mean(s["ops"])
            print(f"{name:10s} | " + " | ".join(cells))
        held = ops_rows["clean held", "adaptive"]
        print(f"active tap-sample operations, adaptive vs always-7, clean: {held:.2f} vs 7 "
              f"per sample -> {1 - held / 7:.1%} fewer")


if __name__ == "__main__":
    main()
