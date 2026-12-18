"""rtl/accum_dump.v against hw_model.AccumDump, at (N=7, AW=16) and (N=3, AW=8).

Checked every clock: dump_valid, and on a dump the sums and sum_en; en_active
always. Inputs cover the full 5-bit range (-16..15), not just the mixer's +-9.
"""
import os
import random
import sys
from pathlib import Path

import pytest

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from hw_model import AccumDump, wrap  # noqa: E402

PARAMS = [(7, 16), (3, 8)]


def params():
    return int(os.environ["PARAM_N"]), int(os.environ["PARAM_AW"])


def unpack(value, n, aw):
    return [wrap(value >> (k * aw), aw) for k in range(n)]


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.n, self.aw = params()
        self.all = (1 << self.n) - 1
        self.model = AccumDump(self.n, self.aw, self.all)
        self.dumps = 0

    async def start(self, tap_en=None):
        d = self.dut
        tap_en = self.all if tap_en is None else tap_en
        cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
        d.rst.value, d.in_valid.value, d.dump.value = 1, 0, 0
        d.i_in.value = d.q_in.value = d.tap_chip.value = 0
        d.tap_en.value = tap_en
        await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        d.rst.value = 0
        self.model.reset(tap_en)

    async def clock(self, valid, i, q, chips, tap_en, dump, rst=0):
        d = self.dut
        d.rst.value, d.in_valid.value, d.i_in.value, d.q_in.value = rst, valid, i, q
        d.tap_chip.value = sum(c << k for k, c in enumerate(chips))
        d.tap_en.value, d.dump.value = tap_en, dump
        want = None
        if rst:
            self.model.reset(tap_en)
        elif valid:
            want = self.model.clock(i, q, chips, tap_en, dump)
        await RisingEdge(d.clk)
        await ReadOnly()
        assert int(d.dump_valid.value) == (want is not None), "dump_valid wrong"
        assert int(d.en_active.value) == self.model.en, "en_active wrong"
        if want:
            got = (unpack(int(d.i_sum.value), self.n, self.aw),
                   unpack(int(d.q_sum.value), self.n, self.aw), int(d.sum_en.value))
            assert got == want, f"dump {self.dumps}: got {got}, want {want}"
            self.last = got
            self.dumps += 1
        await FallingEdge(d.clk)


@cocotb.test()
async def random_traffic(dut):
    """Random valid gaps, values, chips, tap_en changes at any time, dumps, resets."""
    b = Bench(dut)
    await b.start()
    rng = random.Random(b.n * 100 + b.aw)
    tap_en = b.all
    for _ in range(20000):
        if rng.random() < 0.02:
            tap_en = rng.randrange(b.all + 1)
        await b.clock(valid=int(rng.random() < 0.7), i=rng.randrange(-16, 16),
                      q=rng.randrange(-16, 16),
                      chips=[rng.randrange(2) for _ in range(b.n)], tap_en=tap_en,
                      dump=int(rng.random() < 0.01), rst=int(rng.random() < 0.0005))
    assert b.dumps > 50


@cocotb.test()
async def dump_on_back_to_back_samples(dut):
    """Dumps on consecutive samples: 1-sample periods, nothing lost or doubled."""
    b = Bench(dut)
    await b.start()
    for k in range(40):
        await b.clock(1, (k % 31) - 15, 15 - (k % 31), [k & 1] * b.n, b.all, dump=1)
    assert b.dumps == 40


@cocotb.test()
async def disabled_taps_hold(dut):
    """A disabled tap's accumulator must not change at all (no toggling)."""
    b = Bench(dut)
    await b.start()
    for _ in range(20):
        await b.clock(1, 5, -3, [0] * b.n, b.all, 0)
    keep = 0b1                                       # only tap 0 next period
    await b.clock(1, 1, 1, [0] * b.n, keep, dump=1)
    held = int(b.dut.i_acc.value) >> b.aw            # taps 1..n-1
    for _ in range(50):
        await b.clock(1, 7, 7, [1] * b.n, b.all, 0)  # tap_en input changes, not active yet
        assert int(b.dut.i_acc.value) >> b.aw == held, "disabled accumulator changed"
    await b.clock(1, 0, 0, [0] * b.n, b.all, dump=1)  # disabled taps report 0


@cocotb.test()
async def limits(dut):
    """Largest sums: (2^(AW-1) - 1) // 9 samples of +-9 must not wrap with AW bits;
    then, with full-range -16, the sum wraps exactly like two's complement."""
    b = Bench(dut)
    await b.start()
    n = (2 ** (b.aw - 1) - 1) // 9
    for sign in (1, -1):
        for _ in range(n):
            await b.clock(1, 9 * sign, -9 * sign, [0] * b.n, b.all, 0)
        await b.clock(1, 0, 0, [0] * b.n, b.all, dump=1)
        # absolute check (the model wraps too, so agreeing with it is not enough)
        assert b.last[0] == [9 * sign * n] * b.n and b.last[1] == [-9 * sign * n] * b.n, \
            f"sum of {n} x {9 * sign} wrapped: {b.last[0]}" 
    # beyond the limit: wraps (documented), model and RTL must still agree
    for _ in range(n + 5):
        await b.clock(1, -16, 15, [0, 1] * (b.n // 2) + [0] * (b.n % 2), b.all, 0)
    await b.clock(1, 0, 0, [0] * b.n, b.all, dump=1)


@pytest.mark.parametrize("n,aw", PARAMS)
def test_accum_dump(n, aw):
    from sim import run
    run("accum_dump", ["rtl/accum_dump.v"], "test_accum_dump", parameters={"N": n, "AW": aw})
