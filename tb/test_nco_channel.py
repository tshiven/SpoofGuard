"""Check rtl/nco_channel.v against hw_model.NcoChannel, clock by clock.

Spec: each sample_en produces exactly one out_valid pulse L = 1 clock later, and
during that pulse chip, epoch, code_phase, cos_out and sin_out all describe the
same sample: the state before that sample's NCO step.
"""
import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from hw_model import CODE_LEN, MASK32, NcoChannel, carr_fcw, code_fcw  # noqa: E402

SOURCES = ["rtl/nco_channel.v", "rtl/phase_acc.v", "rtl/ca_code_gen.v", "rtl/carrier_lut.v"]


class Bench:
    def __init__(self, dut):
        self.dut, self.model = dut, NcoChannel()
        self.pending = None      # expected outputs for the sample driven this clock
        self.samples = self.epochs = 0
        # what we drive, kept here: a value written to the DUT reads back as the
        # old one until the simulator next updates
        self.prn, self.cfcw, self.kfcw = 1, 0, 0

    async def start(self):
        d = self.dut
        cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
        d.rst.value, d.sample_en.value, d.load.value, d.prn.value = 1, 0, 0, 1
        d.code_fcw.value, d.carr_fcw.value = 0, 0
        await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        d.rst.value = 0

    async def clock(self, sample_en=0, load=0, prn=None, cfcw=None, kfcw=None):
        """Drive one clock. load and sample_en are never high together (spec)."""
        d = self.dut
        assert not (load and sample_en)
        d.sample_en.value, d.load.value = sample_en, load
        if prn is not None:
            d.prn.value = self.prn = prn
        if cfcw is not None:
            d.code_fcw.value = self.cfcw = cfcw
        if kfcw is not None:
            d.carr_fcw.value = self.kfcw = kfcw
        if load:
            self.model.load(self.prn)
        want = None
        if sample_en:
            want = self.model.sample(self.cfcw, self.kfcw)
        await RisingEdge(d.clk)
        await ReadOnly()
        valid = int(d.out_valid.value)
        assert valid == bool(sample_en), f"out_valid={valid} but sample_en was {sample_en}"
        if want:
            got = dict(chip=int(d.chip.value), epoch=int(d.epoch.value),
                       code_phase=int(d.code_phase.value),
                       chip_prev=int(d.chip_prev.value), chip_next=int(d.chip_next.value),
                       cos=d.cos_out.value.to_signed(), sin=d.sin_out.value.to_signed())
            assert got == want, f"sample {self.samples}: got {got}, want {want}"
            self.samples += 1
            self.epochs += want["epoch"]
        await FallingEdge(d.clk)


async def run_samples(bench, n, p_en, rng, doppler=None):
    for _ in range(n):
        await bench.clock(sample_en=int(rng.random() < p_en))


@cocotb.test()
async def back_to_back_samples(dut):
    """sample_en every clock for 2.5 code periods: chip, epoch and phases every sample."""
    b = Bench(dut)
    await b.start()
    await b.clock(load=1, prn=23, cfcw=code_fcw(1200), kfcw=carr_fcw(1200))
    for _ in range(5200):
        await b.clock(sample_en=1)
    assert b.epochs >= 2, f"only {b.epochs} epochs seen"


@cocotb.test()
async def random_gaps_negative_doppler(dut):
    """Random sample_en gaps with a negative Doppler."""
    b = Bench(dut)
    await b.start()
    await b.clock(load=1, prn=7, cfcw=code_fcw(-4300), kfcw=carr_fcw(-4300))
    rng = random.Random(2)
    await run_samples(b, 9000, 0.45, rng)
    assert b.epochs >= 1


@cocotb.test()
async def fcw_changes_mid_run(dut):
    """New FCWs every ~100 clocks (as the host loops would), including on sample clocks."""
    b = Bench(dut)
    await b.start()
    await b.clock(load=1, prn=13, cfcw=code_fcw(0), kfcw=carr_fcw(0))
    rng = random.Random(3)
    for _ in range(6000):
        kw = {}
        if rng.random() < 0.01:
            f = rng.uniform(-5000, 5000)
            kw = dict(cfcw=code_fcw(f), kfcw=carr_fcw(f))
        await b.clock(sample_en=int(rng.random() < 0.7), **kw)


@cocotb.test()
async def chip_every_sample(dut):
    """code_fcw near 2^32: a carry (chip_en) on almost every sample, back to back."""
    b = Bench(dut)
    await b.start()
    await b.clock(load=1, prn=30, cfcw=MASK32 - 12345, kfcw=carr_fcw(5000))
    for _ in range(2 * CODE_LEN + 50):
        await b.clock(sample_en=1)
    assert b.epochs >= 2


@cocotb.test()
async def reload_mid_run(dut):
    """Reload with a new PRN after a sample (with a carry in flight) and after a gap."""
    b = Bench(dut)
    await b.start()
    await b.clock(load=1, prn=3, cfcw=code_fcw(2000), kfcw=carr_fcw(2000))
    rng = random.Random(4)
    for prn in (19, 0, 32, 3):            # 0 is invalid -> PRN 1
        await run_samples(b, rng.randrange(300, 1500), 0.8, rng)
        await b.clock(load=1, prn=prn)    # directly after a sample clock at times
        await run_samples(b, 5, 1.0, rng)
    await run_samples(b, 2500, 1.0, rng)


def test_nco_channel():
    from sim import run
    run("nco_channel", SOURCES, "test_nco_channel")
