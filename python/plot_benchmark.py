"""Stage 7 figures from the saved results (no model runs here).

Reads results/stage7/modes.json (benchmark_modes.py), hw_cases.json (hw_segments.py) and
switching_activity.json (switching_activity.py) if present; writes plots/stage7/*.png.
Each figure says in its title what kind of evidence it is.

    python python/plot_benchmark.py
"""
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RES, OUT = ROOT / "results" / "stage7", ROOT / "plots" / "stage7"
MODES = ("always3", "always7", "adaptive")
LABEL = {"always3": "always 3-tap", "always7": "always 7-tap", "adaptive": "adaptive 3/7"}
COLOR = {"always3": "#257de0", "always7": "#f47230", "adaptive": "#00b894"}   # fixed by mode
INK, INK2, GRID, NEUTRAL = "#191919", "#666666", "#e6e6e6", "#b3b3b3"
DATA = ("ds2", "ds3", "inj_off025", "inj_off05", "inj_off10", "inj_off15", "inj_drag")
NAMES = {"ds2": "TEXBAT ds2", "ds3": "TEXBAT ds3", "inj_off025": "inj. 0.25 chip",
         "inj_off05": "inj. 0.5 chip", "inj_off10": "inj. 1.0 chip", "inj_off15": "inj. 1.5 chip",
         "inj_drag": "inj. drag"}

plt.rcParams.update({"font.size": 10, "axes.edgecolor": NEUTRAL, "axes.labelcolor": INK2,
                     "xtick.color": INK2, "ytick.color": INK2, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.grid": True, "grid.color": GRID,
                     "grid.linewidth": 0.8, "axes.axisbelow": True, "text.color": INK,
                     "legend.frameon": False, "savefig.dpi": 160, "figure.facecolor": "white"})


def title(fig, text, kind):
    """Title and evidence line at fixed inches from the top; returns the top for tight_layout."""
    h = fig.get_figheight()
    fig.text(0.01, 1 - 0.22 / h, text, ha="left", va="top", fontsize=12, color=INK)
    fig.text(0.01, 1 - 0.50 / h, kind, ha="left", va="top", fontsize=8.5, color=INK2)
    return 1 - (0.95 + 0.14 * kind.count("\n")) / h


def latency_figure(doc):
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.6), sharey=True)
    for ax, cfg in zip(axes, ("shape", "shape+power")):
        res = doc["results"][cfg]
        top = 80
        for i, name in enumerate(DATA):
            for j, m in enumerate(MODES):
                per = res[name][m]["per_satellite"]
                x = i + (j - 1) * 0.25
                lat = [p["latency"] for p in per.values() if p["latency"] is not None]
                miss = sum(p["latency"] is None for p in per.values())
                jit = np.linspace(-0.06, 0.06, max(len(lat), 1))[:len(lat)]
                ax.scatter(x + jit, lat, s=16, color=COLOR[m], edgecolor="white", linewidth=0.6,
                           zorder=3)
                if lat:
                    ax.plot([x - 0.1, x + 0.1], [np.median(lat)] * 2, color=INK, lw=2, zorder=4)
                if miss:
                    ax.scatter([x], [top], marker="x", s=36, color=COLOR[m], zorder=3)
                    ax.annotate(f"{miss} missed", (x, top), xytext=(0, 6), textcoords="offset points",
                                ha="center", fontsize=7.5, color=INK2)
        ax.set_xticks(range(len(DATA)), [NAMES[d] for d in DATA], rotation=30, ha="right")
        ax.set_title("shape metrics only" if cfg == "shape" else "shape + power flag",
                     loc="left", fontsize=10, color=INK)
        ax.set_ylim(-3, top + 10)
        ax.axhline(60, color=NEUTRAL, lw=1, ls="--")
        ax.text(len(DATA) - 0.5, 61, "60 s deadline", ha="right", va="bottom", fontsize=8, color=INK2)
    axes[0].set_ylabel("latency after onset (s)")
    handles = [plt.Line2D([], [], marker="o", ls="", color=COLOR[m], label=LABEL[m]) for m in MODES]
    handles.append(plt.Line2D([], [], color=INK, lw=2, label="median"))
    fig.legend(handles=handles, loc="upper right", ncol=4, fontsize=9, bbox_to_anchor=(0.99, 0.80))
    top = title(fig, "Detection latency per satellite",
          "SIMULATION: fixed-point model (bit-exact with the RTL); one dot per satellite; "
          "ds2/ds3 onsets estimated (110 s, 116 s); injected onset 70 s")
    fig.tight_layout(rect=(0, 0, 1, top - 0.04))
    fig.savefig(OUT / "latency_by_mode.png")
    plt.close(fig)


