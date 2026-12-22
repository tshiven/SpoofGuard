"""Stage 5 hardware correlator suite: bounded replays of real TEXBAT segments through the
FPGA, each compared bit for bit with the fixed-point model (hw_tracker, no preload).

    python host/hw_suite.py --port COM4 [--log fpga/hw_results/stage5_suite.jsonl]

A case starts at the first sample of tracked period `start_ms` of a recording: that
period's sample index, code phase and Doppler come from data/val_<rec>_hw*_prnNN.npz, so
a segment from the middle of a recording (e.g. during the ds2/ds3 attacks) can be played
without replaying everything before it. The FPGA's LOAD starts the code at phase 0, so
the model does the same (preload=False); both then run the same closed loop.

Also covered: 3-tap (0x2A) and 7-tap (0x7F) runs, a slower sample rate (valid gaps
between samples), and back-to-back LOADs, including one that abandons a session halfway
with data still buffered and the FPGA stalled mid-stream.
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

import play  # noqa: E402
from fpga_link import FpgaError, FpgaLink  # noqa: E402
from resample import FS  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CHIP_RATE = 1.023e6

#        recording  prn start_ms periods taps  rate  note
CASES = [("clean300", 23, 0,       100, 0x7F, 1, "start of recording"),
         ("clean300", 13, 60_000,   60, 0x2A, 1, "3-tap, mid-recording"),
         ("ds2",      13, 0,        60, 0x7F, 1, "ds2 before the attack"),
         ("ds2",      13, 120_000, 100, 0x7F, 1, "ds2 during the attack"),
         ("ds2",       7, 150_000,  60, 0x2A, 1, "3-tap, ds2 during the attack"),
         ("ds3",       7, 125_000, 100, 0x7F, 1, "ds3 during the attack"),
         ("ds3",      20, 130_000,  60, 0x2A, 1, "3-tap, ds3 during the attack"),
         ("ds3",      13, 0,        60, 0x7F, 3, "rate 3: two idle clocks between samples"),
         ("clean300", 23, 0,        40, 0x7F, 1, "ABANDON after 10 results: stalled, data buffered"),
         ("ds3",       7, 125_000,  60, 0x2A, 1, "right after the abandoned session")]


def val_file(rec, prn):
    for kind in ("hw_nopre", "hw"):
        p = ROOT / "data" / f"val_{rec}_{kind}_prn{prn:02d}.npz"
        if p.exists():
            return p
    raise FileNotFoundError(f"no val file for {rec} PRN {prn}")


def segment(rec, prn, start_ms, periods, tap_en):
    """Model reference for `periods` periods starting at tracked period `start_ms`."""
    with np.load(val_file(rec, prn)) as v:
        if start_ms == 0:
            offset, shift, doppler = 0, float(v["start_shift"]), float(v["start_doppler"])
        else:
            m = start_ms
            offset = int(round(v["time"][m] * FS))              # first sample of period m
            phase = v["time"][m] * CHIP_RATE - 1023 * m - v["code_shift"][m]   # chips past its start
            shift, doppler = -phase, float(v["doppler"][m])
    count = (periods + 4) * 2048 + 4096
    iq = np.fromfile(ROOT / "data" / f"{rec}_2048k_2bit.bin", dtype=np.int8,
                     count=2 * count, offset=2 * offset).astype(np.int64)
    tr, payload, rows = play.build_reference(iq[0::2], iq[1::2], prn, shift, doppler, periods, tap_en)
    prompt = np.mean([abs(complex(r[8])) for r in rows])       # tap 3 = P: is the signal tracked?
    return tr, payload, rows, prompt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", required=True)
    ap.add_argument("--baud", type=int, default=2_000_000)
    ap.add_argument("--log")
    a = ap.parse_args()
    link = FpgaLink.open(a.port, a.baud)
    total = dict(cases=0, passed=0, periods=0, samples=0, outputs=0, enabled_outputs=0, mismatches=0)
    t_all = time.time()
    for rec, prn, start, periods, taps, rate, note in CASES:
        tr, payload, rows, prompt = segment(rec, prn, start, periods, taps)
        abandon = note.startswith("ABANDON")
        if abandon:
            rows = rows[:10]                    # stop answering: FPGA stalls mid-stream
        t0 = time.time()
        res = dict(rec=rec, prn=prn, start_ms=start, taps=taps, rate=rate, note=note,
                   mean_abs_prompt=round(float(prompt), 1))
        try:
            st = play.run_session(link, tr, payload, rows, prn, rate=rate, tap_en=taps, log=lambda *_: None)
            n = st["periods"]
            ends = [r[0].real for r in tr.rows]           # period start times (s)
            processed = round((ends[n] - ends[0]) * FS) if n < len(ends) else None
            res.update(ok=True, periods=n, mismatches=0, seconds=round(time.time() - t0, 2),
                       samples_processed=processed,
                       retries=st["retries"], taken_without_ack=st["taken_without_ack"])
            if abandon:
                s = link.state()
                res["state_after"] = dict(free=s.free, buffer_empty=s.buffer_empty, stalled=s.stalled,
                                          results_sent=s.results_sent)
        except FpgaError as e:
            n = len(link.results)
            res.update(ok=False, periods=n, mismatches=1, error=str(e), seconds=round(time.time() - t0, 2))
        link.results.clear()
        link.detects.clear()
        enabled = bin(taps).count("1")
        total["cases"] += 1
        total["passed"] += res["ok"]
        total["periods"] += res["periods"]
        total["samples"] += res.get("samples_processed") or 0
        total["outputs"] += 14 * res["periods"]
        total["enabled_outputs"] += 2 * enabled * res["periods"]
        total["mismatches"] += res["mismatches"]
        print(f"{'PASS' if res['ok'] else 'FAIL'} {rec:8s} PRN{prn:02d} @{start / 1000:6.1f}s {res['periods']:4d} periods "
              f"taps {taps:#04x} rate {rate} |P| {prompt:7.1f} {res['seconds']:6.1f}s  {note}", flush=True)
        if not res["ok"]:
            print("     ", res["error"])
        if a.log:
            with open(a.log, "a") as f:
                f.write(json.dumps(dict(res, time=time.strftime("%Y-%m-%d %H:%M:%S"))) + "\n")
    total["seconds"] = round(time.time() - t_all, 1)
    print("TOTAL", total)
    if a.log:
        with open(a.log, "a") as f:
            f.write(json.dumps(dict(summary=total, time=time.strftime("%Y-%m-%d %H:%M:%S"))) + "\n")
    sys.exit(0 if total["passed"] == total["cases"] else 1)


if __name__ == "__main__":
    main()
