"""Stage 7: always-3 vs always-7 vs adaptive taps with the fixed-point detector, saved to disk.

compare_detector.py prints the same comparison; this file runs it with the same frozen
protocol and stores per-satellite results, so tables and plots can be rebuilt and
checked without rerunning the model. What is computed here is SIMULATION: HwDetector
(bit-exact with detector_channel.v) on the hardware-model tracking results
(data/val_*_hw_prnNN.npz from validate_hw.py, and data/inj_*.npz from inject.py).

Protocol (unchanged, fixed before any detection result was seen):
  thresholds   from clean300 0-150 s only (evaluate_adaptive.thresholds; power path
               uses hp = h3, as compare_detector.py). Nothing is tuned here.
  false alarms clean300 150-300 s (held out). Raw rate = run windows whose shape test
               or CUSUM exceeds (+ power test when the power path counts), with a
               Clopper-Pearson interval over windows treated as independent, and the
               same interval over an effective count that allows for lag-1
               correlation between consecutive windows.
  detection    first declared alarm after the onset (compare_detector.ONSETS for
               ds2/ds3, estimated from prompt power; 70 s exactly for injected
               attacks). Also reported with a 60 s deadline after onset.
  tap use      7-tap share of run windows and ACTIVE TAP OPERATIONS per sample (3 or 7
               taps x I/Q accumulations), i.e. what the model's controller chose. This
               is a count of enabled taps, not switching activity and not power (see
               switching_activity.py for simulated toggles).

Output is deterministic: rerunning on the same inputs and sources gives identical
results; provenance records SHA-256 of every input file and of the source files
the numbers depend on, plus the git commit it was generated from (context only).

    python python/benchmark_modes.py        -> results/stage7/modes.json, modes.md
"""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

from compare_detector import ONSETS
from detector import START, window_metrics, window_sums
from evaluate_adaptive import SCENARIOS, load_injected, thresholds
from evaluate_detector import CALIBRATE, HELD_OUT, interval, load_runs, onset
from hw_detector import (AMP, MEAN_SHIFT, SHAPE3, SHAPE7, TAP_P, HwDetector, Registers,
                         metric, run_recording)

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "stage7"
MODES = ("always3", "always7", "adaptive")
CONFIGS = {"shape": dict(use_power=False, power_trigger=False),
           "shape+power": dict(use_power=True, power_trigger=True)}
DEADLINE = 60.0                       # s after onset, secondary detection definition
INJ_ONSET = 70.0


class ZDetector(HwDetector):
    """HwDetector that also reports the statistic it tested: max |z| over the shape
    metrics present, and |z| of amp, from the references before this window's update.
    z^2 = 64 d^2 / V exactly matches the RTL test (d^2 << 14 > h^2 * 256 * V)."""

    def window(self, S, lock_ok):
        z = za = None
        if self.phase == "run" and lock_ok and S[TAP_P] >= self.r.p_min:
            present = SHAPE7 if self.mode7 else SHAPE3
            def zk(k):
                d = metric(S, k) - (self.M[k] >> MEAN_SHIFT)
                return float(np.sqrt(64 * d * d / self.V[k])) if self.V[k] else float("inf")
            z, za = max(zk(k) for k in present), zk(AMP)
        out = super().window(S, lock_ok)
        out.update(z=z, z_amp=za)
        return out


def hw_run(r, regs):
    """As compare_detector.hw_run (skip to START, no settle), with the z statistic."""
    first = int(np.searchsorted(r["time"], START))
    res, ends = run_recording(r["I"][first:].astype(np.int64), ZDetector(regs, settle=0))
    return res, r["time"][first + np.array(ends)] + 1e-3


def frozen_thresholds(clean):
    h3, h7, limit, suspect = thresholds(clean, power=False)
    return dict(h3=float(h3), h7=float(h7), suspect=float(suspect), limit=float(limit),
                hp=float(h3))


def lag1(x):
    x = np.asarray(x, float)
    if len(x) < 3 or x.std() == 0:
        return 0.0
    return float(np.corrcoef(x[:-1], x[1:])[0, 1])


