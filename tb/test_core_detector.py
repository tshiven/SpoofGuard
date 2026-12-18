"""spoofguard_core with the detector integrated (small windows so a run is short).

The detector is compared window by window with python/hw_detector.HwDetector, fed with
the very dumps the RTL reported (RESULT frames: 7 I sums + the taps that were enabled).
Tracking results are compared with HwTracker exactly as in test_core.py, so any way the
detector could disturb sample processing or the period-boundary FCW updates would show up
as a result mismatch. Also checked: the detector is off by default (manual taps), the
adaptive tap mux really switches the correlator between 3 and 7 taps, and tap_en never
changes close to a dump (the correlator latches it at a period start).
"""
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "host"))
import protocol as P  # noqa: E402
from hw_detector import SEVEN, THREE, Registers  # noqa: E402
from test_core import BUF_AW, SOURCES, TIMEOUT_BITS, Rig, run_e2e  # noqa: E402

WIN, SETTLE, SCAN, DWELL, PERSIST = 2, 1, 3, 2, 2
from detcheck import compare, model_windows  # noqa: E402


def replay_model(regs, results, lock):
    return model_windows(regs, results, lock, win=WIN, settle=SETTLE, scan=SCAN, dwell=DWELL,
                         persist=PERSIST)


def check_windows(rig, outs, min_windows):
    compare(rig.detects, outs, min_windows)


class TapWatch:
    """tap_en must not change within 200 clocks of a dump (the correlator latches it at
    the period start, which is at least 2047 clocks after the previous window's last dump)."""

    def __init__(self, dut):
        self.dut, self.tick, self.last_dump, self.last_change = dut, 0, -10**9, None
        self.changes, self.closest = 0, 10**9
        cocotb.start_soon(self.run())

    async def run(self):
        d, prev = self.dut, None
        while True:
            await FallingEdge(d.clk)
            self.tick += 1
            tap = int(d.tap_en.value)
            if prev is not None and tap != prev:
                self.changes += 1
                self.last_change = self.tick
                self.closest = min(self.closest, self.tick - self.last_dump)
            prev = tap
            if int(d.dump_valid.value):
                if self.last_change is not None:
                    self.closest = min(self.closest, self.tick - self.last_change)
                self.last_dump = self.tick


@cocotb.test()
async def detector_off_by_default(dut):
    """After reset the detector is silent and the manual taps rule: same results as before."""
    rig = Rig(dut)
    await rig.start()
    ack = await rig.cmd(P.ping())
    assert not ack.alarm_latched
    await run_e2e(dut, rig, prn=5, periods=3, rate=1, trickle=False, seed=21)
    await ClockCycles(dut.clk, 3000)
    assert rig.detects == []
    assert {r.sum_en for r in rig.results} == {0x7F}


@cocotb.test()
async def detector_watching_matches_model(dut):
    """always7 + manual taps: the detector only watches; its 40 windows (settle, learning,
    run) equal the model's, and tracking results are untouched."""
    rig = Rig(dut)
    await rig.start()
    regs = Registers(mode="always7")

    async def pre():
        await rig.cmd(P.detcfg(regs, run=True, adaptive=False))

    await run_e2e(dut, rig, prn=11, periods=80, rate=1, trickle=False, seed=22, pre=pre)
    await ClockCycles(dut.clk, 4000)
    assert {r.sum_en for r in rig.results} == {0x7F}
    check_windows(rig, replay_model(regs, rig.results, lambda j: True), min_windows=38)
    assert any(d.phase == 2 for d in rig.detects), "never reached the run phase"


