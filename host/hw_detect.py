"""Stage 6: the spoofing detector on the board vs the bit-exact model.

    python host/hw_detect.py --port COM4 --win 100 --case ds2:7:106:55 [--case ...] [--log ...]

Each case `rec:prn:start_s:windows` replays `windows` detector windows of a TEXBAT
segment (plus nothing else: the 5 settle and 32 learning windows are part of it, so the
detector's calibration history comes from the segment itself, as on a real receiver).
The detector runs in watch mode (DETCFG run=1, adaptive=0, mode always7): the host's
7 taps stay in charge, so tracking is unchanged and still checked bit-exact against
hw_tracker. Checked per window, against python/hw_detector.HwDetector fed the FPGA's
own dumps (which are themselves bit-exact with the tracking model): phase, validity,
modes, exceed/suspect/half/slow flags, both alarms, CUSUM U and D, overrun.
Timing: each DETECT must arrive after the RESULT of its window's last dump and before
the next RESULT (the engine needs at most ~919 clocks; the next dump is >= 2047 away).
`--win` must equal the DET_WIN the bitstream was built with.

Stage 7 (adaptive mode): `--stage7 results/stage7/hw_cases.json [--role recommended]` replays
that file's case (recording, PRN, start, period count) with its frozen thresholds and
DETCFG adaptive=1, so the detector drives the correlator's taps (3 or 7 per period).
Checked: enabled taps bit-exact with the 7-tap tracking model (disabled taps read 0);
the per-period tap masks against a prediction made from the MODEL's own dumps (not the
FPGA's), with accum_dump's two-dump latency; DETECT frames against HwDetector fed the
FPGA's dumps (as Stage 6) and against the committed hw_cases.json prediction; DETECT
timing. Raw RESULT/DETECT data go to --raw (gzip JSON).
"""
import argparse
import json
import sys
import time

import hw_suite as H
import play
import protocol as P
from detcheck import compare
from fpga_link import FpgaError, FpgaLink
from hw_detector import SEVEN, THREE, HwDetector, Registers, run_recording


def run_case(link, rec, prn, start_s, windows, win, settle=5):
    periods = windows * win
    tr, payload, rows, prompt = H.segment(rec, prn, int(start_s * 1000), periods, 0x7F)
    regs = Registers(mode="always7", p_min=win)            # p_min: 1 per dump, as the RTL tests use
    link.results.clear(); link.detects.clear(); link.detect_at.clear()
    t0 = time.time()
    st = play.run_session(link, tr, payload, rows, prn, tap_en=0x7F, log=lambda *_: None,
                          timeout=periods * 0.2 + 600, detcfg=P.detcfg(regs, run=True, adaptive=False, lock=True))
    time.sleep(0.2)
    link.poll()                                            # the last window's DETECT
    res = link.results[:periods]
    m = HwDetector(regs, win=win, settle=settle, scan=10, dwell=5, persist=2)   # the bitstream's DET_*
    det, ends = [], []
    for j, r in enumerate(res):
        w = m.feed(r.i, r.sum_en, True)
        if w is not None:
            det.append(w)
            ends.append(j + 1)                             # dumps fed when the window closed
    out = dict(rec=rec, prn=prn, start_s=start_s, win=win, windows=windows, periods=st["periods"],
               seconds=round(time.time() - t0, 1), detects=len(link.detects), model_windows=len(det),
               mean_abs_prompt=round(float(prompt), 1), retries=st["retries"])
    try:
        compare(link.detects, det, min_windows=1)
        out["windows_match"] = True
    except AssertionError as e:
        out["windows_match"] = False
        out["error"] = str(e)[:400]
    late = [(w, a, e) for w, (a, e) in enumerate(zip(link.detect_at, ends)) if a != e]
    out["timing_ok"] = not late and len(link.detect_at) == len(ends)
    if late:
        out["timing_errors"] = late[:5]
    alarms = [w for w, d in enumerate(link.detects) if d.alarm_shape or d.alarm_power]
    run = [w for w, d in enumerate(link.detects) if d.phase == 2]
    out.update(run_windows=len(run), alarm_windows=len(alarms), first_alarm_window=alarms[0] if alarms else None,
               first_alarm_s=round(start_s + (alarms[0] + 1) * win / 1000, 2) if alarms else None,
               shape_alarms=sum(d.alarm_shape for d in link.detects),
               power_alarms=sum(d.alarm_power for d in link.detects),
               overrun=any(d.overrun for d in link.detects))
    return out


