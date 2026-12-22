"""Stage 7: the shortest production-window (1000 ms) adaptive segments worth replaying on the board.

Replay runs at about 60 s of wall time per second of signal, so every window counts. A
segment must contain, in this order, with the frozen thresholds:
  settle (5 windows) + learning (32 windows), all before the earliest estimated onset in
      that recording minus 5 s (the span evaluate_detector treats as certainly clean),
      so the detector's calibration history is attack-free;
  a scheduled scan: a 7-tap window chosen by the SCAN counter alone (no trigger), with a
      3-tap window on each side, i.e. a 3->7 and a 7->3 transition;
  a trigger-driven 3->7 transition;
  a declared alarm after the satellite's own estimated onset, and none before it;
  MARGIN windows after the first alarm, and (recommended case) after the first shape-
      path alarm that clears its threshold by ROBUST, so predicted alarms are not cut
      off and are not decided by a hair (which a one-sample start difference can move).
Screening uses slices of data/val_<rec>_hw_prnNN.npz (tracked from the start of the
recording). The board re-tracks from the segment start with code phase 0, so each chosen
segment is then re-tracked exactly as host/hw_suite.segment and play.build_reference do
(HwTracker, preload=False, delay=1, same start state) and the detector run on those
dumps is the PREDICTION the board must reproduce window for window. All of this is
SIMULATION; nothing here touches the board.

SELECTION BIAS, by design: the cases are chosen USING the model's own predictions (a
segment qualifies only if the model says it scans, switches and alarms in time). A
board run of such a case is an IMPLEMENTATION-VALIDATION test (does the hardware do
exactly what the bit-exact model does, on a sequence that exercises every adaptive
feature?). It is not an independent test of detection performance and says nothing
about how well the detector generalizes; those numbers come from benchmark_modes.py.

Needs results/stage7/modes.json (benchmark_modes.py) for the frozen thresholds.

    python python/hw_segments.py     -> results/stage7/hw_cases.json, hw_cases.md
"""
import json
import sys
from pathlib import Path

import numpy as np

from benchmark_modes import ZDetector
from evaluate_detector import load_runs, onset
from hw_detector import Registers, run_recording
from hw_tracker import HwTracker
from resample import FS
from tracking import CHIP_RATE

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "stage7"
WIN, SETTLE, LEARN = 1000, 5, 32
MARGIN = 3                     # windows kept after the first predicted alarm
REPLAY_BPS = 17_000            # measured Stage 4 payload rate (HW_LOG.md)
S_PER_1000 = 60.9              # measured Stage 6 wall time per 1000 periods (stage6_detect.jsonl)
BYTES_PER_PERIOD = 1024        # 2048 samples x 4 bits
SEARCH = 25                    # candidate starts per satellite, 1 s apart, latest first
ROBUST = 1.25                  # deciding test must exceed its limit by 25 %
TRIES = 4                      # exact re-tracks per recording at most
PAD = 20                       # spare periods after the last window
SHAPE_WITHIN = 30              # s after onset: longer shape latencies make the case too long


class TracedDetector(ZDetector):
    """HwDetector that also records why the next window has the mode it has."""

    def window(self, S, lock_ok):
        out = super().window(S, lock_ok)
        if self.phase != "run":
            why = "learn" if self.mode7 else "3"
        elif self.r.mode != 2:
            why = "fixed"
        elif self.dwell > 0:
            why = "trigger"
        elif self.index == 0:
            why = "scan"
        else:
            why = "3"
        out["next_why"] = why
        out["LAM"] = self.LAM
        out["hp"], out["h3"], out["h7"] = ((v / 256) ** 0.5 for v in
                                           (self.r.hp_2, self.r.h3_2, self.r.h7_2))
        return out


def registers(th):
    # as the board test sends them: p_min = 1 per dump (host/hw_detect.py convention)
    return Registers(mode="adaptive", p_min=WIN, power_trigger=True, **th)


