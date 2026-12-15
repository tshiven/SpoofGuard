"""Signal quality metrics: is the correlation peak still the right shape?

    delta = (I_early - I_late) / (2 I_prompt)    0 when the peak is symmetric
    ratio = (I_early + I_late) / (2 I_prompt)    how wide the peak is

Both are measured for three tap pairs: EM-LM (0.25 chip), E-L (0.5), VE-VL (1).
A second signal (spoofed or reflected) bends the peak and moves these numbers.
Look at delta and ratio together. The DLL re-centres on the combined peak, which
keeps the E-L delta near 0 whatever happens. If the second signal is in phase and
within about half a chip, the combined peak is symmetric and every delta stays near
0: only the ratios show it (test_close_copy_hides_from_delta).

Run from the repo root after tracking.py (uses every recording tracked so far):
    python python/sqm.py
Output: data/sqm_<recording>_prnNN.npz and plots/sqm_*.png
"""
from glob import glob

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from tracking import P, SETTLE, TAP_NAMES

PAIRS = {"EM-LM": ("EM", "LM"), "E-L": ("E", "L"), "VE-VL": ("VE", "VL")}
WINDOW = 1000  # ms averaged into one point
BIT = 20       # ms

# Where each recording is known to be clean (s). This is each satellite's own
# baseline. The TEXBAT paper (Humphreys et al., 2012) puts the ds2 takeover at
# about 80 s and says no scenario is spoofed for "the first 100 seconds or so",
# so stop well before both. Chosen from the paper, not from our results.
BASELINE = {"clean": (1, 10), "ds2": (10, 70), "ds3": (10, 70)}


def bit_signs(prompt):
    """Return (first ms of a whole bit, sign of the bit each ms belongs to).

    One ms can have the wrong sign because of noise, so add up all 20 ms of a bit
    and use that sign for the whole bit.
    """
    sign = np.sign(prompt[SETTLE:])
    flips = np.flatnonzero(sign[1:] != sign[:-1]) + 1 + SETTLE
    first = np.bincount(flips % BIT, minlength=BIT).argmax()
    bits = prompt[first:first + (len(prompt) - first) // BIT * BIT].reshape(-1, BIT)
    return first, np.repeat(np.where(bits.sum(axis=1) < 0, -1, 1), BIT)


def metrics(r, window=WINDOW):
    """Return {time, power, delta: [window, pair], ratio: [window, pair]}.

    Undo the bit flips, average each tap over the window, and only then divide.
    Dividing first would blow up whenever noise brings one Prompt close to zero.
    """
    first, sign = bit_signs(r["I"][:, P].astype(float))
    count = len(sign) // window
    rows = slice(first, first + count * window)
    i = r["I"][rows].astype(float)
    q = r["Q"][rows].astype(float)
    taps = (i * sign[:count * window, None]).reshape(count, window, -1).mean(axis=1)
    early = taps[:, [TAP_NAMES.index(e) for e, _ in PAIRS.values()]]
    late = taps[:, [TAP_NAMES.index(l) for _, l in PAIRS.values()]]
    prompt = 2 * taps[:, [P]]
    power = (i[:, P] ** 2 + q[:, P] ** 2).reshape(count, window).mean(axis=1)
    return dict(time=r["time"][rows].reshape(count, window).mean(axis=1),
                power=10 * np.log10(power), delta=(early - late) / prompt,
                ratio=(early + late) / prompt)


def baseline(m, span):
    """Mean and spread of each metric while the recording is known to be clean."""
    clean = (m["time"] >= span[0]) & (m["time"] <= span[1])
    return {key: (m[key][clean].mean(axis=0), m[key][clean].std(axis=0))
            for key in ("delta", "ratio", "power")}


def plot_metrics(data, prns, out):
    """One column per recording. Each line is one satellite minus its baseline."""
    names = list(data)
    rows = [(key, n) for key in ("delta", "ratio") for n in range(len(PAIRS))] + [("power", None)]
    fig, axes = plt.subplots(len(rows), len(names), figsize=(4.5 * len(names) + 1, 13),
                             sharex="col", sharey="row", squeeze=False, layout="constrained")
    for column, name in zip(axes.T, names):
        for ax, (key, n) in zip(column, rows):
            ax.axvspan(*BASELINE[name], color="#ececea", lw=0)
            for prn in prns:
                if prn not in data[name]:
                    continue
                m, base = data[name][prn]
                change = m[key] - base[key][0]
                ax.plot(m["time"], change if n is None else change[:, n],
                        color="#257de0", lw=1, alpha=1 if len(prns) == 1 else 0.5)
            ax.grid(color="#e4e4e0", lw=0.6)
            ax.spines[["top", "right"]].set_visible(False)
        column[0].set_title(f"{name} (gray = clean baseline)", loc="left")
        column[-1].set_xlabel("Time (s)")
    for ax, (key, n) in zip(axes[:, 0], rows):
        ax.set_ylabel("Prompt power\n(dB)" if n is None else f"{key}\n{list(PAIRS)[n]}")
    who = f"PRN {prns[0]}" if len(prns) == 1 else f"all satellites ({len(prns)} lines)"
    fig.suptitle(f"Change from each satellite's own clean baseline, {who}", x=0.01, ha="left")
    fig.savefig(out, dpi=110)
    plt.close(fig)


def main():
    data = {}
    for name, span in BASELINE.items():
        for path in sorted(glob(f"data/tracking_{name}_prn*.npz")):
            with np.load(path) as r:
                prn, m = int(r["prn"]), metrics(r)
            base = baseline(m, span)
            data.setdefault(name, {})[prn] = m, base
            np.savez(f"data/sqm_{name}_prn{prn:02d}.npz", prn=prn, pairs=list(PAIRS), **m,
                     **{f"{key}_baseline_{stat}": value for key, pair in base.items()
                        for stat, value in zip(("mean", "std"), pair)})
    print("Clean baseline, mean +/- spread of the 1 s points")
    print("recording PRN |  " + "   ".join(f"delta {p:5s}    " for p in PAIRS)
          + "|  " + "   ".join(f"ratio {p:5s}   " for p in PAIRS))
    for name in data:
        for prn, (_, base) in data[name].items():
            cells = ["   ".join(f"{a:+.3f} +/- {b:.3f}" for a, b in zip(*base[key]))
                     for key in ("delta", "ratio")]
            print(f"{name:>9} {prn:3d} |  {cells[0]}  |  {cells[1]}")
    everyone = sorted({prn for satellites in data.values() for prn in satellites})
    plot_metrics(data, everyone, "plots/sqm_all.png")
    for prn in everyone:
        plot_metrics(data, [prn], f"plots/sqm_prn{prn:02d}.png")
    print("saved data/sqm_*.npz and plots/sqm_*.png")


if __name__ == "__main__":
    main()
