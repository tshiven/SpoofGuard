"""bringup_top: echo of every byte at real UART timing, and the button's 0x55."""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

CPB = 8
SOURCES = ["rtl/bringup_top.v", "rtl/uart_rx.v", "rtl/uart_tx.v"]


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.rst_btn.value, dut.uart_rx.value = 0, 1
    await ClockCycles(dut.clk, 40)
    got = []

    async def listen():
        while True:
            await FallingEdge(dut.uart_tx)
            await ClockCycles(dut.clk, CPB // 2)
            b = 0
            for k in range(8):
                await ClockCycles(dut.clk, CPB)
                b |= int(dut.uart_tx.value) << k
            await ClockCycles(dut.clk, CPB)
            got.append(b)
    cocotb.start_soon(listen())
    return got


@cocotb.test()
async def echo_back_to_back(dut):
    got = await start(dut)
    rng = random.Random(4)
    sent = [rng.randrange(256) for _ in range(50)] + [0x00, 0xFF, 0x55]
    for b in sent:     # one extra idle bit per byte: the echo has one holding byte, see bringup_top.v
        for bit in [0] + [(b >> k) & 1 for k in range(8)] + [1, 1]:
            dut.uart_rx.value = bit
            await ClockCycles(dut.clk, CPB)
    await ClockCycles(dut.clk, 20 * CPB)
    assert got == sent


@cocotb.test()
async def button_sends_0x55_once_and_debounces(dut):
    got = await start(dut)
    for _ in range(3):                               # a bouncing press
        dut.rst_btn.value = 1
        await ClockCycles(dut.clk, 20)
        dut.rst_btn.value = 0
        await ClockCycles(dut.clk, 20)
    dut.rst_btn.value = 1
    await ClockCycles(dut.clk, 60 * CPB)
    dut.rst_btn.value = 0
    await ClockCycles(dut.clk, 20 * CPB)
    assert got == [0x55], got


def test_bringup():
    from sim import run
    run("bringup_top", SOURCES, "test_bringup", parameters={"CLKS_PER_BIT": CPB})