def trace(I, th):
    det = TracedDetector(registers(th), win=WIN, settle=SETTLE)
    res, ends = run_recording(I, det)
    why = ["learn"] + [r["next_why"] for r in res[:-1]]      # why window w had its mode
    for r, w in zip(res, why):
        r["why"] = w
    return res, ends


def check(res, t_end, t_on, t_clean):
    """Requirement flags and the shortest usable length, or None if it fails."""
    learn_end = next((i for i, r in enumerate(res) if r["phase"] == "run"), None)
    if learn_end is None or t_end[learn_end - 1] > t_clean:
        return None
    alarm = [r["alarm_shape"] or r["alarm_power"] for r in res]
    first = next((i for i, a in enumerate(alarm) if a), None)
    if first is None or t_end[first] <= t_on:
        return None
    mode = [r["mode7"] for r in res]
    scan = trig = False
    for i in range(learn_end + 1, first + 1):
        if res[i]["why"] == "scan" and not mode[i - 1] and i + 1 < len(res) and not mode[i + 1]:
            scan = True
        if res[i]["why"] == "trigger" and not mode[i - 1]:
            trig = True
    if not (scan and trig):
        return None
    end = first + MARGIN
    if end >= len(res):
        return None
    r = res[first]
    cause = ("cusum" if r["slow"] else "shape") if r["alarm_shape"] else "power"
    # how far past its limit the deciding test is: a crossing by a hair can move with
    # a 1-sample start difference and is a poor board test
    m_cusum = max(r["U"], r["D"]) / r["LAM"] if r["slow"] and r["LAM"] else None
    m_power = r["z_amp"] / r["hp"] if r["alarm_power"] and r["z_amp"] else None
    h = r["h7"] if r["mode7"] else r["h3"]                    # programmed thresholds
    m_shape = r["z"] / h if r["alarm_shape"] and not r["slow"] and r["z"] else None
    margins = [m for m in (m_cusum, m_power, m_shape) if m is not None]
    shape_margin = m_cusum if m_cusum is not None else m_shape
    # first window from the first alarm on with a shape-path alarm clear of its limit
    shape_w = shape_m = None
    for i in range(first, len(res)):
        q = res[i]
        if q["alarm_shape"]:
            h = q["h7"] if q["mode7"] else q["h3"]
            m = (max(q["U"], q["D"]) / q["LAM"] if q["slow"] and q["LAM"]
                 else (q["z"] or 0) / h)
            if m >= ROBUST:
                shape_w, shape_m = i, m
                break
    shape_end = None if shape_w is None or shape_w + MARGIN >= len(res) else shape_w + MARGIN
    switches = sum(1 for i in range(1, end + 1) if res[i]["mode7"] and not res[i - 1]["mode7"])
    switches_s = None if shape_end is None else sum(
        1 for i in range(1, shape_end + 1) if res[i]["mode7"] and not res[i - 1]["mode7"])
    return dict(windows=end + 1, first_alarm=first, alarm_t=float(t_end[first]), cause=cause,
                learn_end_t=float(t_end[learn_end - 1]), margin=max(margins) if margins else None,
                shape_alarm=bool(r["alarm_shape"]), shape_margin=shape_margin,
                shape_window=shape_w, shape_t=None if shape_w is None else float(t_end[shape_w]),
                shape_window_margin=shape_m,
                shape_test=None if shape_w is None else ("CUSUM" if res[shape_w]["slow"]
                                                         else "z-test, 2 windows in a row"),
                shape_windows=None if shape_end is None else shape_end + 1,
                shape_persists=None if shape_end is None else all(
                    res[i]["alarm_shape"] for i in range(shape_w, shape_end + 1)),
                switches_3to7_shape=switches_s,
                persists=all(res[i]["alarm_shape"] or res[i]["alarm_power"]
                             for i in range(first, end + 1)),
                switches_3to7=switches)


