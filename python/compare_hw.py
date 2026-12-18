"""Report how far the FPGA datapath's tracking and spoofing metrics are from float.

Reads validate_hw.py's results and compares every mode with "float", satellite by
satellite. Differences are judged against each metric's own 1 s noise (its spread
during the clean baseline), because what matters for detection is whether a change
the float detector would see still stands out from the noise in hardware.

Nothing here sets or tests a detection threshold.

    python python/compare_hw.py
Output: printed tables, plots/hw_validation_<recording>.png
"""
from glob import glob

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from sqm import PAIRS, metrics
from tracking import P, SETTLE, TAP_NAMES, lock_checks

RECORDINGS = ("clean300", "ds2", "ds3")
MODES = ("float", "float2bit", "hw", "hw_d0", "hw_nopre")
BASELINE = (10, 70)  # s: clean in all three (see sqm.BASELINE)
KEYS = [("delta", n) for n in range(3)] + [("ratio", n) for n in range(3)] + [("power", None)]


def label(key, n):
    return key if n is None else f"{key} {list(PAIRS)[n]}"


def load(name, mode, prn):
    with np.load(f"data/val_{name}_{mode}_prn{prn:02d}.npz") as f:
        return {k: f[k] for k in f.files}


def series(m, key, n):
    return m[key] if n is None else m[key][:, n]


def peak_shape(r, span):
    """Average correlation triangle: bit-corrected I of each tap / I of Prompt."""
    from sqm import bit_signs
    first, sign = bit_signs(r["I"][:, P].astype(float))
    rows = np.arange(first, first + len(sign))
    keep = (r["time"][rows] >= span[0]) & (r["time"][rows] <= span[1])
    taps = (r["I"][rows][keep] * sign[keep, None]).mean(axis=0)
    return taps / taps[P]


def window_lock(r, seconds=10):
    """Fraction of 10 s windows (after settling) where most power stays in I."""
    i, q = r["I"][SETTLE:, P].astype(float), r["Q"][SETTLE:, P].astype(float)
    w = seconds * 1000
    count = len(i) // w
    i, q = i[:count * w].reshape(count, w), q[:count * w].reshape(count, w)
    lock = ((i ** 2 - q ** 2).sum(1) / (i ** 2 + q ** 2).sum(1))
    return (lock > 0.5).mean(), lock.min()


def compare(name, prns, modes):
    ref = {prn: load(name, "float", prn) for prn in prns}
    ref_m = {prn: metrics(r) for prn, r in ref.items()}
    print(f"\n=== {name}: {len(prns)} satellites, {ref[prns[0]]['time'][-1]:.0f} s ===")
    print("mode       PRN | C/N0  dC/N0 | lock 10s-win (min) | code vs float (chips) | "
          "Doppler vs float | peak shape vs float (max |diff|)")
    out = {}
    for mode in modes:
        for prn in prns:
            r = ref[prn] if mode == "float" else load(name, mode, prn)
            n = min(len(r["time"]), len(ref[prn]["time"]))
            # same periods: boundaries may differ by a sample when code rates differ slightly
            assert np.abs(r["time"][:n] - ref[prn]["time"][:n]).max() <= 2 / 2.048e6
            checks, base_checks = lock_checks(r), lock_checks(ref[prn])
            share, worst = window_lock(r)
            code = r["code_shift"][SETTLE:n] - ref[prn]["code_shift"][SETTLE:n]
            dop = r["doppler"][SETTLE:n] - ref[prn]["doppler"][SETTLE:n]
            shape = peak_shape(r, BASELINE)
            shape_diff = np.abs(shape - peak_shape(ref[prn], BASELINE)).max()
            extra = f" sum max {int(r['peak_sum'])}" if "peak_sum" in r else ""
            print(f"{mode:9s} {prn:4d} | {checks['cn0']:5.1f} {checks['cn0'] - base_checks['cn0']:+5.2f} "
                  f"| {share:5.0%} ({worst:5.2f})      | mean {code.mean():+.4f} rms {code.std():.4f} "
                  f"| rms {dop.std():5.2f} Hz | {shape_diff:.4f}{extra}")
            out[mode, prn] = r, metrics(r)
    return ref_m, out