def one_run(r, mode, th, cfg, t0, fa_span):
    regs = Registers(mode=mode, power_trigger=cfg["power_trigger"], **th)
    res, t = hw_run(r, regs)
    t = np.asarray(t)
    run = np.array([x["phase"] == "run" for x in res])
    valid = np.array([x["valid"] for x in res])
    shape = np.array([x["alarm_shape"] for x in res])
    power = np.array([x["alarm_power"] for x in res])
    alarm = shape | (cfg["use_power"] & power)
    raw = np.array([x["exceed_shape"] or x["slow"] or (cfg["use_power"] and x["exceed_amp"])
                    for x in res])
    seven = np.array([x["mode7"] for x in res])
    out = dict(windows=int(len(res)), run_windows=int(run.sum()),
               invalid_run_windows=int((run & ~valid).sum()),
               seven_share=float(seven[run].mean()) if run.any() else None,
               active_taps=float(np.where(seven[run], 7, 3).mean()) if run.any() else None)
    if fa_span is not None:
        keep = run & valid & (t > fa_span[0]) & (t <= fa_span[1])
        rising = alarm & ~np.r_[False, alarm[:-1]]
        z = np.array([res[i]["z"] for i in np.flatnonzero(keep)], float)
        out.update(fa_windows=int(keep.sum()), fa_raw=int(raw[keep].sum()),
                   fa_events=int((rising & run & (t > fa_span[0]) & (t <= fa_span[1])).sum()),
                   fa_declared=int((alarm & keep).sum()), fa_raw_lag1=lag1(raw[keep]),
                   fa_z_lag1=lag1(z), fa_z=[round(float(x), 3) for x in z],
                   fa_by_test={k: int((np.array([x[f] for x in res]) & keep).sum())
                               for k, f in (("z_test", "exceed_shape"), ("cusum", "slow"),
                                            ("power", "exceed_amp"))})
    if t0 is not None:
        hit = np.flatnonzero(alarm & (t > t0))
        first = int(hit[0]) if len(hit) else None
        cause = None
        if first is not None:
            cause = ("cusum" if res[first]["slow"] else "shape") if shape[first] else "power"
        after = t > t0
        out.update(latency=None if first is None else float(t[first] - t0),
                   first_alarm_t=None if first is None else float(t[first]),
                   cause=cause, alarm_share_after=float(alarm[after].mean()) if after.any() else None,
                   seven_share_after=float(seven[after & run].mean()) if (after & run).any() else None,
                   seven_share_before=float(seven[run & (t <= t0)].mean())
                   if (run & (t <= t0)).any() else None,
                   end_t=float(t[-1]))
    return out


def summarize(per, t0):
    s = dict(n=len(per), seven_share=float(np.mean([p["seven_share"] for p in per.values()])),
             active_taps=float(np.mean([p["active_taps"] for p in per.values()])))
    if "fa_windows" in next(iter(per.values())):
        n = sum(p["fa_windows"] for p in per.values())
        k = sum(p["fa_raw"] for p in per.values())
        # effective count from the lag-1 correlation of the tested statistic itself
        rho = max(float(np.mean([p["fa_z_lag1"] for p in per.values()])), 0.0)
        n_eff = n * (1 - rho) / (1 + rho) if rho > 0 else n
        k_eff = k * n_eff / n if n else 0
        lo, hi = interval(k, n)
        lo_e, hi_e = interval(int(round(k_eff)), max(int(round(n_eff)), 1))
        events = sum(p["fa_events"] for p in per.values())
        s["fa_by_test"] = {k: sum(p["fa_by_test"][k] for p in per.values())
                           for k in ("z_test", "cusum", "power")}
        s.update(fa_windows=n, fa_raw=k, fa_rate=k / n if n else None, fa_ci=[lo, hi],
                 fa_lag1=rho, fa_n_eff=n_eff, fa_ci_eff=[lo_e, hi_e], fa_events=events,
                 fa_events_per_sat_hour=events / (n / 3600) if n else None)
    if t0 is not None:
        lat = [p["latency"] for p in per.values() if p["latency"] is not None]
        dl = [x for x in lat if x <= DEADLINE]
        s.update(detected=len(lat), detected_deadline=len(dl),
                 latency_median=float(np.median(lat)) if lat else None,
                 latency_min=float(min(lat)) if lat else None,
                 latency_max=float(max(lat)) if lat else None)
    return s