def screen(rec, runs, th, t_on, t_clean):
    found = []
    for prn, r in runs.items():
        latest = int(t_clean) - (SETTLE + LEARN)
        for start_s in range(latest, latest - SEARCH, -1):
            m = int(np.searchsorted(r["time"], start_s))
            I = r["I"][m:m + 200 * WIN].astype(np.int64)
            res, ends = trace(I, th)
            t_end = r["time"][m + np.array(ends)] + 1e-3
            c = check(res, t_end, t_on[prn], t_clean)
            if c:
                found.append(dict(rec=rec, prn=prn, start_ms=m, start_s=start_s,
                                  onset_s=float(t_on[prn]), **c))
                break                                       # latest valid start = shortest
    return sorted(found, key=lambda c: c["windows"])


def val_file(rec, prn):
    for kind in ("hw_nopre", "hw"):
        p = ROOT / "data" / f"val_{rec}_{kind}_prn{prn:02d}.npz"
        if p.exists():
            return p
    raise FileNotFoundError(p)


def exact_dumps(rec, prn, start_ms, periods):
    """Board-equivalent tracking from period start_ms (host/hw_suite.segment, HEAD)."""
    with np.load(val_file(rec, prn)) as v:
        t, shift_m, dop = float(v["time"][start_ms]), float(v["code_shift"][start_ms]), \
            float(v["doppler"][start_ms])
    offset = int(round(t * FS))
    phase = t * CHIP_RATE - 1023 * start_ms - shift_m
    tr = HwTracker(prn, -phase, dop, preload=False)
    total = (periods + 4) * 2048 + 4096
    chunk = 1 << 20
    with open(ROOT / "data" / f"{rec}_2048k_2bit.bin", "rb") as f:
        f.seek(2 * offset)
        done = 0
        while done < total and len(tr.rows) < periods:
            iq = np.fromfile(f, dtype=np.int8, count=2 * min(chunk, total - done)).astype(np.int64)
            if not len(iq):
                break
            tr.process(iq[0::2], iq[1::2])
            done += len(iq) // 2
    out = tr.results()
    assert len(out["I"]) >= periods, f"recording too short: {len(out['I'])} < {periods}"
    return np.round(out["I"][:periods]).astype(np.int64), offset / FS + out["time"][:periods]


def window_table(res, t_end):
    keys = ("phase", "mode7", "why", "valid", "exceed_shape", "exceed_amp", "suspect", "half",
            "slow", "alarm_shape", "alarm_power", "next_mode7", "U", "D", "z", "z_amp", "LAM")
    return [dict(w=i, t_end=round(float(t), 3), **{k: r[k] for k in keys})
            for i, (r, t) in enumerate(zip(res, t_end))]


