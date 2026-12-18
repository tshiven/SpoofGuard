"""spoofguard_top at the pins: real UART bit timing in and out, power-on reset, and a
short end-to-end run (PRN load, samples, FCWs, one result frame) through the serial line."""
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, Timer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "host"))
sys.path.insert(0, str(ROOT / "python"))
import protocol as P  # noqa: E402

CPB, BUF_AW = 8, 12
DETECTOR = [f"rtl/{m}.v" for m in ("detector_regs", "detector_channel", "window_accum", "sqm_engine",
                                    "tap_controller", "seq_mul", "seq_div", "seq_sqrt")]
SOURCES = ["rtl/spoofguard_top.v", "rtl/uart_rx.v", "rtl/uart_tx.v", "rtl/spoofguard_core.v",
           "rtl/proto_rx.v", "rtl/proto_tx.v", "rtl/sample_buf.v", "rtl/replay_ctrl.v",
           "rtl/correlator_channel.v", "rtl/nco_channel.v", "rtl/phase_acc.v",
           "rtl/ca_code_gen.v", "rtl/carrier_lut.v", "rtl/carrier_mixer.v",
           "rtl/tap_select.v", "rtl/accum_dump.v", *DETECTOR]


class Pins:
    def __init__(self, dut):
        self.dut, self.parser, self.objs = dut, P.Parser(), []

    async def start(self):
        d = self.dut
        cocotb.start_soon(Clock(d.clk, 20, unit="ns").start())    # 50 MHz
        d.rst_btn.value, d.uart_rx.value = 0, 1
        await ClockCycles(d.clk, 40)                               # power-on reset releases
        cocotb.start_soon(self.listen())

    async def listen(self):
        """Decode the FPGA's uart_tx line like a UART receiver would."""
        d = self.dut
        while True:
            await FallingEdge(d.uart_tx)
            await ClockCycles(d.clk, CPB // 2)
            byte = 0
            for k in range(8):
                await ClockCycles(d.clk, CPB)
                byte |= int(d.uart_tx.value) << k
            await ClockCycles(d.clk, CPB)
            assert int(d.uart_tx.value) == 1, "stop bit"
            self.objs += self.parser.feed(bytes([byte]))

    async def send(self, data):
        d = self.dut
        for b in data:
            for bit in [0] + [(b >> k) & 1 for k in range(8)] + [1]:
                d.uart_rx.value = bit
                await ClockCycles(d.clk, CPB)

    async def expect(self, n, clocks=40000):
        for _ in range(clocks):
            if len(self.objs) >= n:
                return self.objs[:n]
            await ClockCycles(self.dut.clk, 1)
        raise AssertionError(f"only {len(self.objs)} frames")


@cocotb.test()
async def ping_over_serial(dut):
    pins = Pins(dut)
    await pins.start()
    assert int(dut.uart_tx.value) == 1                              # idle high after reset
    await pins.send(P.ping())
    (ack,) = await pins.expect(1)
    assert isinstance(ack, P.Ack) and ack.last_type == P.PING and ack.err == 0
    assert ack.free == 1 << BUF_AW


@cocotb.test()
async def button_reset_clears_state(dut):
    pins = Pins(dut)
    await pins.start()
    await pins.send(P.fcw(123, 456))
    await pins.send(P.ping())
    a = (await pins.expect(2))[1]
    assert a.fcw_queued == 1
    dut.rst_btn.value = 1
    await ClockCycles(dut.clk, 5)
    dut.rst_btn.value = 0
    await ClockCycles(dut.clk, 20 * CPB * 12)                       # let any frame in flight end
    pins.objs.clear()
    pins.parser = P.Parser()
    await pins.send(P.ping())
    ack = (await pins.expect(1))[0]
    assert ack.fcw_queued == 0 and ack.err == 0


@cocotb.test()
async def result_frame_over_serial(dut):
    """One full code period through the real serial path produces one RESULT frame."""
    pins = Pins(dut)
    await pins.start()
    F = 1023 << 21                                                  # 1023 chips in exactly 2048 samples
    for f in (P.load(3), P.fcw(F, 0), P.fcw(F, 0)):
        await pins.send(f)
    n_samples = 2048 + 40                                           # period 0 plus period 1's first sample
    payload = bytes([0x5A, 0xC3] * (n_samples // 4))
    for fr in P.data_frames(payload):
        await pins.send(fr)
    await pins.send(P.ctrl(play=True, lockstep=False, rate=1))
    for _ in range(100000):                                         # wait for the RESULT frame
        if any(isinstance(o, P.Result) for o in pins.objs):
            break
        await ClockCycles(dut.clk, 10)
    results = [o for o in pins.objs if isinstance(o, P.Result)]
    assert len(results) == 1 and results[0].seq == 0 and results[0].sum_en == 0x7F
    assert all(o.err == 0 for o in pins.objs if isinstance(o, P.Ack))
    assert pins.parser.bad == 0


def test_top():
    from sim import run
    run("spoofguard_top", SOURCES, "test_top", parameters={"CLKS_PER_BIT": CPB, "BUF_AW": BUF_AW})