def dependence(clean, span=HELD_OUT):
    """How independent are the held-out clean windows? Continuous metrics, not the rare
    exceedance flags: lag-1 autocorrelation within a satellite, and the mean pairwise
    correlation between satellites over the same seconds (one receiver, one antenna,
    one sky, so common-mode effects show up here)."""
    series = {}
    for prn, r in clean.items():
        t, S = window_sums(r["I"], r["time"])
        m = window_metrics(S)
        keep = (t > span[0]) & (t <= span[1])
        series[prn] = {n: (np.round(t[keep]).astype(int), m[n][keep]) for n in ("dEL", "rEL", "amp")}
    out = {}
    for n in ("dEL", "rEL", "amp"):
        lags = [lag1(series[p][n][1]) for p in series]
        cross = []
        prns = sorted(series)
        for i, a in enumerate(prns):
            for b in prns[i + 1:]:
                ta, xa = series[a][n]
                tb, xb = series[b][n]
                common, ia, ib = np.intersect1d(ta, tb, return_indices=True)
                if len(common) > 10:
                    cross.append(float(np.corrcoef(xa[ia], xb[ib])[0, 1]))
        out[n] = dict(lag1_mean=float(np.mean(lags)), lag1_max=float(np.max(lags)),
                      cross_sat_mean=float(np.mean(cross)), cross_sat_max=float(np.max(cross)))
    return out


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


SOURCES = ("benchmark_modes.py", "compare_detector.py", "evaluate_adaptive.py",
           "evaluate_detector.py", "adaptive.py", "detector.py", "hw_detector.py", "tracking.py")


def provenance(files, sources=SOURCES):
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                          text=True).stdout.strip()
    return dict(generated_on_commit=head,
                sources={n: sha256(ROOT / "python" / n) for n in sources},
                inputs={p.name: dict(bytes=p.stat().st_size, sha256=sha256(p)) for p in files})


def main():
    clean = load_runs("clean300")
    th = frozen_thresholds(clean)
    print("frozen thresholds:", {k: round(v, 3) for k, v in th.items()}, flush=True)

    data = {"clean_held": (clean, None, HELD_OUT)}
    onsets = {}
    for name, t0 in ONSETS.items():
        runs = load_runs(name)
        est, firsts = onset(clean, runs)
        onsets[name] = dict(used=t0, recomputed_median=est, per_satellite=dict(
            zip([int(p) for p in runs], [int(f) for f in firsts])) if len(firsts) == len(runs)
            else [int(f) for f in firsts])
        data[name] = (runs, t0, (32 + START, t0 - 5))
    for name in SCENARIOS:
        runs = load_injected(name)
        if runs:
            data[f"inj_{name}"] = (runs, INJ_ONSET, (32 + START, INJ_ONSET - 5))

    results = {}
    for cfg_name, cfg in CONFIGS.items():
        for name, (runs, t0, fa_span) in data.items():
            for mode in MODES:
                per = {int(prn): one_run(r, mode, th, cfg, t0, fa_span) for prn, r in runs.items()}
                results.setdefault(cfg_name, {}).setdefault(name, {})[mode] = dict(
                    summary=summarize(per, t0), per_satellite=per)
            print(f"done {cfg_name} {name}", flush=True)

    files = sorted({p for pat in ("val_clean300_hw_prn*.npz", "val_ds2_hw_prn*.npz",
                                  "val_ds3_hw_prn*.npz", "inj_*.npz")
                    for p in (ROOT / "data").glob(pat)})
    OUT.mkdir(parents=True, exist_ok=True)
    doc = dict(kind="SIMULATION (fixed-point model HwDetector, bit-exact with the RTL)",
               thresholds=th, calibration_span=CALIBRATE, held_out_span=HELD_OUT,
               onsets=onsets, injected_onset=INJ_ONSET, deadline_s=DEADLINE,
               detector=dict(win=1000, learn=32, scan=10, dwell=5, persist=2, p_min=1,
                             start_s=START),
               dependence=dependence(clean), provenance=provenance(files), results=results)
    (OUT / "modes.json").write_text(json.dumps(doc, indent=1))
    (OUT / "modes.md").write_text(tables(doc))
    print(tables(doc))


