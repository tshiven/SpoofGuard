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
from hw_detector import HwDetector, Registers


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
    ap.add_argument("--case", action="append", required=True, help="rec:prn:start_s:windows")
    ap.add_argument("--log")
    a = ap.parse_args()
    link = FpgaLink.open(a.port, a.baud)
    ok = True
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
