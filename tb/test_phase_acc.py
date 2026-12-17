"""Check rtl/phase_acc.v against a Python phase accumulator, at several widths W.

Run with: python -m pytest tb -k phase_acc
Rules being checked (from the module spec):
  - rst: phase = 0, carry = 0 (beats en)
  - en high: phase <- (phase + fcw) mod 2^W, carry = 1 if that addition wrapped
  - en low: phase holds, carry = 0 (carry is a one-clock pulse per wrap)
  - a new fcw is used by the next enabled step
Inputs change on the falling edge; outputs are read after the rising edge settles.
"""
import os
import random

import pytest

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

WIDTHS = [3, 8, 32]


class PhaseAcc:
    """Reference model: the state after each rising edge."""

    def __init__(self, w):
        self.w, self.mask = w, (1 << w) - 1
        self.phase, self.carry = 0, 0

    def clock(self, rst, en, fcw):
        if rst:
            self.phase, self.carry = 0, 0
        elif en:
            total = self.phase + fcw
            self.phase, self.carry = total & self.mask, total >> self.w
        else:
            self.carry = 0
        return self.phase, self.carry


def width():
    return int(os.environ["PARAM_W"])


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst.value, dut.en.value, dut.fcw.value = 1, 0, 0
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst.value = 0
    model = PhaseAcc(width())
    model.clock(1, 0, 0)
    return model


async def step(dut, model, en=0, fcw=0, rst=0, why=""):
    """Drive one clock on the DUT and the model; compare the outputs after the edge."""
    dut.rst.value, dut.en.value, dut.fcw.value = rst, en, fcw
    want = model.clock(rst, en, fcw)
    await RisingEdge(dut.clk)
    await ReadOnly()
    assert dut.phase.value.is_resolvable and dut.carry.value.is_resolvable, "X/Z on outputs"
    got = (int(dut.phase.value), int(dut.carry.value))
    assert got == want, (f"W={model.w} rst={rst} en={en} fcw={fcw}: got (phase, carry) "
                         f"{got}, want {want} ({why})")
    await FallingEdge(dut.clk)
    return got


@cocotb.test()
async def reset_is_clean(dut):
    model = await start(dut)
    await ReadOnly()
    assert (int(dut.phase.value), int(dut.carry.value)) == (0, 0)
    await FallingEdge(dut.clk)
    await step(dut, model, en=0, fcw=5, why="idle after reset")


@cocotb.test()
async def reset_beats_enable(dut):
    """rst with en high, on the very clock that would have wrapped."""
    model = await start(dut)
    top = model.mask
    await step(dut, model, en=1, fcw=top, why="phase -> max")
    await step(dut, model, en=1, fcw=1, rst=1, why="rst on a wrapping step")
    assert model.phase == 0 and model.carry == 0
    await step(dut, model, en=1, fcw=3, why="runs again after reset")


@cocotb.test()
async def zero_fcw(dut):
    """fcw = 0 never moves the phase and never carries."""
    model = await start(dut)
    await step(dut, model, en=1, fcw=model.mask // 3, why="move off zero")
    for _ in range(50):
        await step(dut, model, en=1, fcw=0, why="fcw = 0")


@cocotb.test()
async def max_fcw_consecutive_carries(dut):
    """fcw = 2^W - 1 steps backwards by 1: carry on every step except from phase 0."""
    model = await start(dut)
    run = 0
    for _ in range(40):
        before = model.phase
        _, c = await step(dut, model, en=1, fcw=model.mask, why="max fcw")
        assert c == (before != 0), f"carry {c} on a step from phase {before}"
        run = run + 1 if c else 0
    assert run >= min(7, model.mask - 1), "expected back-to-back carries"


@cocotb.test()
async def half_scale_alternates(dut):
    """fcw = 2^(W-1): carry on every second step, landing exactly on 0 (exact wrap)."""
    model = await start(dut)
    for _ in range(40):
        await step(dut, model, en=1, fcw=1 << (model.w - 1), why="half scale")


@cocotb.test()
async def carry_is_one_clock_pulse(dut):
    """A wrap followed by en low: carry must drop on the next clock, phase must hold."""
    model = await start(dut)
    await step(dut, model, en=1, fcw=model.mask, why="to max")
    _, c = await step(dut, model, en=1, fcw=1, why="exact wrap to 0")
    assert c == 1
    for _ in range(5):
        _, c = await step(dut, model, en=0, fcw=model.mask, why="en low after a wrap")
        assert c == 0


@cocotb.test()
async def random_enable_and_fcw(dut):
    """Random en, rst and fcw changes (including 0 and max) against the model."""
    model = await start(dut)
    rng = random.Random(width())
    fcw = rng.getrandbits(model.w)
    for _ in range(20000):
        r = rng.random()
        if r < 0.05:
            fcw = rng.choice([0, model.mask, 1, 1 << (model.w - 1), rng.getrandbits(model.w)])
        await step(dut, model, en=int(rng.random() < 0.6), fcw=fcw,
                   rst=int(rng.random() < 0.002), why="random run")


@cocotb.test()
async def code_rate_exact(dut):
    """W = 32 only: fcw = 1023 * 2^21 gives exactly 1023 carries per 2048 enables."""
    if width() != 32:
        return
    model = await start(dut)
    fcw = 1023 << 21
    carries = 0
    for _ in range(4 * 2048):
        carries += (await step(dut, model, en=1, fcw=fcw, why="code rate"))[1]
    assert carries == 4 * 1023, f"{carries} carries in 8192 enables"
    assert int(dut.phase.value) == 0, "phase must return to 0 after 4 * 2048 steps"


@pytest.mark.parametrize("w", WIDTHS)
def test_phase_acc(w):
    from sim import run
    run("phase_acc", ["rtl/phase_acc.v"], "test_phase_acc", parameters={"W": w})
