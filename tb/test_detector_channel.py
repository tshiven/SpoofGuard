"""detector_channel.v (window_accum + sqm_engine + tap_controller) against the
bit-exact model python/hw_detector.HwDetector, window by window.

The bench plays accum_dump: a dump's sum_en is the tap_en captured at the previous
dump, so a new mode reaches the dumps one dump late, and disabled taps carry junk
that must never be read. After a window's last dump the next dump comes only 2047
clocks later (the shortest code period with sample_en every clock): the engine
must be done by then, or overrun would be set.

Compared per window: phase, validity, window and next tap mode, every metric X,
exceed/suspicion/CUSUM flags, both alarms, CUSUM U and D. Also checked: the engine
finishes within the 2047-clock budget, and overrun when dumps come too fast.
"""
import logging
import os
import random
import sys
from pathlib import Path

import numpy as np
import pytest

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge

from sim import ROOT, run

sys.path.insert(0, str(ROOT / "python"))
from hw_detector import SEVEN, THREE, HwDetector, Registers  # noqa: E402

GAP = 2047
SHAPE = np.array([0.06, 0.56, 0.87, 1.0, 0.87, 0.56, 0.06])
SOURCES = [f"rtl/{m}.v" for m in ("detector_channel", "window_accum", "sqm_engine",
                                   "tap_controller", "seq_mul", "seq_div", "seq_sqrt")]


def params():
    return {k: int(os.environ[f"PARAM_{k}"]) for k in
            ("WIN", "SETTLE", "SCAN", "DWELL", "PERSIST")}