@cocotb.test()
async def detector_adaptive_switches_taps(dut):
    """adaptive mode drives tap_en: the correlator alternates 7- and 3-tap periods, the
    enabled taps still match the 7-tap model bit for bit, a short loss of lock marks
    its window invalid, and everything agrees with the model."""
    rig = Rig(dut)
    await rig.start()
    regs = Registers(mode="adaptive")
    lost = range(74, 76)                                  # dumps with lock = 0
    watch = TapWatch(dut)

    async def pre():
        await rig.cmd(P.detcfg(regs, run=True, adaptive=True))

    async def on_result(k):                               # applies from dump k + 1 on
        if k + 1 == lost.start:
            await rig.send(P.lock(False))
        elif k + 1 == lost.stop:
            await rig.send(P.lock(True))

    await run_e2e(dut, rig, prn=19, periods=100, rate=1, trickle=False, seed=23, pre=pre,
                  on_result=on_result, masked=True)
    await ClockCycles(dut.clk, 4000)
    assert {r.sum_en for r in rig.results} == {SEVEN, THREE}, {hex(r.sum_en) for r in rig.results}
    assert watch.changes >= 4 and watch.closest > 200, (watch.changes, watch.closest)
    outs = replay_model(regs, rig.results, lambda j: j not in lost)
    check_windows(rig, outs, min_windows=40)
    assert any(not d.window_ok for d in rig.detects if d.phase == 2), "lock loss not seen"
    assert any(d.window_mode7 for d in rig.detects) and any(not d.window_mode7 for d in rig.detects)


@cocotb.test()
async def detector_alarms_reach_the_host(dut):
    """Absurdly tight thresholds make the detector alarm: the alarm, CUSUM and trigger bits in
    DETECT frames equal the model's, the ACK status latches an alarm, and clearing the
    error flags clears the latch."""
    rig = Rig(dut)
    await rig.start()
    regs = Registers(h3=0.05, h7=0.05, suspect=0.02, hp=0.05, limit=0.5, mode="adaptive")

    async def pre():
        await rig.cmd(P.detcfg(regs, run=True, adaptive=False))

    await run_e2e(dut, rig, prn=13, periods=84, rate=1, trickle=False, seed=24, pre=pre)
    await ClockCycles(dut.clk, 4000)
    outs = replay_model(regs, rig.results, lambda j: True)
    check_windows(rig, outs, min_windows=40)
    assert any(d.alarm_shape for d in rig.detects) or any(d.alarm_power for d in rig.detects), \
        "thresholds were meant to force an alarm"
    assert any(d.exceed_shape for d in rig.detects)
    ack = await rig.cmd(P.ping())
    assert ack.alarm_latched
    await rig.cmd(P.ctrl(clr_err=True))
    ack = await rig.cmd(P.ping())
    assert not ack.alarm_latched


@cocotb.test()
async def detector_reload_uses_fresh_initial_taps(dut):
    """A second LOAD while the detector sits in 3-tap mode: the correlator must capture the
    detector's NEW initial tap set (7 taps), not the stale 3-tap one. This is why the detector
    reset is asserted one clock before load reaches the correlator."""
    rig = Rig(dut)
    await rig.start()
    regs = Registers(mode="adaptive")

    async def pre():
        await rig.cmd(P.detcfg(regs, run=True, adaptive=True))

    await run_e2e(dut, rig, prn=19, periods=97, rate=1, trickle=False, seed=23, pre=pre,
                  masked=True)
    await ClockCycles(dut.clk, 4000)
    assert rig.detects[-1].mode7 is False, "run did not end in 3-tap mode; adjust `periods`"
    rig.detects.clear()
    await run_e2e(dut, rig, prn=7, periods=4, rate=1, trickle=False, seed=25, masked=True)
    assert rig.results[0].sum_en == SEVEN, hex(rig.results[0].sum_en)


@cocotb.test()
async def detcfg_restart_and_bad_length(dut):
    """A wrong-length DETCFG is rejected without side effects; a valid one restarts the
    detector (no DETECT frames while it is off)."""
    rig = Rig(dut)
    await rig.start()
    bad = P.frame(P.DETCFG, bytes(14))
    ack = await rig.cmd(bad)
    assert ack.errors == ["length/type"]
    regs = Registers(mode="always3")
    ack = await rig.cmd(P.detcfg(regs, run=False))
    ack = await rig.cmd(P.ctrl(clr_err=True))
    ack = await rig.cmd(P.ping())
    assert ack.err == 0 and not ack.alarm_latched and rig.detects == []


def test_core_detector():
    from sim import run
    run("spoofguard_core", SOURCES, "test_core_detector",
        parameters={"BUF_AW": BUF_AW, "TIMEOUT_BITS": TIMEOUT_BITS, "DET_WIN": WIN,
                    "DET_SETTLE": SETTLE, "DET_SCAN": SCAN, "DET_DWELL": DWELL,
                    "DET_PERSIST": PERSIST})
