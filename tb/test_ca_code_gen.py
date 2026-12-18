"""Check rtl/ca_code_gen.v against the Python C/A code (python/ca_code.py).

Run with: python -m pytest tb -k ca_code
Rules being checked (from the module spec):
  - after `load`, chip = ca_code(prn)[0]; after k enabled clocks, ca_code(prn)[k % 1023]
  - chip_en low holds everything; load beats chip_en
  - epoch is high exactly while the current chip is the last (index 1022)
  - reset leaves no unknown (X/Z) values on the outputs, and epoch low
  - reset beats load and chip_en, and selects PRN 1 from chip 0
  - an invalid prn (0, 33..63) gives the PRN 1 code
Inputs change on the falling edge; outputs are read after the rising edge settles.
"""
import random
import sys
from pathlib import Path

import pytest

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from ca_code import TAPS, ca_code  # noqa: E402

RTL = ROOT / "rtl" / "ca_code_gen.v"
CODES = {prn: ca_code(prn) for prn in TAPS}


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst.value, dut.load.value, dut.chip_en.value, dut.prn.value = 1, 0, 0, 1
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst.value = 0


async def step(dut, load=0, chip_en=0, prn=None):
    """Set inputs for one clock, then return (chip, epoch) after the edge."""
    dut.load.value, dut.chip_en.value = load, chip_en
    if prn is not None:
        dut.prn.value = prn
    await RisingEdge(dut.clk)
    await ReadOnly()
    chip, epoch = dut.chip.value, dut.epoch.value
    assert chip.is_resolvable and epoch.is_resolvable, f"X/Z on outputs: chip={chip} epoch={epoch}"
    await FallingEdge(dut.clk)
    return int(chip), int(epoch)


async def expect(dut, prn, index, chip, epoch, why):
    want = CODES[prn][index % 1023]
    assert chip == want, f"PRN {prn}, chip {index}: got {chip}, want {want} ({why})"
    assert epoch == (index % 1023 == 1022), (
        f"PRN {prn}, chip {index}: epoch {epoch} but chip index is {index % 1023} ({why})")


@cocotb.test()
async def reset_is_clean(dut):
    await start(dut)
    await ReadOnly()
    assert dut.chip.value.is_resolvable and dut.epoch.value.is_resolvable
    assert int(dut.epoch.value) == 0, "epoch should be low after reset"


@cocotb.test()
async def every_prn_two_periods(dut):
    """All 32 codes, chip by chip, through one wrap so epoch is checked twice."""
    await start(dut)
    for prn in TAPS:
        chip, epoch = await step(dut, load=1, prn=prn)
        await expect(dut, prn, 0, chip, epoch, "right after load")
        for k in range(1, 2 * 1023 + 1):
            chip, epoch = await step(dut, chip_en=1)
            await expect(dut, prn, k, chip, epoch, "running")


@cocotb.test()
async def holds_when_not_enabled(dut):
    """chip_en follows a random pattern; only enabled clocks may advance."""
    await start(dut)
    rng = random.Random(1)
    prn, k = 7, 0
    chip, epoch = await step(dut, load=1, prn=prn)
    for _ in range(4000):
        en = rng.random() < 0.4
        chip, epoch = await step(dut, chip_en=int(en))
        k += en
        await expect(dut, prn, k, chip, epoch, f"chip_en was {int(en)}")


@cocotb.test()
async def load_wins_and_restarts(dut):
    """Reload mid-sequence (with chip_en also high) and switch PRN."""
    await start(dut)
    await step(dut, load=1, prn=3)
    for _ in range(500):
        await step(dut, chip_en=1)
    chip, epoch = await step(dut, load=1, chip_en=1, prn=19)  # load must win
    await expect(dut, 19, 0, chip, epoch, "load with chip_en high")
    for k in range(1, 1100):
        chip, epoch = await step(dut, chip_en=1)
        await expect(dut, 19, k, chip, epoch, "after reload")


@cocotb.test()
async def prn_input_is_latched(dut):
    """Changing prn without load must not change the running code."""
    await start(dut)
    await step(dut, load=1, prn=12)
    for k in range(1, 300):
        chip, epoch = await step(dut, chip_en=1, prn=(k % 32) + 1)
        await expect(dut, 12, k, chip, epoch, "prn input changed without load")


@cocotb.test()
async def invalid_prn_gives_prn1(dut):
    """prn 0 and 33..63 must produce the full PRN 1 code, with epoch."""
    await start(dut)
    for prn in (0, 33, 63):
        chip, epoch = await step(dut, load=1, prn=prn)
        await expect(dut, 1, 0, chip, epoch, f"loaded invalid prn {prn}")
        for k in range(1, 1024):
            chip, epoch = await step(dut, chip_en=1)
            await expect(dut, 1, k, chip, epoch, f"invalid prn {prn}")


@cocotb.test()
async def reset_mid_sequence(dut):
    """rst while running (with load and chip_en also high) restarts PRN 1 at chip 0."""
    await start(dut)
    await step(dut, load=1, prn=25)
    for _ in range(700):
        await step(dut, chip_en=1)
    dut.rst.value = 1
    chip, epoch = await step(dut, load=1, chip_en=1, prn=9)  # rst must win over both
    dut.rst.value = 0
    await expect(dut, 1, 0, chip, epoch, "rst with load and chip_en high")
    for k in range(1, 1100):
        chip, epoch = await step(dut, chip_en=1)
        await expect(dut, 1, k, chip, epoch, "after mid-sequence reset")


@cocotb.test()
async def epoch_spacing(dut):
    """With chip_en every 3rd clock, epoch rises every 1023 enables and lasts 3 clocks."""
    await start(dut)
    await step(dut, load=1, prn=30)
    rises, prev, enables = [], 0, 0
    for cycle in range(3 * 1023 * 3):
        en = int(cycle % 3 == 0)
        enables += en
        _, epoch = await step(dut, chip_en=en)
        if epoch and not prev:
            rises.append(enables)
        prev = epoch
    assert rises == [1022, 2045, 3068], f"epoch rose after {rises} enables"


@cocotb.test()
async def neighbours_every_prn(dut):
    """chip_prev / chip_next = the chips before / after the current one, for every
    PRN and every index, including right after load (prev = chip 1022) and at the
    wrap (next of chip 1022 = chip 0)."""
    await start(dut)
    for prn in TAPS:
        code = CODES[prn]
        await step(dut, load=1, prn=prn)
        for k in range(1, 1023 + 3):
            # step() returns at a falling edge, where the outputs are settled
            idx = (k - 1) % 1023
            got = (int(dut.chip_prev.value), int(dut.chip_next.value))
            want = (code[(idx - 1) % 1023], code[(idx + 1) % 1023])
            assert got == want, f"PRN {prn}, chip {idx}: (prev, next) = {got}, want {want}"
            await step(dut, chip_en=1)   # ends on a falling edge with inputs still set


@pytest.mark.skipif(not RTL.exists(), reason="rtl/ca_code_gen.v not written yet")
def test_ca_code_gen():
    from sim import run
    run("ca_code_gen", ["rtl/ca_code_gen.v"], "test_ca_code_gen")