def tradeoff_figure(doc):
    res = doc["results"]["shape+power"]
    fig, ax = plt.subplots(figsize=(9, 4.6))
    for m in MODES:
        taps = res["clean_held"][m]["summary"]["active_taps"]
        det = sum(res[d][m]["summary"]["detected_deadline"] for d in DATA)
        tot = sum(res[d][m]["summary"]["n"] for d in DATA)
        lat = [p["latency"] for d in DATA for p in res[d][m]["per_satellite"].values()
               if p["latency"] is not None]
        ax.scatter(taps, 100 * det / tot, s=80, color=COLOR[m], edgecolor="white", lw=2, zorder=3)
        ax.annotate(f"{LABEL[m]}: {det}/{tot} within 60 s\nlatency median {np.median(lat):.0f} s, "
                    f"mean {np.mean(lat):.1f} s", (taps, 100 * det / tot), xytext=(10, -4),
                    textcoords="offset points", fontsize=9, color=INK, va="center")
    ax.set_xlim(2.5, 10.5)
    ax.set_ylim(85, 100.5)
    ax.set_xlabel("active tap operations per sample, held-out clean data (enabled taps; not power)")
    ax.set_ylabel("satellite-attacks detected within 60 s (%)")
    top = title(fig, "Tap cost vs detection: shape + power, 7 attack sets pooled (41 satellite-attacks)",
                "SIMULATION: fixed-point model. Systematic gap: always-3 misses the 1.5-chip spoofer.\n"
                "Adaptive's 1-satellite lead over always-7 (ds3 PRN 30) comes from staler outer-tap "
                "references, not extra sensitivity.")
    fig.tight_layout(rect=(0, 0, 1, top))
    fig.savefig(OUT / "taps_vs_detection.png")
    plt.close(fig)


def false_alarm_figure(doc):
    th = doc["thresholds"]
    fig, ax = plt.subplots(figsize=(8, 4.4))
    for m in MODES:
        z = np.sort(np.concatenate([p["fa_z"] for p in
                                    doc["results"]["shape"]["clean_held"][m]["per_satellite"].values()]))
        ccdf = 1 - np.arange(len(z)) / len(z)
        ax.step(z, ccdf, where="post", color=COLOR[m], lw=2, label=LABEL[m])
    for h, name in ((th["suspect"], "suspicion"), (th["h3"], "h3"), (th["h7"], "h7")):
        ax.axvline(h, color=NEUTRAL, lw=1, ls="--")
        ax.text(h, 1.15, name, rotation=90, va="bottom", ha="right", fontsize=8, color=INK2)
    ax.set_yscale("log")
    ax.set_ylim(3e-4, 1.6)
    ax.set_xlabel("window statistic max |z| (shape metrics present in that window)")
    ax.set_ylabel("share of held-out windows above")
    ax.legend(loc="lower left")
    s = doc["results"]["shape"]["clean_held"]
    note = "; ".join(f"{LABEL[m]} {s[m]['summary']['fa_by_test']['z_test']} z-test + "
                     f"{s[m]['summary']['fa_by_test']['cusum']} CUSUM of {s[m]['summary']['fa_windows']}"
                     for m in MODES)
    top = title(fig, "Held-out clean statistic (clean300 150-300 s, 11 satellites)",
                f"SIMULATION; thresholds frozen from 0-150 s. Windows exceeding: {note}.\n"
                "Only the z-test is drawn here (the CUSUM is a separate statistic). Windows are serially "
                "correlated (see modes.md), so the tail rests on few independent events")
    fig.tight_layout(rect=(0, 0, 1, top - 0.03))
    fig.savefig(OUT / "false_alarm_ccdf.png")
    plt.close(fig)


