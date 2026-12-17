"""Check the simulator setup with a counter. Run with: python -m pytest tb"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly


@cocotb.test()
async def counts_and_holds(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst.value, dut.en.value = 1, 0
    await ClockCycles(dut.clk, 2)
    await FallingEdge(dut.clk)        # change inputs away from the rising edge
    dut.rst.value, dut.en.value = 0, 1
    await ClockCycles(dut.clk, 300)   # 300 rising edges with en = 1: wraps past 255
    await ReadOnly()                  # wait until this edge's updates have landed
    assert int(dut.count.value) == 300 % 256
    await FallingEdge(dut.clk)
    dut.en.value = 0
    await ClockCycles(dut.clk, 5)
    await ReadOnly()
    assert int(dut.count.value) == 300 % 256  # held


def test_smoke():
    from sim import run
    run("smoke_counter", ["tb/smoke/smoke_counter.v"], "test_smoke")
