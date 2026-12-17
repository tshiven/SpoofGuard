"""Check rtl/carrier_mixer.v against hw_model.mix: every input combination, plus the
valid/side-band pipeline with gaps and reset."""
import itertools
import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from hw_model import decode_sample, mix  # noqa: E402

SB = 8
LEVELS = [-2, -1, 1, 2]


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst.value, dut.in_valid.value = 1, 0
    dut.i_in.value = dut.q_in.value = dut.cos_in.value = dut.sin_in.value = 0
    dut.side_in.value = 0
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst.value = 0


async def drive(dut, valid, i, q, c, s, side):
    dut.in_valid.value, dut.i_in.value, dut.q_in.value = valid, i, q
    dut.cos_in.value, dut.sin_in.value, dut.side_in.value = c, s, side
    await RisingEdge(dut.clk)
    await ReadOnly()
    out = (int(dut.out_valid.value), dut.i_out.value.to_signed(),
           dut.q_out.value.to_signed(), int(dut.side_out.value))
    await FallingEdge(dut.clk)
    return out


@cocotb.test()
async def every_combination(dut):
    """All 4 x 4 sample codes x all 4 x 4 cos/sin levels (including +-2/+-2, which the
    LUT never produces, to prove the width margin)."""
    await start(dut)
    for n, (i, q, c, s) in enumerate(itertools.product(range(4), range(4), LEVELS, LEVELS)):
        valid, io, qo, side = await drive(dut, 1, i, q, c, s, n % (1 << SB))
        want = mix(decode_sample(i), decode_sample(q), c, s)
        assert valid == 1 and (io, qo) == want, f"i={i} q={q} cos={c} sin={s}: got {(io, qo)}, want {want}"
        assert side == n % (1 << SB)


@cocotb.test()
async def holds_and_resets(dut):
    """Outputs hold while in_valid is low; out_valid follows in_valid by 1 clock; reset clears."""
    await start(dut)
    rng = random.Random(5)
    last = (0, 0, 0)
    for _ in range(3000):
        v = int(rng.random() < 0.5)
        i, q, c, s = rng.randrange(4), rng.randrange(4), rng.choice(LEVELS), rng.choice(LEVELS)
        side = rng.randrange(1 << SB)
        got = await drive(dut, v, i, q, c, s, side)
        if v:
            last = (*mix(decode_sample(i), decode_sample(q), c, s), side)
        assert got == (v, *last), f"valid={v}: got {got}, want {(v, *last)}"
    dut.rst.value = 1
    got = await drive(dut, 1, 3, 3, 2, 2, 255)
    assert got == (0, 0, 0, 0), f"reset did not win: {got}"


def test_carrier_mixer():
    from sim import run
    run("carrier_mixer", ["rtl/carrier_mixer.v"], "test_carrier_mixer", parameters={"SB": SB})
