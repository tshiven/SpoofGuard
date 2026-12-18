"""rtl/correlator_channel.v (NCO -> mixer -> taps -> accumulate/dump) against
hw_model.CorrelatorChannel, clock by clock, including the pipeline timing:

  sample_en at clock c  -> NCO step at edge c, accumulate at edge c + 2,
  dump (if that sample starts a period) visible after edge c + 2.
  load or rst at edge t clears everything and drops samples from clocks t-2, t-1.
  tap_en is captured at load/rst and on the dump sample (edge c + 2).
"""
import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from hw_model import (CorrelatorChannel, NcoChannel, SEVEN_TAP, THREE_TAP, carr_fcw,  # noqa: E402
                      code_fcw, encode_sample, wrap)

AW = 16
SOURCES = ["rtl/correlator_channel.v", "rtl/nco_channel.v", "rtl/phase_acc.v",
           "rtl/ca_code_gen.v", "rtl/carrier_lut.v", "rtl/carrier_mixer.v",
           "rtl/tap_select.v", "rtl/accum_dump.v"]


class Bench:
    def __init__(self, dut):
        self.dut, self.model = dut, CorrelatorChannel(1, AW, SEVEN_TAP)
        self.cycle, self.pipe, self.dumps = 0, [], []
        self.prn, self.cfcw, self.kfcw, self.tap_en = 1, 0, 0, SEVEN_TAP
        self.quarters = set()

    async def start(self):
        d = self.dut
        cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
        d.rst.value, d.sample_en.value, d.load.value, d.prn.value = 1, 0, 0, 1
        d.sample_i.value = d.sample_q.value = 0
        d.code_fcw.value = d.carr_fcw.value = 0
        d.tap_en.value = SEVEN_TAP
        await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        d.rst.value = 0

    async def clock(self, sample=None, load=0, rst=0, prn=None, fcw=None, tap_en=None):
        """sample: (i_bits, q_bits) to send this clock, or None."""
        d = self.dut
        if prn is not None:
            d.prn.value = self.prn = prn
        if fcw is not None:
            self.cfcw, self.kfcw = fcw
            d.code_fcw.value, d.carr_fcw.value = fcw
        if tap_en is not None:
            d.tap_en.value = self.tap_en = tap_en
        d.load.value, d.rst.value = load, rst
        d.sample_en.value = int(sample is not None)
        if sample is not None:
            d.sample_i.value, d.sample_q.value = sample

        t, want = self.cycle, None
        if load or rst:
            self.pipe = []   # everything in flight (clocks t-2, t-1) is dropped
            self.model.load(self.prn if load else 1, self.tap_en)
        else:
            if self.pipe and self.pipe[0][0] == t - 2:
                _, i, q, o = self.pipe.pop(0)
                want = self.model.accumulate(i, q, o, self.tap_en)
                self.quarters.add(o["code_phase"] >> 30)
        if sample is not None and not (load or rst):
            self.pipe.append((t, *sample, self.model.nco_step(self.cfcw, self.kfcw)))

        await RisingEdge(d.clk)
        await ReadOnly()
        valid = int(d.dump_valid.value)
        assert valid == (want is not None), f"cycle {t}: dump_valid={valid}, expected {want is not None}"
        if want:
            got = ([wrap(int(d.i_sum.value) >> (k * AW), AW) for k in range(7)],
                   [wrap(int(d.q_sum.value) >> (k * AW), AW) for k in range(7)],
                   int(d.sum_en.value))
            assert got == want, f"dump {len(self.dumps)} (cycle {t}): got {got}, want {want}"
            self.dumps.append(got)
        self.cycle += 1
        await FallingEdge(d.clk)


def rand_sample(rng):
    return rng.randrange(4), rng.randrange(4)


async def drain(b, clocks=3):
    for _ in range(clocks):
        await b.clock()