DECISION_KEYS = ("phase", "mode7", "valid", "exceed_shape", "exceed_amp", "suspect", "half", "slow",
                 "alarm_shape", "alarm_power", "next_mode7", "U", "D")
PHASES = {0: "settle", 1: "learn", 2: "run"}


def detect_fields(d):
    return dict(phase=PHASES[d.phase], mode7=d.window_mode7, valid=d.window_ok, exceed_shape=d.exceed_shape,
                exceed_amp=d.exceed_amp, suspect=d.suspect, half=d.half, slow=d.slow, alarm_shape=d.alarm_shape,
                alarm_power=d.alarm_power, next_mode7=d.mode7, U=d.cusum_u, D=d.cusum_d)


def predict_masks(I7, regs, win, settle):
    """Per-period tap masks the FPGA should use, from the model's 7-tap dumps: the taps a
    window chooses reach the dumps two dumps after its last one (accum_dump.v)."""
    det = HwDetector(regs, win=win, settle=settle, scan=10, dwell=5, persist=2)
    res, ends = run_recording(I7, det)
    mode = [SEVEN if regs.mode != 0 else THREE] * len(I7)
    for r, e in zip(res, ends):
        for j in range(e + 2, len(I7)):
            mode[j] = SEVEN if r["next_mode7"] else THREE
    return mode, res


def run_adaptive(link, case, th, win, settle=5):
    rec, prn, start_ms, periods = case["rec"], case["prn"], case["start_ms"], case["periods"]
    tr, payload, rows, prompt = H.segment(rec, prn, start_ms, periods, 0x7F)
    regs = Registers(mode="adaptive", p_min=win, power_trigger=True, **th)
    I7 = [[int(t.real) for t in r[5:]] for r in rows]
    pred_mask, pred_win = predict_masks(I7, regs, win, settle)
    link.results.clear(); link.detects.clear(); link.detect_at.clear()
    t0 = time.time()
    st = play.run_session(link, tr, payload, rows, prn, tap_en=0x7F, log=lambda *_: None,
                          timeout=periods * 0.2 + 600, masks=(SEVEN, THREE),
                          detcfg=P.detcfg(regs, run=True, adaptive=True, lock=True))
    secs = time.time() - t0
    time.sleep(0.2)
    link.poll()
    res = link.results[:periods]
    m = HwDetector(regs, win=win, settle=settle, scan=10, dwell=5, persist=2)
    det, ends = [], []
    for j, r in enumerate(res):
        w = m.feed(r.i, r.sum_en, True)
        if w is not None:
            det.append(w)
            ends.append(j + 1)
    hw = [detect_fields(d) for d in link.detects]
    trace = case["trace"]
    n = min(len(hw), len(trace))
    vs_pred = [w for w in range(n) if any(hw[w][k] != trace[w][k] for k in DECISION_KEYS)]
    mask_bad = [j for j, r in enumerate(res) if r.sum_en != pred_mask[j]]
    taps = [bin(r.sum_en).count("1") for r in res]
    run = [w for w, d in enumerate(hw) if d["phase"] == "run"]
    modes = "".join("7" if d["mode7"] else "3" for d in hw)
    out = dict(stage=7, rec=rec, prn=prn, start_s=start_ms / 1000, win=win, mode="adaptive", periods=st["periods"],
               seconds=round(secs, 1), detects=len(hw), predicted_windows=len(trace), model_windows=len(det),
               mean_abs_prompt=round(float(prompt), 1), retries=st["retries"],
               correlator_bit_exact=True,                            # run_session raises otherwise
               enabled_outputs_compared=2 * sum(taps), outputs_compared=14 * len(res))
    try:
        compare(link.detects, det, min_windows=1)
        out["windows_match"] = True
    except AssertionError as e:
        out["windows_match"] = False
        out["error"] = str(e)[:400]
    late = [(w, a, e) for w, (a, e) in enumerate(zip(link.detect_at, ends)) if a != e]
    out["timing_ok"] = not late and len(link.detect_at) == len(ends)
    if late:
        out["timing_errors"] = late[:5]
    out.update(prediction_match=not vs_pred and len(hw) == len(trace), prediction_mismatch_windows=vs_pred[:10],
               model_dumps_match_prediction=[{k: r[k] for k in DECISION_KEYS} for r in pred_win[:len(trace)]]
               == [{k: t[k] for k in DECISION_KEYS} for t in trace],
               mask_match=not mask_bad, mask_mismatch_periods=mask_bad[:10],
               mode_string=modes, predicted_mode_string=case["mode_string"][:len(hw)],
               periods_7tap=taps.count(7), periods_3tap=taps.count(3),
               tap_utilization=round(sum(taps) / (7 * len(taps)), 4),
               run_tap_utilization=None, skipped_dumps=(ends[-1] - win * len(det)) if ends else None,
               scans=[w for w in run if trace[w]["why"] == "scan" and hw[w]["mode7"]],
               trigger_switches=[w for w in run if trace[w]["why"] == "trigger" and hw[w]["mode7"]
                                 and not hw[w - 1]["mode7"]],
               shape_alarm_windows=[w for w, d in enumerate(hw) if d["alarm_shape"]],
               power_alarm_windows=[w for w, d in enumerate(hw) if d["alarm_power"]],
               overrun=any(d.overrun for d in link.detects))
    if run and ends:
        a, b = ends[run[0] - 1], ends[run[-1]]                # dumps of the run phase
        out["run_tap_utilization"] = round(sum(taps[a:b]) / (7 * (b - a)), 4)
    alarms = [w for w, d in enumerate(hw) if d["alarm_shape"] or d["alarm_power"]]
    out.update(first_alarm_window=alarms[0] if alarms else None,
               first_alarm_s=trace[alarms[0]]["t_end"] if alarms else None)
    raw = dict(case={k: case[k] for k in ("rec", "prn", "start_ms", "periods")}, thresholds=th,
               results=[[r.seq, r.sum_en, r.i, r.q] for r in res],
               detects=[[d.flags, d.cusum_u, d.cusum_d] for d in link.detects],
               detect_at=link.detect_at, predicted_masks=pred_mask, model_dump_ends=ends, link_stats=st)
    return out, raw


