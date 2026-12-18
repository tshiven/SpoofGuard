"""Check the FPGA detector's per-window reports (DETECT frames) against the bit-exact
model python/hw_detector.HwDetector, fed with the very dumps the FPGA returned (RESULT
frames carry the 7 I sums and which taps were enabled, which is all the model needs).
Used by host/play.py and the cocotb integration tests.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from hw_detector import HwDetector  # noqa: E402

PHASES = {"settle": 0, "learn": 1, "run": 2}
DEFAULTS = dict(win=1000, settle=5, scan=10, dwell=5, persist=2)    # match the bitstream's DET_*


def model_windows(regs, results, lock=lambda j: True, **params):
    """Feed the dumps to the model; returns its window results."""
    det = HwDetector(regs, **{**DEFAULTS, **params})
    outs = []
    for j, res in enumerate(results):
        out = det.feed(res.i, res.sum_en, lock(j))
        if out is not None:
            outs.append(out)
    return outs


def fields(detect):
    return dict(phase=detect.phase, ok=detect.window_ok, mode7=detect.window_mode7,
                next=detect.mode7, shape=detect.alarm_shape, power=detect.alarm_power,
                ex_s=detect.exceed_shape, ex_a=detect.exceed_amp, sus=detect.suspect,
                half=detect.half, slow=detect.slow, u=detect.cusum_u, d=detect.cusum_d,
                over=detect.overrun)


def expected(out):
    return dict(phase=PHASES[out["phase"]], ok=out["valid"], mode7=out["mode7"],
                next=out["next_mode7"], shape=out["alarm_shape"], power=out["alarm_power"],
                ex_s=out["exceed_shape"], ex_a=out["exceed_amp"], sus=out["suspect"],
                half=out["half"], slow=out["slow"], u=out["U"], d=out["D"], over=False)


def compare(detects, outs, min_windows=1):
    """Raise AssertionError at the first window where FPGA and model differ."""
    assert len(outs) >= min_windows, f"only {len(outs)} windows in the run"
    assert len(detects) == len(outs), f"{len(detects)} DETECT frames, model has {len(outs)}"
    for w, (d, o) in enumerate(zip(detects, outs)):
        got, want = fields(d), expected(o)
        assert got == want, f"window {w}: FPGA {got}\n          model {want}"
