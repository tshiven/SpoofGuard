"""uart_tx -> uart_rx loopback plus line-level fault injection (tb/uart_tb.v)."""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

CPB = 8
SOURCES = ["rtl/uart_tx.v", "rtl/uart_rx.v", "tb/uart_tb.v"]


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst.value, dut.tx_valid.value, dut.tx_data.value = 1, 0, 0
    dut.force_en.value, dut.force_val.value = 0, 1
    await ClockCycles(dut.clk, 3)
    await FallingEdge(dut.clk)
    dut.rst.value = 0
    await ClockCycles(dut.clk, 2)
    await FallingEdge(dut.clk)   # drive inputs away from the rising edge (no race)


class Monitor:
    """Collects rx bytes and frame errors every clock."""
    def __init__(self, dut):
        self.bytes, self.errs = [], 0
        cocotb.start_soon(self.run(dut))

    async def run(self, dut):
        while True:
            await RisingEdge(dut.clk)
            if int(dut.rx_valid.value):
                self.bytes.append(int(dut.rx_data.value))
            if int(dut.rx_frame_err.value):
                self.errs += 1


async def send_line(dut, byte, cpb=CPB, stop=1):
    """Bit-bang one frame on the forced line; cpb != CPB mimics a baud mismatch."""
    dut.force_en.value = 1
    for b in [0] + [(byte >> k) & 1 for k in range(8)] + [stop]:
        dut.force_val.value = b
        await ClockCycles(dut.clk, cpb)
    dut.force_val.value = 1


async def tx_byte(dut, byte):
    while not int(dut.tx_ready.value):
        await FallingEdge(dut.clk)
    dut.tx_data.value, dut.tx_valid.value = byte, 1
    await FallingEdge(dut.clk)
    dut.tx_valid.value = 0


@cocotb.test()
async def loopback_back_to_back(dut):
    """300 random bytes sent as fast as the transmitter allows arrive unchanged."""
    await setup(dut)
    mon, rng = Monitor(dut), random.Random(1)
    sent = [rng.randrange(256) for _ in range(300)] + [0x00, 0xFF, 0xA5]
    for b in sent:
        await tx_byte(dut, b)
    await ClockCycles(dut.clk, 12 * CPB)
    assert mon.bytes == sent and mon.errs == 0


@cocotb.test()
async def tx_frame_shape(dut):
    """Idle high; start bit low for CPB clocks; data LSB first; stop high; ready returns."""
    await setup(dut)
    assert int(dut.txd.value) == 1 and int(dut.tx_ready.value) == 1
    await tx_byte(dut, 0b10110010)
    samples = []
    for _ in range(10):
        await ClockCycles(dut.clk, CPB // 2)
        samples.append(int(dut.txd.value))
        await ClockCycles(dut.clk, CPB - CPB // 2)
    assert samples == [0] + [(0b10110010 >> k) & 1 for k in range(8)] + [1], samples
    await ClockCycles(dut.clk, 2)
    assert int(dut.tx_ready.value) == 1


@cocotb.test()
async def framing_error_and_recovery(dut):
    """A low stop bit gives frame_err and no byte; the next good byte still arrives."""
    await setup(dut)
    mon = Monitor(dut)
    await send_line(dut, 0x5A, stop=0)
    await ClockCycles(dut.clk, 3 * CPB)   # line high again: back to idle
    await send_line(dut, 0xC3)
    await ClockCycles(dut.clk, 3 * CPB)
    assert mon.errs == 1 and mon.bytes == [0xC3], (mon.errs, mon.bytes)


@cocotb.test()
async def short_glitch_ignored(dut):
    """A low pulse shorter than half a bit is not a start bit."""
    await setup(dut)
    mon = Monitor(dut)
    dut.force_en.value = 1
    dut.force_val.value = 0
    await ClockCycles(dut.clk, CPB // 2 - 2)
    dut.force_val.value = 1
    await ClockCycles(dut.clk, 20 * CPB)
    assert mon.bytes == [] and mon.errs == 0
    await send_line(dut, 0x3C)
    await ClockCycles(dut.clk, 3 * CPB)
    assert mon.bytes == [0x3C]


@cocotb.test()
async def baud_tolerance(dut):
    """Bytes decode with the sender 4 % fast or slow (sampling is mid-bit)."""
    await setup(dut)
    mon, rng = Monitor(dut), random.Random(2)
    sent = []
    for cpb_f in (8 * 0.96, 8 * 1.04):     # +-4 %: sender's bit edges at fractional clocks
        for _ in range(20):
            b = rng.randrange(256)
            sent.append(b)
            dut.force_en.value = 1
            edge = 0                         # clocks already spent in this frame
            for n, bit in enumerate([0] + [(b >> k) & 1 for k in range(8)] + [1]):
                dut.force_val.value = bit
                nxt = round((n + 1) * cpb_f)  # cumulative rounding keeps the drift honest
                await ClockCycles(dut.clk, nxt - edge)
                edge = nxt
            await ClockCycles(dut.clk, 2 * CPB)
    assert mon.bytes == sent and mon.errs == 0


@cocotb.test()
async def reset_mid_byte(dut):
    """Reset in the middle of a received byte drops it; the next byte is clean."""
    await setup(dut)
    mon = Monitor(dut)
    dut.force_en.value = 1
    for bit in [0, 1, 0, 1]:
        dut.force_val.value = bit
        await ClockCycles(dut.clk, CPB)
    await FallingEdge(dut.clk)
    dut.rst.value = 1
    dut.force_val.value = 1
    await ClockCycles(dut.clk, 2)
    dut.rst.value = 0
    await ClockCycles(dut.clk, 20 * CPB)
    assert mon.bytes == [] and mon.errs == 0
    await send_line(dut, 0x77)
    await ClockCycles(dut.clk, 3 * CPB)
    assert mon.bytes == [0x77]


def test_uart():
    from sim import run
    run("uart_tb", SOURCES, "test_uart", parameters={"CLKS_PER_BIT": CPB})
