"""detector_channel on real TEXBAT tracking dumps that contain a spoofing attack.

test_detector_channel.py only replays a clean recording; here the same bit-exact
comparison (RTL vs HwDetector, every window) runs on a slice of the ds3 recording
(PRN 7): the detector learns on the clean part, then sees the attack onset (about
116 s), in adaptive mode. The model must
raise alarms in the slice, so a detector that never fires cannot pass.
Needs data/val_ds3_hw_prn07.npz (TEXBAT-derived, not in git); without it the test is skipped.
"""
import sys

import numpy as np
import pytest

import cocotb
from cocotb.clock import Clock

from sim import ROOT, run
from test_detector_channel import SOURCES, Bench

sys.path.insert(0, str(ROOT / "python"))
from hw_detector import Registers  # noqa: E402

PATH = ROOT / "data" / "val_ds3_hw_prn07.npz"
FIRST, WINDOWS = 74_000, 62             # 5 settle + 32 learn + 25 run windows, onset at about 116 s


@cocotb.test()
async def ds3_alarms_match_model(dut):
    with np.load(PATH) as f:
        I = f["I"][FIRST:FIRST + 1000 * (5 + WINDOWS)].astype(int)
    bench = Bench(dut, Registers(mode="adaptive", p_min=1000), 9)
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    cocotb.start_soon(bench.monitor())
    await bench.reset()
    expected = await bench.play(I, bench.model())
    assert any(e["alarm_shape"] or e["alarm_power"] for e in expected), "model never alarms"
    got = bench.check(expected)
    assert any(g["alarm_shape"] or g["alarm_power"] for g in got)
    assert any(g["mode7"] for g in got)


@pytest.mark.skipif(not PATH.exists(),
                    reason=f"TEXBAT-derived recording {PATH.name} is missing (data/ is not in git)")
def test_detector_spoofed():
    run("detector_channel", SOURCES, "test_detector_spoofed",
        parameters={"WIN": 1000, "SETTLE": 5, "SCAN": 10, "DWELL": 5, "PERSIST": 2})