@cocotb.test()
async def consecutive_samples(dut):
    """sample_en every clock, random data, 3+ code periods, all 7 taps."""
    b = Bench(dut)
    await b.start()
    f = 1500
    await b.clock(load=1, prn=23, fcw=(code_fcw(f), carr_fcw(f)))
    rng = random.Random(10)
    for _ in range(3 * 2048 + 100):
        await b.clock(rand_sample(rng))
    await drain(b)
    assert len(b.dumps) == 3 and b.quarters == {0, 1, 2, 3}


@cocotb.test()
async def gaps_negative_doppler(dut):
    """Random gaps, -3700 Hz."""
    b = Bench(dut)
    await b.start()
    f = -3700
    await b.clock(load=1, prn=6, fcw=(code_fcw(f), carr_fcw(f)))
    rng = random.Random(11)
    while len(b.dumps) < 3:
        await b.clock(rand_sample(rng) if rng.random() < 0.5 else None)


@cocotb.test()
async def tap_mode_switching(dut):
    """tap_en flips between 3- and 7-tap mode at random clocks; each period must use
    the set captured at its start, and disabled taps must dump 0."""
    b = Bench(dut)
    await b.start()
    await b.clock(load=1, prn=10, fcw=(code_fcw(800), carr_fcw(800)), tap_en=THREE_TAP)
    rng = random.Random(12)
    mode = THREE_TAP
    while len(b.dumps) < 6:
        if rng.random() < 0.002:
            mode = SEVEN_TAP if mode == THREE_TAP else THREE_TAP
        await b.clock(rand_sample(rng) if rng.random() < 0.8 else None, tap_en=mode)
    modes = {d[2] for d in b.dumps}
    assert modes == {THREE_TAP, SEVEN_TAP}, f"only saw modes {modes}"
    for i, q, en in b.dumps:
        for k in range(7):
            if not (en >> k) & 1:
                assert i[k] == q[k] == 0


@cocotb.test()
async def load_and_reset_mid_period(dut):
    """load right after samples (pipeline must be dropped), PRN changes, a reset."""
    b = Bench(dut)
    await b.start()
    rng = random.Random(13)
    await b.clock(load=1, prn=3, fcw=(code_fcw(2500), carr_fcw(2500)))
    for prn in (19, 0, 32):                    # 0 is invalid -> PRN 1
        for _ in range(rng.randrange(200, 2600)):
            await b.clock(rand_sample(rng))
        await b.clock(load=1, prn=prn)          # directly after a sample clock
    for _ in range(1500):
        await b.clock(rand_sample(rng))
    await b.clock(rst=1)
    for _ in range(2 * 2048 + 50):
        await b.clock(rand_sample(rng))
    await drain(b)
    assert len(b.dumps) >= 2   # two full periods after the reset, at least


@cocotb.test()
async def correlation_peak(dut):
    """A clean copy of the code (zero Doppler) as the input: bit-exact as always,
    and the physical shape: |P| > |EM|,|LM| > |E|,|L| > |VE|,|VL|."""
    b = Bench(dut)
    await b.start()
    f = code_fcw(0)
    await b.clock(load=1, prn=13, fcw=(f, 0))
    sig = NcoChannel(13)                         # signal generator, aligned with the channel
    rng = random.Random(14)
    for _ in range(2 * 2048 + 10):
        chip = sig.sample(f, 0)["chip"]
        value = -3 if chip else 3
        if rng.random() < 0.2:                   # some noise: flipped magnitude
            value = -1 if chip else 1
        await b.clock((encode_sample(value), encode_sample(rng.choice((-1, 1)))))
    await drain(b)
    i = b.dumps[-1][0]
    ve, e, em, p, lm, l, vl = (abs(x) for x in i)
    assert p > max(em, lm) > max(e, l) > max(ve, vl), f"I sums {i}"


def test_correlator_channel():
    from sim import run
    run("correlator_channel", SOURCES, "test_correlator_channel", parameters={"AW": AW})