def main():
    th = json.loads((OUT / "modes.json").read_text())["thresholds"]     # frozen
    clean = load_runs("clean300")
    candidates, cases = [], []
    for rec in ("ds2", "ds3"):
        runs = load_runs(rec)
        _, firsts = onset(clean, runs)
        per = dict(zip(runs, firsts))
        t_clean = min(firsts) - 5
        found = screen(rec, {p: r for p, r in runs.items() if p in per}, th, per, t_clean)
        candidates += found
        print(f"{rec}: clean until {t_clean} s; {len(found)} satellites qualify", flush=True)

    # Stage 6 only ever alarmed on the power path, so the recommended case is the shortest
    # one whose first alarm is ALSO a robust shape-path (CUSUM or z) alarm; a power-only
    # case from the other recording is kept as the alternate. Each pick must still
    # qualify, with the same alarm window and margins, after the exact re-track.
    def robust(c, shape):
        ok = c["persists"] and (c["margin"] or 0) >= ROBUST
        return ok and (not shape or (c["shape_windows"] is not None and c["shape_persists"]
                                     and c["shape_t"] - c["onset_s"] <= SHAPE_WITHIN))

    def try_exact(pool, role):
        for pick in pool[:TRIES]:
            # one dump is skipped per 3->7 switch, so the session needs extra periods
            shape = role == "recommended"
            n = pick["shape_windows"] if shape else pick["windows"]
            sw = pick["switches_3to7_shape"] if shape else pick["switches_3to7"]
            periods = n * WIN + sw + PAD
            print(f"exact re-track ({role}) {pick['rec']} PRN {pick['prn']} from "
                  f"{pick['start_s']} s, {periods} periods", flush=True)
            I, t = exact_dumps(pick["rec"], pick["prn"], pick["start_ms"], periods)
            res, ends = trace(I, th)
            t_end = t[np.array(ends)] + 1e-3
            exact = check(res, t_end, pick["onset_s"], pick["learn_end_t"] + 0.5)
            ok = bool(exact and exact["first_alarm"] == pick["first_alarm"]
                      and robust(dict(exact, onset_s=pick["onset_s"]), shape)
                      and (not shape or exact["shape_window"] == pick["shape_window"]))
            cases.append(dict(pick, role=role, screened=dict(pick), exact=exact, accepted=ok,
                              mode_string="".join("7" if r["mode7"] else "3" for r in res),
                              periods=periods, signal_s=periods / 1000,
                              replay_min=periods * BYTES_PER_PERIOD / REPLAY_BPS / 60,
                              replay_min_stage6_rate=periods * S_PER_1000 / 1000 / 60,
                              trace=window_table(res, t_end)))
            if ok:
                return pick
        return None

    candidates.sort(key=lambda c: c["windows"])
    rec_pick = try_exact(sorted([c for c in candidates if robust(c, True)],
                                key=lambda c: c["shape_windows"]), "recommended")
    other = [c for c in candidates if robust(c, False) and c["cause"] == "power"
             and (rec_pick is None or c["rec"] != rec_pick["rec"])]
    try_exact(other, "alternate (power alarm only)")

    OUT.mkdir(parents=True, exist_ok=True)
    from benchmark_modes import provenance
    doc = dict(kind="SIMULATION: predicted board behaviour (HwTracker + HwDetector); cases "
                    "selected with these predictions: implementation validation, not an "
                    "independent detection test",
               provenance=provenance([ROOT / "data" / f"{c['rec']}_2048k_2bit.bin" for c in cases]
                                     + [val_file(c["rec"], c["prn"]) for c in cases],
                                     sources=("hw_segments.py", "benchmark_modes.py",
                                              "hw_detector.py", "hw_tracker.py", "hw_model.py",
                                              "evaluate_detector.py")),
               thresholds=th, registers=dict(mode="adaptive", power_trigger=True, p_min=WIN),
               detector=dict(win=WIN, settle=SETTLE, learn=LEARN, scan=10, dwell=5, persist=2),
               replay_rate_bytes_s=REPLAY_BPS, margin_windows=MARGIN,
               candidates=candidates, cases=cases)
    (OUT / "hw_cases.json").write_text(json.dumps(doc, indent=1, default=lambda o: o.item()))
    (OUT / "hw_cases.md").write_text(report(doc))
    print(report(doc))