def utilization_figure(doc):
    res = doc["results"]["shape+power"]
    names = ["clean_held"] + list(DATA)
    before, after = [], []
    for d in names:
        per = res[d]["adaptive"]["per_satellite"].values()
        if d == "clean_held":
            before.append(100 * np.mean([p["seven_share"] for p in per]))
            after.append(np.nan)
        else:
            before.append(100 * np.mean([p["seven_share_before"] for p in per]))
            after.append(100 * np.mean([p["seven_share_after"] for p in per]))
    x = np.arange(len(names))
    fig, ax = plt.subplots(figsize=(10, 4.2))
    ax.bar(x - 0.2, before, 0.38, color="#9ae0cf", label="before onset (whole run for clean)")
    ax.bar(x + 0.2, after, 0.38, color=COLOR["adaptive"], label="after onset")
    for xi, v in zip(x - 0.2, before):
        ax.text(xi, v + 1.5, f"{v:.0f}", ha="center", fontsize=8, color=INK2)
    for xi, v in zip(x + 0.2, after):
        if not np.isnan(v):
            ax.text(xi, v + 1.5, f"{v:.0f}", ha="center", fontsize=8, color=INK2)
    ax.axhline(10, color=NEUTRAL, lw=1, ls="--")
    ax.text(-0.62, 11, "scans alone: 10 %", ha="left", va="bottom", fontsize=8, color=INK2)
    ax.set_xticks(x, ["clean held-out"] + [NAMES[d] for d in DATA], rotation=20, ha="right")
    ax.set_ylabel("adaptive: windows with 7 taps (%)")
    ax.set_ylim(0, 108)
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2)
    top = title(fig, "Adaptive tap utilization, shape + power",
                "SIMULATION: fixed-point model, mean over satellites; run windows only "
                "(settle and learning, always 7 taps, excluded)")
    fig.tight_layout(rect=(0, 0, 1, top - 0.02))
    fig.savefig(OUT / "tap_utilization.png")
    plt.close(fig)


def case_figures(cases, th):
    for c in cases["cases"]:
        if not c.get("accepted"):
            continue
        tr = [r for r in c["trace"] if r["phase"] == "run"]
        t = np.array([r["t_end"] for r in tr]) - 0.5            # window centre
        z = np.array([np.nan if r["z"] is None else r["z"] for r in tr])
        za = np.array([np.nan if r["z_amp"] is None else r["z_amp"] for r in tr])
        cu = np.array([max(r["U"], r["D"]) / r["LAM"] if r["LAM"] else np.nan for r in tr])
        fig, (ax, bx) = plt.subplots(2, 1, figsize=(10, 6.2), sharex=True,
                                     gridspec_kw=dict(height_ratios=(3, 2)))
        for a in (ax, bx):
            for r in tr:
                if r["mode7"]:
                    a.axvspan(r["t_end"] - 1, r["t_end"], color="#e3f6f1", lw=0)
            a.axvline(c["onset_s"], color=INK, lw=1)
        first_p = next((r["t_end"] for r in tr if r["alarm_power"]), None)
        first_s = next((r for r in tr if r["alarm_shape"]), None)
        s_test = None if first_s is None else ("CUSUM" if first_s["slow"] else "z-test")
        first_s = None if first_s is None else first_s["t_end"]
        for a in (ax, bx):
            if first_p:
                a.axvline(first_p, color="#dc3c3d", lw=1.5, ls="-")
            if first_s:
                a.axvline(first_s, color="#dc3c3d", lw=1.5, ls="--")
        ax.plot(t, z, color=COLOR["adaptive"], lw=2, marker="o", ms=4, label="shape max |z|")
        ax.plot(t, za, color=INK2, lw=1.2, ls=":", marker=".", label="power |z|")
        for h, name, va in ((th["suspect"], f"suspicion {th['suspect']:.2f}", "bottom"),
                            (th["h3"], f"h3 {th['h3']:.2f}", "top"),
                            (th["h7"], f"h7 {th['h7']:.2f}", "bottom")):
            ax.axhline(h, color=NEUTRAL, lw=1, ls="--")
            ax.text(t[0] - 0.4, h, name, va=va, fontsize=8, color=INK2)
        top_z = np.nanmax(np.r_[z, za]) * 1.12
        ax.set_ylim(-0.6, top_z)
        ax.text(c["onset_s"], top_z, " onset (est.)", va="top", fontsize=8, color=INK)
        if first_p:
            ax.text(first_p, top_z * 0.88, " power alarm", fontsize=8, color=INK)
        if first_s:
            ax.text(first_s, top_z * 0.76, f" shape alarm ({s_test})", fontsize=8, color=INK)
        for r in tr:
            if r["why"] == "scan":
                ax.text(r["t_end"] - 0.5, -0.5, "scan", ha="center", va="bottom", fontsize=7, color=INK2)
        ax.set_ylabel("|z|")
        ax.legend(loc="upper left")
        bx.plot(t, cu, color=COLOR["adaptive"], lw=2, marker="o", ms=4)
        bx.axhline(1, color=NEUTRAL, lw=1, ls="--")
        bx.text(t[0] - 0.4, 1, "alarm limit", va="bottom", fontsize=8, color=INK2)
        bx.axhline(0.5, color=NEUTRAL, lw=1, ls=":")
        bx.text(t[0] - 0.4, 0.5, "half: 7-tap trigger", va="bottom", fontsize=8, color=INK2)
        bx.set_ylabel("CUSUM / limit")
        bx.set_ylim(0, max(1.3, np.nanmax(cu) * 1.1))
        bx.set_xlabel("recording time (s); shaded = window run with 7 taps")
        top = title(fig, f"Board case {c['rec']} PRN {c['prn']}: {c['start_s']}-"
                         f"{c['start_s'] + c['signal_s']:.0f} s, adaptive, 1000 ms windows (run windows)",
                    "PREDICTED (simulation: board-equivalent re-track + fixed-point detector); "
                    "the board must reproduce every window")
        fig.tight_layout(rect=(0, 0, 1, top))
        fig.savefig(OUT / f"case_{c['rec']}_prn{c['prn']:02d}.png")
        plt.close(fig)


