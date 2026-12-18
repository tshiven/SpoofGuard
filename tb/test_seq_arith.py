"""seq_mul, seq_div and seq_sqrt against Python integers: edge cases at the full
widths sqm_engine uses, then random operands. Each result must appear exactly
when done pulses, after the documented number of clocks."""
import random
from math import isqrt

import pytest

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge

from sim import run

AW, BW, NW, DW, SQW = 46, 25, 43, 27, 46


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst.value = 1
    dut.start.value = 0
    await ClockCycles(dut.clk, 2)
    await FallingEdge(dut.clk)
    dut.rst.value = 0


async def compute(dut, inputs, latency):
    """Start one operation; return (result signal value, clocks until done)."""
    await FallingEdge(dut.clk)
    for name, value in inputs.items():
        getattr(dut, name).value = value
    dut.start.value = 1
    await FallingEdge(dut.clk)
    dut.start.value = 0
    clocks = 0
    while True:
        await RisingEdge(dut.clk)
        await ReadOnly()
        clocks += 1
        if int(dut.done.value):
            return clocks
        assert clocks <= latency + 1, "done never came"


def mul_cases(rng):
    top_a, top_b = (1 << AW) - 1, (1 << BW) - 1
    edge = [(0, 0), (top_a, top_b), (top_a, 1), (1, top_b), (top_a, 0), ((1 << 40), (1 << 16) - 1)]
    return edge + [(rng.getrandbits(rng.randint(1, AW)), rng.getrandbits(rng.randint(1, BW)))
                   for _ in range(2000)]


@cocotb.test()
async def multiply(dut):
    if "mul" not in dut._name:
        return
    await setup(dut)
    for a, b in mul_cases(random.Random(1)):
        clocks = await compute(dut, {"a": a, "b": b}, BW)
        assert int(dut.p.value) == a * b, (a, b)
        assert clocks == BW


@cocotb.test()
async def divide(dut):
    if "div" not in dut._name:
        return
    await setup(dut)
    rng = random.Random(2)
    top_n, top_d = (1 << NW) - 1, (1 << DW) - 1
    cases = [(0, 1), (top_n, 1), (top_n, top_d), (top_d, top_d), (top_d - 1, top_d),
             ((1 << 42), 3)]
    # the engine's real use: |N| << 16 over 2 S_P, quotient just below 2^19
    for _ in range(300):
        d = rng.randint(1, (1 << 26) - 1)
        n = min((8 * d - 1), (1 << 27) - 1) << 16
        cases.append((n, d))
    cases += [(rng.getrandbits(rng.randint(1, NW)), rng.randint(1, top_d)) for _ in range(2000)]
    for n, d in cases:
        clocks = await compute(dut, {"n": n, "d": d}, NW)
        assert int(dut.q.value) == n // d, (n, d)
        assert clocks == NW


@cocotb.test()
async def square_root(dut):
    if "sqrt" not in dut._name:
        return
    await setup(dut)
    rng = random.Random(3)
    top = (1 << SQW) - 1
    cases = [0, 1, 2, 3, 4, top, top - 1, (1 << 44), (1 << 44) - 1]
    cases += [k * k for k in (rng.getrandbits(23) for _ in range(300))]
    cases += [k * k - 1 for k in (rng.randint(1, (1 << 23) - 1) for _ in range(300))]
    cases += [rng.getrandbits(rng.randint(1, SQW)) for _ in range(2000)]
    for x in cases:
        clocks = await compute(dut, {"x": x}, SQW // 2)
        assert int(dut.r.value) == isqrt(x), x
        assert clocks == SQW // 2


@pytest.mark.parametrize("top,params", [
    ("seq_mul", {"AW": AW, "BW": BW}), ("seq_div", {"NW": NW, "DW": DW}),
    ("seq_sqrt", {"W": SQW})])
def test_seq_arith(top, params):
    run(top, [f"rtl/{top}.v"], "test_seq_arith", parameters=params)
