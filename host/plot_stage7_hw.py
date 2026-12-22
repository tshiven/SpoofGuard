"""Stage 7 timeline: what the FPGA did in adaptive mode vs the committed model prediction.

    python host/plot_stage7_hw.py [raw.json.gz] [hw_cases.json] [out.png]

Reads the raw board data saved by hw_detect.py --stage7 and the prediction in
results/stage7/hw_cases.json. Panels share one time axis (end of each 1 s window):
  1. taps the correlator used per window (FPGA bars, model dots)
  2. the shape and power test statistics against their programmed limits (MODEL ONLY:
     the FPGA reports decisions, not z values)
  3. CUSUM U and D (FPGA lines, model dots)
  4. alarm decisions (FPGA bars, model dots)
"""
import gzip
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import protocol as P  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
BLUE, ORANGE, GREY, TEXT, TEXT2 = "#257de0", "#f47230", "#d9d9d9", "#191919", "#666666"


def main():
    raw_p = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "fpga/hw_results/stage7_adaptive_raw.json.gz"
    cases_p = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "results/stage7/hw_cases.json"
    out_p = Path(sys.argv[3]) if len(sys.argv) > 3 else ROOT / "plots/stage7/hw_vs_model_timeline.png"
    raw = json.load(gzip.open(raw_p, "rt"))
    doc = json.loads(cases_p.read_text())
    c = raw["case"]
    case = next(x for x in doc["cases"] if x["rec"] == c["rec"] and x["prn"] == c["prn"]
                and x["start_ms"] == c["start_ms"] and x["accepted"])
    trace, th = case["trace"], doc["thresholds"]
    hw = [P.Detect(*d) for d in raw["detects"]]
    n = min(len(hw), len(trace))
    t = [trace[w]["t_end"] for w in range(n)]
    run0 = next(w for w in range(n) if trace[w]["phase"] == "run")

    plt.rcParams.update({"font.size": 9, "axes.edgecolor": GREY, "axes.labelcolor": TEXT2,
                         "xtick.color": TEXT2, "ytick.color": TEXT2, "axes.spines.top": False,
                         "axes.spines.right": False})
    fig, ax = plt.subplots(4, 1, figsize=(11, 9), sharex=True,
                           gridspec_kw=dict(height_ratios=[1, 1.4, 1.2, 0.8], hspace=0.35))
    for a in ax:
        a.axvspan(t[0] - 1, t[run0 - 1], color="#f3f3f3", zorder=0, lw=0)
        a.axvline(case["onset_s"], color=TEXT2, lw=1, ls="--", zorder=1)
        a.grid(axis="y", color="#eeeeee", lw=0.8)
    ax[0].text(t[0], 9.6, "settle + learning (calibration, 7 taps)", color=TEXT2, fontsize=8, va="bottom")
    ax[3].text(case["onset_s"] - 0.4, 1.5, f"spoofing onset for PRN {c['prn']} ({case['onset_s']:.0f} s)",
               color=TEXT2, fontsize=8, va="bottom", ha="right")

    # 1. taps per window
    ax[0].bar(t, [7 if hw[w].window_mode7 else 3 for w in range(n)], width=0.8, color=BLUE,
              label="FPGA (measured)", zorder=2)
    ax[0].plot(t, [7 if trace[w]["mode7"] else 3 for w in range(n)], "o", ms=4, color=ORANGE,
               label="model prediction", zorder=3)
    for w in range(run0, n):
        why = trace[w]["why"]
        if why in ("scan", "trigger") and (w == run0 or not trace[w - 1]["mode7"] or why == "scan"):
            ax[0].annotate(why, (t[w], 7), xytext=(0, 5), textcoords="offset points", ha="center",
                           va="bottom", rotation=90, fontsize=7, color=TEXT)
    ax[0].set_yticks([3, 7]); ax[0].set_ylim(0, 11); ax[0].set_ylabel("taps used")
    ax[0].legend(loc="lower left", frameon=False, ncol=2, fontsize=8)

    # 2. test statistics (model only)
    tr_run = range(run0, n)
    zs = [trace[w]["z"] for w in tr_run]
    za = [trace[w]["z_amp"] for w in tr_run]
    tt = [t[w] for w in tr_run]
    ax[1].plot(tt, zs, "-o", ms=3, lw=2, color=BLUE, label="shape |z| (model)")
    ax[1].plot(tt, za, "-o", ms=3, lw=2, color=ORANGE, label="power |z| (model)")
    for v in (th["h7"], th["h3"], th["suspect"]):
        ax[1].axhline(v, color=TEXT2, lw=0.8, ls=":")
    ax[1].text(t[0], th["h7"], f" alarm limits {th['h3']:.2f} (3 taps, power) / {th['h7']:.2f} (7 taps)",
               fontsize=7, color=TEXT2, va="bottom")
    ax[1].text(t[0], th["suspect"], f" suspicion {th['suspect']:.2f}", fontsize=7, color=TEXT2, va="top")
    ax[1].set_yscale("log"); ax[1].set_ylabel("|z| (model only)")
    ax[1].legend(loc="lower left", frameon=False, fontsize=8)

    # 3. CUSUM
    ax[2].plot(t, [d.cusum_u for d in hw[:n]], lw=2, color=BLUE, label="CUSUM U, D (FPGA)")
    ax[2].plot(t, [d.cusum_d for d in hw[:n]], lw=2, color=BLUE, ls="--")
    ax[2].plot(t, [trace[w]["U"] for w in range(n)], "o", ms=3.5, color=ORANGE, label="model")
    ax[2].plot(t, [trace[w]["D"] for w in range(n)], "o", ms=3.5, color=ORANGE)
    ax[2].set_ylabel("CUSUM (Q8.8 units)")
    ax[2].text(t[-1], hw[n - 1].cusum_d, " D", color=TEXT, fontsize=8, va="center")
    ax[2].legend(loc="upper left", frameon=False, fontsize=8)

    # 4. alarms
    ax[3].bar(t, [0.8 if hw[w].alarm_shape else 0 for w in range(n)], bottom=1.1, width=0.8, color=BLUE,
              label="FPGA alarm", zorder=2)
    ax[3].bar(t, [0.8 if hw[w].alarm_power else 0 for w in range(n)], bottom=0.1, width=0.8, color=BLUE, zorder=2)
    for w in range(n):
        for row, k in ((1, "alarm_shape"), (0, "alarm_power")):
            if trace[w][k]:
                ax[3].plot(t[w], row + 0.5, "o", ms=4, color=ORANGE, zorder=3,
                           label="model alarm" if (w, row) == (49, 0) else None)
    ax[3].set_yticks([0.5, 1.5]); ax[3].set_yticklabels(["power", "shape"]); ax[3].set_ylim(0, 2.2)
    ax[3].legend(loc="upper left", frameon=False, fontsize=8, ncol=2)
    ax[3].set_xlabel("time in the ds3 recording, end of each 1 s detector window (s)")

    fig.suptitle(f"SpoofGuard on the Tang Primer 25K, adaptive taps: TEXBAT {c['rec']} PRN {c['prn']}, "
                 f"{c['start_ms'] / 1000:.0f}-{t[-1]:.0f} s, {c['periods']} periods (hardware vs model)",
                 color=TEXT, fontsize=11, x=0.06, ha="left")
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=150, bbox_inches="tight", facecolor="white")
    print(out_p)


if __name__ == "__main__":
    main()