def report(doc):
    L = ["# Stage 7 board cases (SIMULATION: predicted, not yet run)", "",
         "**Implementation-validation cases, not a detection test.** They were selected using the "
         "model's own predictions (a segment qualifies only if the model predicts scans, mode "
         "switches and alarms inside it), so a board run checks that the hardware reproduces the "
         "bit-exact model on a sequence that exercises every adaptive feature. It is not an "
         "independent measure of detection rate or of how the detector generalizes.", "",
         "Adaptive mode, production 1000 ms windows, frozen thresholds, shape + power, "
         f"p_min {doc['registers']['p_min']}. Replay time at the measured "
         f"{doc['replay_rate_bytes_s'] / 1000:.0f} kB/s (Stage 4); the Stage 6 rate, 60.9 s per "
         "1000 periods, is given per selected case.", "",
         "## Candidates (latest qualifying start per satellite, from val-file slices)", "",
         "| rec | PRN | start s | learning ends s | onset s | first alarm s | cause | margin | windows | replay min | robust shape alarm s (margin, windows) |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for c in doc["candidates"]:
        L.append(f"| {c['rec']} | {c['prn']} | {c['start_s']} | {c['learn_end_t']:.0f} | "
                 f"{c['onset_s']:.0f} | {c['alarm_t']:.0f} | {c['cause']} | "
                 f"{'-' if c['margin'] is None else round(c['margin'], 2)} | {c['windows']} | "
                 f"{c['windows'] * WIN * BYTES_PER_PERIOD / doc['replay_rate_bytes_s'] / 60:.0f} | "
                 + ("-" if c["shape_windows"] is None else
                    f"{c['shape_t']:.0f} ({c['shape_window_margin']:.2f}, {c['shape_windows']})") + " |")
    L += ["", "## Selected cases, exact re-track (what the board must reproduce)", ""]
    for c in doc["cases"]:
        e = c["exact"]
        nwin = c["shape_windows"] if c["role"] == "recommended" else c["windows"]
        L += [f"### {c['role']}: {c['rec']} PRN {c['prn']}, {c['start_s']} s for {c['signal_s']:.0f} s "
              f"({nwin} windows, about {c['replay_min_stage6_rate']:.0f} min of replay at the "
              f"Stage 6 rate)", ""]
        if not c["accepted"]:
            L += ["**Rejected after the exact re-track** (alarm moved, too close to its limit, "
                  "or a requirement no longer met): " + (f"first alarm {e['alarm_t']:.1f} s, "
                  f"margin {e['margin']:.2f}" if e else "requirements not met"), ""]
            continue
        if c["role"] == "recommended":
            L += [f"- robust shape-path alarm ({e['shape_test']}) in window {e['shape_window']} "
                  f"ending {e['shape_t']:.1f} s, "
                  f"{e['shape_window_margin']:.2f} x its limit; shape alarm held to the end: "
                  f"{e['shape_persists']}"]
        L += [f"- {c['periods']} periods = {nwin} windows + "
              f"{e['switches_3to7_shape'] if c['role'] == 'recommended' else e['switches_3to7']} dumps "
              f"skipped at 3->7 switches + {PAD} spare; alarm margin {e['margin']:.2f} x its limit"
              + (f" (shape path {e['shape_margin']:.2f} x)" if e["shape_margin"] else " (first alarm: power path)"),
              f"- learning ends {e['learn_end_t']:.1f} s; satellite onset {c['onset_s']:.0f} s; "
              f"first alarm window ends {e['alarm_t']:.1f} s ({e['cause']}); "
              f"{len(c['trace']) - 1 - e['first_alarm']} windows after it inside the segment, alarm "
              f"{'held in all of them' if e['persists'] else 'NOT held'}",
              f"- screening predicted the alarm at {c['screened']['alarm_t']:.1f} s",
              f"- taps per window: `{c['mode_string']}`", "",
              "| w | ends s | phase | taps | why | exceed | suspect | half | CUSUM | shape alarm | power alarm |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in c["trace"]:
            if r["phase"] == "settle" or (r["phase"] == "learn" and r["w"] not in (SETTLE, SETTLE + LEARN - 1)):
                continue
            L.append(f"| {r['w']} | {r['t_end']:.1f} | {r['phase']} | {7 if r['mode7'] else 3} | "
                     f"{r['why']} | {'S' if r['exceed_shape'] else ''}{'P' if r['exceed_amp'] else ''} | "
                     f"{'x' if r['suspect'] else ''} | {'x' if r['half'] else ''} | "
                     f"{'x' if r['slow'] else ''} | {'ALARM' if r['alarm_shape'] else ''} | "
                     f"{'ALARM' if r['alarm_power'] else ''} |")
        L.append("")
    return "\n".join(L)


if __name__ == "__main__":
    sys.exit(main())