def metric_table(name, prns, modes, ref_m, out):
    """Per metric: noise (baseline spread) and how far each mode's trace is from float's."""
    print(f"\n{name}: 1 s metrics. 'noise' = baseline spread; 'diff' = rms of (mode - float)"
          f" after removing each one's own baseline mean, over the whole run, in units of"
          f" float's noise; 'corr' = correlation of the two traces.")
    print("metric        | " + " | ".join(f"{m:^31s}" for m in modes))
    print("              | " + " | ".join("noise ratio  diff/noise  corr  " for _ in modes))
    rows = {}
    for key, k in KEYS:
        cells = []
        for mode in modes:
            noise_ratio, diffs, corrs = [], [], []
            for prn in prns:
                a, b = ref_m[prn], out[mode, prn][1]
                n = min(len(a["time"]), len(b["time"]))
                base = (a["time"][:n] >= BASELINE[0]) & (a["time"][:n] <= BASELINE[1])
                fa, fb = series(a, key, k)[:n], series(b, key, k)[:n]
                fa, fb = fa - fa[base].mean(), fb - fb[base].mean()
                noise = fa[base].std()
                noise_ratio.append(fb[base].std() / noise)
                diffs.append(np.sqrt(np.mean((fb - fa) ** 2)) / noise)
                corrs.append(np.corrcoef(fa, fb)[0, 1])
            rows[key, k, mode] = noise_ratio, diffs, corrs
            cells.append(f"{np.median(noise_ratio):5.2f}  {np.median(diffs):6.2f} "
                         f"(max {max(diffs):5.2f}) {np.median(corrs):5.3f}")
        print(f"{label(key, k):13s} | " + " | ".join(cells))
    return rows


def plot(name, prns, ref_m, out, mode="hw"):
    """Every satellite's change from baseline, float (blue) against hardware (orange)."""
    fig, axes = plt.subplots(len(KEYS), 1, figsize=(10, 15), sharex=True, layout="constrained")
    for ax, (key, k) in zip(axes, KEYS):
        ax.axvspan(*BASELINE, color="#ececea", lw=0)
        for prn in prns:
            for m, color in ((ref_m[prn], "#257de0"), (out[mode, prn][1], "#f47230")):
                base = (m["time"] >= BASELINE[0]) & (m["time"] <= BASELINE[1])
                y = series(m, key, k)
                ax.plot(m["time"], y - y[base].mean(), color=color, lw=0.8, alpha=0.6)
        ax.set_ylabel(label(key, k) + (" (dB)" if k is None else ""))
        ax.grid(color="#e4e4e0", lw=0.6)
        ax.spines[["top", "right"]].set_visible(False)
    axes[0].set_title(f"{name}: change from clean baseline (gray), every satellite. "
                      f"Blue = float tracker, orange = FPGA datapath model", loc="left")
    axes[-1].set_xlabel("Time (s)")
    fig.savefig(f"plots/hw_validation_{name}.png", dpi=110)
    plt.close(fig)


def main():
    for name in RECORDINGS:
        files = glob(f"data/val_{name}_float_prn*.npz")
        if not files:
            continue
        prns = sorted(int(f[-6:-4]) for f in files)
        modes = [m for m in MODES if glob(f"data/val_{name}_{m}_prn*.npz")]
        ref_m, out = compare(name, prns, modes)
        metric_table(name, prns, [m for m in modes if m != "float"], ref_m, out)
        shapes = {mode: np.mean([peak_shape(out[mode, prn][0], BASELINE) for prn in prns], 0)
                  for mode in modes}
        print(f"\n{name}: average peak shape, taps " + " ".join(f"{t:>6s}" for t in TAP_NAMES))
        for mode, s in shapes.items():
            print(f"  {mode:9s}" + " " * 22 + " ".join(f"{v:6.3f}" for v in s))
        plot(name, prns, ref_m, out)


if __name__ == "__main__":
    main()