def synthetic(n, seed, events=(), amp=60.0, noise=20.0):
    """Dumps with bit flips; events = (first dump, last dump, extra shape or 'weak')."""
    rng = np.random.default_rng(seed)
    bits = np.repeat(rng.choice([-1, 1], n // 20 + 1), 20)[:n]
    shape = np.tile(SHAPE, (n, 1)) * amp
    for start, end, extra in events:
        if isinstance(extra, str):
            shape[start:end] *= 0.0            # 'weak': only noise left
        else:
            shape[start:end] += amp * np.asarray(extra)
    return np.round(bits[:, None] * shape + rng.normal(0, noise, (n, 7))).astype(int)


class Bench:
    def __init__(self, dut, regs, seed=0):
        self.dut, self.p, self.regs = dut, params(), regs
        self.rng = random.Random(seed)
        self.results, self.xs, self.cycle = [], [], 0
        self.last_dump_cycle, self.worst_engine = 0, 0

    def model(self):
        p = self.p
        return HwDetector(self.regs, win=p["WIN"], settle=p["SETTLE"], scan=p["SCAN"],
                          dwell=p["DWELL"], persist=p["PERSIST"])

    async def reset(self):
        d, r = self.dut, self.regs
        d.rst.value = 1
        d.dump_valid.value = 0
        d.lock.value = 1
        d.mode_sel.value = r.mode
        d.h3_2.value, d.h7_2.value, d.s3_2.value, d.hp_2.value = r.h3_2, r.h7_2, r.s3_2, r.hp_2
        d.lim.value, d.p_min.value = r.lim, r.p_min
        d.power_trigger.value = int(r.power_trigger)
        await ClockCycles(d.clk, 3, rising=False)
        d.rst.value = 0
        self.en_active = SEVEN if r.mode != 0 else THREE

    async def monitor(self):
        d, xs = self.dut, []
        while True:
            await RisingEdge(d.clk)
            await ReadOnly()
            self.cycle += 1
            if int(d.x_strobe.value):
                xs.append((int(d.x_index.value), d.x_value.value.to_signed()))
            if int(d.window_done.value):
                self.worst_engine = max(self.worst_engine, self.cycle - self.last_dump_cycle)
                self.results.append(dict(
                    phase=int(d.phase.value), valid=bool(int(d.window_ok.value)),
                    mode7=bool(int(d.window_mode7.value)),
                    next_mode7=bool(int(d.mode7.value)),
                    exceed_shape=bool(int(d.exceed_shape.value)),
                    exceed_amp=bool(int(d.exceed_amp.value)),
                    suspect=bool(int(d.suspect.value)), half=bool(int(d.half.value)),
                    slow=bool(int(d.slow.value)),
                    alarm_shape=bool(int(d.alarm_shape.value)),
                    alarm_power=bool(int(d.alarm_power.value)),
                    U=int(d.cusum_u.value), D=int(d.cusum_d.value), X=xs))
                xs = []

    async def play(self, I, model, lock=None, gap=GAP):
        """Feed dumps; returns the model's expected results for them."""
        d, expected = self.dut, []
        for j, row in enumerate(I):
            await FallingEdge(d.clk)
            sum_en = self.en_active
            junk = [int(v) if sum_en >> k & 1 else self.rng.randint(-30000, 30000)
                    for k, v in enumerate(row)]
            # accum_dump captures tap_en at this dump: it becomes the next dump's sum_en
            self.en_active = int(d.tap_en.value)
            d.i_sum.value = sum((v & 0xFFFF) << (16 * k) for k, v in enumerate(junk))
            d.sum_en.value = sum_en
            ok = True if lock is None else bool(lock[j])
            d.lock.value = int(ok)
            d.dump_valid.value = 1
            r = model.feed(junk, sum_en, ok)
            await FallingEdge(d.clk)
            d.dump_valid.value = 0
            self.last_dump_cycle = self.cycle
            if r is not None:
                expected.append(r)
                await ClockCycles(d.clk, gap, rising=False)
            elif self.rng.random() < 0.2:
                await ClockCycles(d.clk, self.rng.randint(1, 4), rising=False)
        await ClockCycles(d.clk, GAP, rising=False)
        return expected

    def check(self, expected):
        got, self.results = self.results, []
        assert len(got) == len(expected), (len(got), len(expected))
        phases = {"settle": 0, "learn": 1, "run": 2}
        for w, (g, e) in enumerate(zip(got, expected)):
            want = dict(phase=phases[e["phase"]], valid=e["valid"], mode7=e["mode7"],
                        next_mode7=e["next_mode7"], exceed_shape=e["exceed_shape"],
                        exceed_amp=e["exceed_amp"], suspect=e["suspect"], half=e["half"],
                        slow=e["slow"], alarm_shape=e["alarm_shape"],
                        alarm_power=e["alarm_power"], U=e["U"], D=e["D"],
                        X=[(k, x) for k, x in enumerate(e["X"]) if x is not None])
            assert g == want, f"window {w}: got {g}\nwant {want}"
        assert int(self.dut.overrun.value) == 0
        self.dut._log.info(f"worst engine latency {self.worst_engine} clocks")
        assert self.worst_engine < GAP, self.worst_engine
        return got


def busy_regs(mode="adaptive", **kw):
    """Low thresholds so short synthetic runs exercise every path. p_min sits between
    a noise-only Prompt sum (~16 per dump) and a real one (~60 per dump)."""
    base = dict(h3=3.0, h7=3.2, suspect=2.0, hp=3.0, limit=6.0,
                p_min=30 * params()["WIN"], mode=mode)
    base.update(kw)
    return Registers(**base)


def events(win):
    """Run-phase events, in windows after settle + learning."""
    return lambda first: [
        (first + 6 * win, first + 14 * win, [0, 0, 0, 0, 0, 0, 0.5]),     # VL only: 3-tap blind
        (first + 20 * win, first + 30 * win, [0, 0.15, 0, 0, 0, -0.1, 0]),  # lopsided E-L
        (first + 34 * win, first + 36 * win, "weak"),       # two windows: tap switches shift alignment
        (first + 38 * win, first + 46 * win, [0, 0, 0, 0.6, 0, 0, 0]),      # power jump
    ]


async def scenario(dut, mode, seed):
    p = params()
    bench = Bench(dut, busy_regs(mode), seed)
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    cocotb.start_soon(bench.monitor())
    await bench.reset()
    win = p["WIN"]
    first = win * (p["SETTLE"] + 32)
    n = first + 52 * win
    I = synthetic(n, seed, events(win)(first))
    lock = np.ones(n, bool)
    lock[first + 17 * win + 3] = False                    # lock lost inside one window
    got = bench.check(await bench.play(I, bench.model(), lock))
    return got


@cocotb.test()
async def adaptive_all_paths(dut):
    """Scans, triggers, dwell, both alarms, CUSUM, a lock drop and a weak window."""
    if params()["WIN"] > 64:
        return
    got = await scenario(dut, "adaptive", 1)
    run_w = [g for g in got if g["phase"] == 2]
    assert sum(not g["valid"] for g in run_w) >= 2          # the lock drop and the weak window
    assert any(g["mode7"] for g in run_w) and any(not g["mode7"] for g in run_w)
    assert any(g["alarm_shape"] for g in run_w) and any(g["alarm_power"] for g in run_w)
    assert any(g["suspect"] for g in run_w) and any(not g["valid"] for g in run_w)


@cocotb.test()
async def fixed_modes(dut):
    if params()["WIN"] > 64:
        return
    for mode, seed in (("always3", 2), ("always7", 3)):
        got = await scenario(dut, mode, seed)
        assert all(g["mode7"] == (mode == "always7") for g in got if g["phase"] == 2)


@cocotb.test()
async def extremes_saturate_without_wrapping(dut):
    """Full-range dumps, a -32768 Prompt, tiny Prompts against huge E/L: metrics must
    saturate exactly as the model does, never wrap."""
    p = params()
    if p["WIN"] > 64:
        return
    bench = Bench(dut, busy_regs("always7", p_min=1), 4)
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    cocotb.start_soon(bench.monitor())
    await bench.reset()
    rng = np.random.default_rng(4)
    n = p["WIN"] * (p["SETTLE"] + 32 + 12)
    I = rng.integers(-32768, 32768, (n, 7))
    win, first = p["WIN"], p["WIN"] * (p["SETTLE"] + 32)
    for w in range(0, 12, 3):                              # whole windows of tiny Prompt
        I[first + w * win:first + (w + 1) * win, 3] = rng.integers(0, 2, win)
    I[first + 4 * win:first + 5 * win, 3] = -32768         # most negative Prompt
    exact = slice(first + 5 * win, first + 6 * win)         # delta E-L = 5.0 exactly:
    I[exact, 1], I[exact, 5], I[exact, 3] = 1000, -1000, 200   # between 2^18 and 2^19
    got = bench.check(await bench.play(I, bench.model()))
    xs = [x for g in got for _, x in g["X"]]
    assert max(xs) == (1 << 19) - 1 or min(xs) == -((1 << 19) - 1)
    run_w = [g for g in got if g["phase"] == 2]
    assert (0, 5 << 16) in run_w[5]["X"]                     # 5.0 in Q3.16, not saturated


@cocotb.test()
async def reset_and_reacquire(dut):
    """Reset mid-run (as a correlator load would): everything relearns from scratch."""
    p = params()
    if p["WIN"] > 64:
        return
    bench = Bench(dut, busy_regs("adaptive"), 5)
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    cocotb.start_soon(bench.monitor())
    for seed in (5, 6):
        await bench.reset()
        n = p["WIN"] * (p["SETTLE"] + 32 + 9) + 3     # ends mid-window
        bench.check(await bench.play(synthetic(n, seed), bench.model()))


@cocotb.test()
async def overrun_when_dumps_too_fast(dut):
    p = params()
    if p["WIN"] > 64:
        return
    bench = Bench(dut, busy_regs("always7"), 7)
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    await bench.reset()
    await bench.play(synthetic(p["WIN"] * (p["SETTLE"] + 2), 7), bench.model(), gap=0)
    assert int(dut.overrun.value) == 1


REAL = ROOT / "data" / "val_clean300_hw_prn13.npz"
REAL_ONLY_WIN1000 = int(os.environ.get("PARAM_WIN", "0")) == 1000
if REAL_ONLY_WIN1000 and not REAL.exists():
    logging.getLogger("cocotb").warning(
        "real_recording SKIPPED: TEXBAT-derived %s is missing (data/ is not in git)", REAL.name)


@cocotb.test(skip=not (REAL_ONLY_WIN1000 and REAL.exists()))
async def real_recording(dut):
    """45 s of real 2-bit TEXBAT tracking dumps (PRN 13), 1000-dump windows.
    Skipped for the small test windows, and when the TEXBAT-derived data is missing."""
    p = params()
    path = REAL
    with np.load(path) as f:
        I = f["I"][5000:5000 + 1000 * (p["SETTLE"] + 32 + 8)].astype(int)
    bench = Bench(dut, Registers(mode="adaptive", p_min=1000), 8)
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    cocotb.start_soon(bench.monitor())
    await bench.reset()
    got = bench.check(await bench.play(I, bench.model()))
    assert sum(g["phase"] == 2 for g in got) >= 7


@pytest.mark.parametrize("win,settle,scan,dwell,persist", [
    (16, 2, 4, 2, 2), (8, 0, 3, 1, 3), (1000, 5, 10, 5, 2)])
def test_detector_channel(win, settle, scan, dwell, persist):
    run("detector_channel", SOURCES, "test_detector_channel",
        parameters={"WIN": win, "SETTLE": settle, "SCAN": scan, "DWELL": dwell,
                    "PERSIST": persist})