def keep_awake():
    """Ask Windows not to idle-sleep while this process runs (a long replay was cut by sleep
    once). Per-process request, like a video player's; no setting changes; ends at exit.
    Closing the lid still sleeps the laptop."""
    if sys.platform == "win32":
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)


def main():
    keep_awake()
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", required=True)
    ap.add_argument("--baud", type=int, default=2_000_000)
    ap.add_argument("--win", type=int, required=True, help="DET_WIN of the loaded bitstream")
    ap.add_argument("--case", action="append", default=[], help="rec:prn:start_s:windows")
    ap.add_argument("--stage7", help="results/stage7/hw_cases.json: run its case in adaptive mode")
    ap.add_argument("--role", default="recommended")
    ap.add_argument("--raw", help="gzip JSON file for the raw RESULT/DETECT data (--stage7)")
    ap.add_argument("--log")
    a = ap.parse_args()
    link = FpgaLink.open(a.port, a.baud)
    ok = True
    if a.stage7:
        import gzip
        doc = json.load(open(a.stage7))
        case = next(c for c in doc["cases"] if c["role"] == a.role and c["accepted"])
        assert doc["detector"]["win"] == a.win
        try:
            out, raw = run_adaptive(link, case, doc["thresholds"], a.win, doc["detector"]["settle"])
        except FpgaError as e:
            out, raw = dict(stage=7, rec=case["rec"], prn=case["prn"], error=str(e), windows_match=False,
                            timing_ok=False), None
        if raw and a.raw:
            with gzip.open(a.raw, "wt") as f:
                json.dump(raw, f)
        ok &= all(out.get(k) for k in ("windows_match", "timing_ok", "prediction_match", "mask_match"))
        print(json.dumps(out), flush=True)
        if a.log:
            with open(a.log, "a") as f:
                f.write(json.dumps(dict(out, time=time.strftime("%Y-%m-%d %H:%M:%S"))) + "\n")
    for c in a.case:
        rec, prn, start, windows = c.split(":")
        try:
            out = run_case(link, rec, int(prn), float(start), int(windows), a.win)
        except FpgaError as e:
            out = dict(rec=rec, prn=int(prn), start_s=float(start), win=a.win, error=str(e), windows_match=False,
                       timing_ok=False)
        ok &= out["windows_match"] and out["timing_ok"]
        print(json.dumps(out), flush=True)
        if a.log:
            with open(a.log, "a") as f:
                f.write(json.dumps(dict(out, time=time.strftime("%Y-%m-%d %H:%M:%S"))) + "\n")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