def pct(x):
    return "-" if x is None else f"{100 * x:.0f} %"


def tables(doc):
    lines = ["# Stage 7 mode comparison (SIMULATION: fixed-point model, not hardware)", "",
             "Generated by `python python/benchmark_modes.py`; source data `modes.json`.",
             "Thresholds frozen from clean300 0-150 s: " + ", ".join(
                 f"{k} {v:.3f}" for k, v in doc["thresholds"].items()) + ".", ""]
    for cfg, by_data in doc["results"].items():
        lines += [f"## {cfg}", "",
                  "### Detection (satellites with a declared alarm after onset)", "",
                  "| data | onset s | " + " | ".join(
                      f"{m}: detected (<= 60 s) / median latency s / 7-tap" for m in MODES) + " |",
                  "|---|---|" + "---|" * len(MODES)]
        for name, by_mode in by_data.items():
            if name == "clean_held":
                continue
            t0 = doc["onsets"][name]["used"] if name in doc["onsets"] else doc["injected_onset"]
            cells = []
            for m in MODES:
                s = by_mode[m]["summary"]
                lat = "-" if s["latency_median"] is None else f"{s['latency_median']:.0f}"
                cells.append(f"{s['detected']}/{s['n']} ({s['detected_deadline']}) / {lat} / "
                             f"{pct(s['seven_share'])}")
            lines.append(f"| {name} | {t0:.0f} | " + " | ".join(cells) + " |")
        lines += ["", "### False alarms, clean300 150-300 s (held out)", "",
                  "| mode | raw windows | windows exceeding: z-test / CUSUM / power | raw rate [95 % CI] | "
                  "lag-1 r of z | CI with effective n | alarm events | per satellite-hour | 7-tap share | "
                  "active tap ops per sample |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for m in MODES:
            s = by_data["clean_held"][m]["summary"]
            lines.append(
                f"| {m} | {s['fa_raw']}/{s['fa_windows']} | {s['fa_by_test']['z_test']} / "
                f"{s['fa_by_test']['cusum']} / {s['fa_by_test']['power']} | {s['fa_rate']:.4f} "
                f"[{s['fa_ci'][0]:.4f}-{s['fa_ci'][1]:.4f}] | {s['fa_lag1']:.2f} | "
                f"[{s['fa_ci_eff'][0]:.4f}-{s['fa_ci_eff'][1]:.4f}] (n_eff {s['fa_n_eff']:.0f}) | "
                f"{s['fa_events']} | {s['fa_events_per_sat_hour']:.1f} | "
                f"{pct(s['seven_share'])} | {s['active_taps']:.2f} |")
        lines.append("")
    lines += ["## Dependence between held-out clean windows (float metrics, 1 s windows)", "",
              "| metric | lag-1 r mean | lag-1 r max | cross-satellite r mean | max |",
              "|---|---|---|---|---|"]
    for n, d in doc["dependence"].items():
        lines.append(f"| {n} | {d['lag1_mean']:.2f} | {d['lag1_max']:.2f} | "
                     f"{d['cross_sat_mean']:.2f} | {d['cross_sat_max']:.2f} |")
    lines += ["", "Reading notes:",
              "- Medians are over 10-11 satellites (4 for injected attacks): one satellite "
              "moves a median by tens of seconds.",
              "- Adaptive windows drift a few ms against always-3/7 (each 3->7 switch skips one "
              "dump), so a CUSUM sitting at its limit can cross a window earlier or later. "
              "Single-satellite latency differences on the CUSUM path (e.g. ds2 PRN 10) are "
              "this effect, not a mode advantage.",
              "- Adaptive's outer-tap references update only in 7-tap windows, so it learns less of "
              "a slow drift before an alarm (ds3 PRN 30: 6 s vs 65 s for always-7) and also gains "
              "an extra clean exceedance. This is reference staleness, not extra sensitivity.",
              "- Raw counts the windows where any counted test exceeds (power only in shape+power); "
              "a window can exceed more than one test.",
              "- 'Active tap ops per sample' counts enabled taps chosen by the model (3 or 7). "
              "It is not switching activity and not power: see switching_activity.md.",
              "- ds2/ds3 onsets are estimates (1 dB prompt-power change against clean300).", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
