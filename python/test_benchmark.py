"""Stage 7 analysis helpers: the z statistic, period padding for the board cases, VCD counting.

Synthetic data only, so these run without data/ or the simulator."""
import numpy as np

from benchmark_modes import ZDetector
from hw_detector import SHAPE3, SHAPE7, HwDetector, Registers, run_recording
from switching_activity import toggles
from test_hw_detector import dumps

KEYS = ("phase", "mode7", "valid", "exceed_shape", "exceed_amp", "suspect", "half", "slow",
        "alarm_shape", "alarm_power", "next_mode7", "U", "D")


def runs(mode, regs_kw, win=50, n=120, distort=(60 * 50, [0, 25, 10, 0, -10, -25, 0])):
    I = dumps(n * win, seed=3, distort=distort)
    out = {}
    for name, cls in (("plain", HwDetector), ("z", ZDetector)):
        det = cls(Registers(mode=mode, **regs_kw), win=win, settle=2)
        out[name] = run_recording(I, det)[0]
    return out


def test_zdetector_changes_no_decision_and_z_matches_the_rtl_test():
    for mode in ("always3", "always7", "adaptive"):
        out = runs(mode, dict(h3=2.5, h7=2.6, suspect=2.0, limit=6.0))
        assert [{k: r[k] for k in KEYS} for r in out["plain"]] == \
               [{k: r[k] for k in KEYS} for r in out["z"]]
        h2 = {False: Registers(h3=2.5, h7=2.6).h3_2, True: Registers(h3=2.5, h7=2.6).h7_2}
        seen = 0
        for r in out["z"]:
            if r["phase"] != "run" or not r["valid"]:
                assert r["z"] is None
                continue
            # RTL: d^2 << 14 > H2 * V  <=>  z^2 = 64 d^2 / V > H2 / 256
            limit = h2[r["mode7"]] / 256
            if abs(r["z"] ** 2 - limit) > 1e-9:
                assert r["exceed_shape"] == (r["z"] ** 2 > limit)
                seen += r["exceed_shape"]
        assert seen > 0, "the distortion must produce exceedances"


def test_adaptive_session_needs_one_extra_dump_per_3_to_7_switch():
    """hw_segments sizes a board session as windows x WIN + switches (+ spare)."""
    win = 50
    I = dumps(130 * win, seed=4, distort=(70 * win, [0, 30, 10, 0, -10, -30, 0]))
    regs = dict(mode="adaptive", h3=2.5, h7=2.6, suspect=2.0, limit=6.0)
    res = run_recording(I, HwDetector(Registers(**regs), win=win, settle=2))[0]
    n = 60
    switches = sum(1 for i in range(1, n) if res[i]["mode7"] and not res[i - 1]["mode7"])
    assert switches > 0
    exact = run_recording(I[:n * win + switches], HwDetector(Registers(**regs), win=win, settle=2))[0]
    short = run_recording(I[:n * win + switches - 1], HwDetector(Registers(**regs), win=win, settle=2))[0]
    assert len(exact) == n and len(short) == n - 1
    assert [r["mode7"] for r in exact] == [r["mode7"] for r in res[:n]]


def test_vcd_toggle_count(tmp_path):
    vcd = tmp_path / "t.vcd"
    vcd.write_text("""$timescale 1ns $end
$scope module tb $end
$scope module dut $end
$var reg 4 ! acc [3:0] $end
$var wire 1 " en $end
$upscope $end
$upscope $end
$enddefinitions $end
#0
$dumpvars
b0000 !
x"
$end
#10
b0011 !
1"
#20
b0101 !
0"
#30
bx !
#40
b1111 !
1"
""")
    count, width = toggles(vcd)
    # acc: 0000->0011 (2), 0011->0101 (2), x resets history, then 1111 is a first value again
    # en: x->1 is a first value, 1->0 (1), 0->1 (1)
    assert count == {"tb.dut.acc": 4, "tb.dut.en": 2}
    assert width == {"tb.dut.acc": 4, "tb.dut.en": 1}
    assert SHAPE3 == [0, 1] and len(SHAPE7) == 6       # the metric sets z is taken over
