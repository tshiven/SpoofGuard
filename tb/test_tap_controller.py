"""tap_controller.v against the controller logic of hw_detector.HwDetector.

Random enter_run / run_update / trigger sequences in all three modes. Checks the
mode after every update: scans every SCAN run windows, DWELL windows after a
trigger (re-armed by each trigger), first run window always a scan, mode held
between updates."""
import os
import random

import pytest

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge

from sim import run


class Ref:
    def __init__(self, mode, scan, dwell):
        self.mode, self.scan, self.dwell_len = mode, scan, dwell
        self.enter()

    def enter(self):
        self.dwell, self.index, self.mode7 = 0, 0, self.mode != 0

    def update(self, trigger):
        self.dwell = self.dwell_len if trigger else max(self.dwell - 1, 0)
        self.index = (self.index + 1) % self.scan
        self.mode7 = {0: False, 1: True}.get(self.mode, self.dwell > 0 or self.index == 0)


@cocotb.test()
async def random_sequences(dut):
    scan, dwell = int(os.environ["PARAM_SCAN"]), int(os.environ["PARAM_DWELL"])
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    rng = random.Random(scan * 10 + dwell)
    for mode in (0, 1, 2, 3):
        ref = Ref(mode, scan, dwell)
        dut.mode_sel.value = mode
        dut.rst.value, dut.enter_run.value, dut.run_update.value, dut.trigger.value = 1, 0, 0, 0
        await ClockCycles(dut.clk, 2)
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        scans = 0
        for step in range(3000):
            r = rng.random()
            if r < 0.01:
                dut.enter_run.value = 1
                ref.enter()
            elif r < 0.6:
                trig = rng.random() < 0.15
                dut.run_update.value, dut.trigger.value = 1, int(trig)
                ref.update(trig)
                scans += ref.index == 0
            else:
                dut.trigger.value = rng.randint(0, 1)     # ignored without run_update
            await RisingEdge(dut.clk)
            await ReadOnly()
            assert int(dut.mode7.value) == int(ref.mode7), (mode, step)
            await FallingEdge(dut.clk)
            dut.enter_run.value = dut.run_update.value = 0
        assert scans > 10


@pytest.mark.parametrize("scan,dwell", [(10, 5), (4, 1), (16, 15)])
def test_tap_controller(scan, dwell):
    run("tap_controller", ["rtl/tap_controller.v"], "test_tap_controller",
        parameters={"SCAN": scan, "DWELL": dwell})