def activity_figure(act):
    r3, r7 = act["results"]["3-tap (0x2A)"]["by_block"], act["results"]["7-tap (0x7F)"]["by_block"]
    blocks = sorted(set(r3) | set(r7), key=lambda b: -r7.get(b, 0))
    y = np.arange(len(blocks))
    fig, ax = plt.subplots(figsize=(9, 3.8))
    ax.barh(y - 0.2, [r3.get(b, 0) / 1e6 for b in blocks], 0.38, color=COLOR["always3"], label="3 taps (0x2A)")
    ax.barh(y + 0.2, [r7.get(b, 0) / 1e6 for b in blocks], 0.38, color=COLOR["always7"], label="7 taps (0x7F)")
    for yi, b in zip(y, blocks):
        if r7.get(b):
            ax.text(max(r3.get(b, 0), r7[b]) / 1e6, yi, f"  3/7 = {r3.get(b, 0) / r7[b]:.2f}",
                    va="center", fontsize=8, color=INK2)
    ax.set_yticks(y, blocks)
    ax.invert_yaxis()
    ax.set_xlabel("simulated bit transitions (millions)")
    ax.legend(loc="lower right")
    s = act["stimulus"]
    top = title(fig, f"Simulated correlator transitions, fixed 3 vs 7 taps: total 3/7 = "
                     f"{act['ratio_3_over_7']:.2f}",
          f"SIMULATED RTL activity (Icarus, zero-delay VCD), not power and not a board measurement; "
          f"{s['periods']} periods of {s['rec']} PRN {s['prn']}")
    fig.tight_layout(rect=(0, 0, 1, top))
    fig.savefig(OUT / "switching_activity.png")
    plt.close(fig)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    doc = json.loads((RES / "modes.json").read_text())
    latency_figure(doc)
    tradeoff_figure(doc)
    false_alarm_figure(doc)
    utilization_figure(doc)
    if (RES / "hw_cases.json").exists():
        case_figures(json.loads((RES / "hw_cases.json").read_text()), doc["thresholds"])
    if (RES / "switching_activity.json").exists():
        activity_figure(json.loads((RES / "switching_activity.json").read_text()))
    print("wrote", sorted(p.name for p in OUT.glob("*.png")))


if __name__ == "__main__":
    main()
