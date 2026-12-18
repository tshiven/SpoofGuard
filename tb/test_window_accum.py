"""window_accum.v against a reference built from hw_detector.HwDetector.feed.

Random dumps over the full 16-bit range (including -32768 Prompt), random sum_en
(so dumps missing needed taps must be skipped), random lock drops, need7 changed
only at window boundaries as the controller does, junk in disabled taps, and
engine_busy pulses (dumps then dropped, overrun set)."""
import os
import random
import sys
from pathlib import Path

import pytest

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge

from sim import run

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from hw_detector import SEVEN, THREE  # noqa: E402

SW, AW = 26, 16


def signed(v, bits):
    v &= (1 << bits) - 1
    return v - (1 << bits) if v >> (bits - 1) else v


@cocotb.test()
async def random_dumps(dut):
    win = int(os.environ["PARAM_WIN"])
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    rng = random.Random(win)
    dut.rst.value = 1
    dut.dump_valid.value = dut.lock.value = dut.need7.value = dut.engine_busy.value = 0
    await ClockCycles(dut.clk, 2)
    await FallingEdge(dut.clk)
    dut.rst.value = 0
    need7, acc, n, lock_ok, overrun, windows = False, [0] * 7, 0, True, False, 0
    for step in range(win * 300):
        I = [rng.randint(-32768, 32767) if rng.random() < 0.02 else rng.randint(-18441, 18441)
             for _ in range(7)]
        sum_en = rng.choice([SEVEN, THREE, THREE | 1, SEVEN & ~(1 << 3), SEVEN, THREE])
        lock = rng.random() > 0.01
        busy = rng.random() < 0.02
        packed = sum((v & 0xFFFF) << (16 * k) for k, v in enumerate(I))
        dut.i_sum.value, dut.sum_en.value = packed, sum_en
        dut.lock.value, dut.need7.value, dut.engine_busy.value = int(lock), int(need7), int(busy)
        dut.dump_valid.value = 1
        need = SEVEN if need7 else THREE
        expect = None
        if busy:
            overrun = True
        elif sum_en & need == need:
            sign = -1 if I[3] < 0 else 1
            acc = [a + sign * I[k] if need >> k & 1 else 0 for k, a in enumerate(acc)]
            lock_ok &= lock
            n += 1
            if n == win:
                expect = (acc, lock_ok, need7)
                acc, n, lock_ok = [0] * 7, 0, True
        await RisingEdge(dut.clk)
        await ReadOnly()
        assert int(dut.overrun.value) == int(overrun)
        assert int(dut.win_done.value) == int(expect is not None), step
        if expect:
            got = [signed(int(dut.win_s.value) >> (SW * k), SW) for k in range(7)]
            assert got == expect[0], step
            assert int(dut.win_lock_ok.value) == int(expect[1])
            assert int(dut.win_mode7.value) == int(expect[2])
            windows += 1
            need7 = rng.random() < 0.5           # the controller decides at the boundary
        await FallingEdge(dut.clk)
        dut.dump_valid.value = 0
        if rng.random() < 0.3:
            await ClockCycles(dut.clk, rng.randint(1, 3), rising=False)
    assert windows > 50


@pytest.mark.parametrize("win", [1, 7, 64])
def test_window_accum(win):
    run("window_accum", ["rtl/window_accum.v"], "test_window_accum", parameters={"WIN": win})
