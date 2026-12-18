"""spoofguard_core (protocol -> buffer -> replay -> correlator -> results), byte level.

Protocol tests: ACK contents, checksum/length/buffer/timeout/queue errors and recovery.
End-to-end tests play random-noise-plus-code samples through the RTL and compare with
python/hw_tracker.HwTracker (the model whose delay=1 feedback the hardware must
reproduce). While playing, every sample_en edge is also checked against an independent
NcoChannel model: period_next must be high exactly on the first sample of a period,
and the FCW the NCO sees must be the one for that period (the shadow FCW is active
before the intended NCO step and held until the next boundary).
"""
import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "host"))
import protocol as P  # noqa: E402
from hw_model import NcoChannel  # noqa: E402
from hw_tracker import HwTracker, code_word  # noqa: E402
from tracking import CHIP_RATE  # noqa: E402

BUF_AW, TIMEOUT_BITS = 13, 10
DETECTOR = [f"rtl/{m}.v" for m in ("detector_regs", "detector_channel", "window_accum", "sqm_engine",
                                    "tap_controller", "seq_mul", "seq_div", "seq_sqrt")]
SOURCES = ["rtl/spoofguard_core.v", "rtl/proto_rx.v", "rtl/proto_tx.v", "rtl/sample_buf.v",
           "rtl/replay_ctrl.v", "rtl/correlator_channel.v", "rtl/nco_channel.v",
           "rtl/phase_acc.v", "rtl/ca_code_gen.v", "rtl/carrier_lut.v", "rtl/carrier_mixer.v",
           "rtl/tap_select.v", "rtl/accum_dump.v", *DETECTOR]
TX_BYTE_CLKS = 12          # the stand-in UART transmitter is busy this long per byte


class Rig:
    def __init__(self, dut):
        self.dut = dut
        self.parser = P.Parser()
        self.acks, self.results, self.sampled, self.times, self.detects = [], [], [], [], []
        self.stall_clocks = self.tick = 0

    async def start(self):
        d = self.dut
        cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
        d.rst.value, d.rx_valid.value, d.rx_data.value = 1, 0, 0
        d.rx_frame_err.value, d.tx_ready.value = 0, 1
        await ClockCycles(d.clk, 3)
        await FallingEdge(d.clk)
        d.rst.value = 0
        cocotb.start_soon(self.tx_model())
        await ClockCycles(d.clk, 2)
        await FallingEdge(d.clk)

    async def tx_model(self):
        """Stand-in for uart_tx: takes a byte, stays busy, feeds the host parser."""
        d = self.dut
        while True:
            await FallingEdge(d.clk)
            if int(d.tx_valid.value):
                for obj in self.parser.feed(bytes([int(d.tx_data.value)])):
                    {P.Ack: self.acks, P.Result: self.results, P.Detect: self.detects}[type(obj)].append(obj)
                d.tx_ready.value = 0
                await ClockCycles(d.clk, TX_BYTE_CLKS)
                await FallingEdge(d.clk)
                d.tx_ready.value = 1

    async def send(self, data, idle=0):
        d = self.dut
        await FallingEdge(d.clk)             # always drive away from the rising edge
        for b in data:
            d.rx_valid.value, d.rx_data.value = 1, b
            await FallingEdge(d.clk)
            d.rx_valid.value = 0
            for _ in range(idle):
                await FallingEdge(d.clk)

    async def cmd(self, data, timeout=4000, want_type=None):
        """Send a frame and return the ACK it triggers (the first new ACK, or the first
        new one for `want_type`, so a late ACK of an earlier frame is not mistaken for it)."""
        n = len(self.acks)
        await self.send(data)
        for _ in range(timeout):
            for ack in self.acks[n:]:
                if want_type is None or ack.last_type == want_type:
                    return ack
            await FallingEdge(self.dut.clk)
        raise AssertionError("no ACK")

    async def reset(self):
        d = self.dut
        d.rst.value = 1
        await ClockCycles(d.clk, 2)
        await FallingEdge(d.clk)
        d.rst.value = 0
        self.parser = P.Parser()
        await ClockCycles(d.clk, 4 * TX_BYTE_CLKS)    # let the stand-in transmitter settle
        await FallingEdge(d.clk)
        self.acks.clear()
        self.results.clear()
        self.detects.clear()

    def watch_samples(self):
        cocotb.start_soon(self._watch())

    async def _watch(self):
        d = self.dut
        while True:
            await FallingEdge(d.clk)     # values here are what the next rising edge sees
            self.tick += 1
            if int(d.replay.sample_en.value):
                self.times.append(self.tick)
                self.sampled.append((int(d.corr.period_next.value), int(d.replay.code_fcw.value),
                                     int(d.replay.carr_fcw.value)))
            elif int(d.corr.period_next.value) and int(d.replay.play.value) \
                    and not int(d.replay.buf_empty.value):
                self.stall_clocks += 1


# ---------------------------------------------------------------- protocol tests

@cocotb.test()
async def ping_ack(dut):
    rig = Rig(dut)
    await rig.start()
    ack = await rig.cmd(P.ping())
    assert ack.last_type == P.PING and ack.err == 0 and ack.free == 1 << BUF_AW
    assert not ack.playing and ack.buffer_empty and ack.fcw_queued == 0


@cocotb.test()
async def bad_checksum_not_applied(dut):
    """A corrupt command is not executed, a corrupt DATA frame is not committed."""
    rig = Rig(dut)
    await rig.start()
    bad = bytearray(P.ctrl(play=True, rate=1))
    bad[-1] ^= 0x55
    ack = await rig.cmd(bytes(bad))
    assert ack.errors == ["checksum"] and ack.last_type == 0
    bad = bytearray(P.frame(P.DATA, bytes(range(40))))
    bad[10] ^= 0x01                                   # flip a payload bit
    ack = await rig.cmd(bytes(bad))
    ack = await rig.cmd(P.ping())
    assert not ack.playing and ack.free == 1 << BUF_AW and ack.buffer_empty
    ack = await rig.cmd(P.frame(P.DATA, bytes(range(40))))          # recovers
    ack = await rig.cmd(P.ctrl(clr_err=True, lockstep=True))
    ack = await rig.cmd(P.ping())
    assert ack.err == 0 and ack.free == (1 << BUF_AW) - 40 and not ack.buffer_empty


@cocotb.test()
async def bad_length_skipped_and_resync(dut):
    """Unknown type / wrong length: the whole frame is skipped (A5s inside it are not
    taken as new frames), one ACK reports it, and the next frame works."""
    rig = Rig(dut)
    await rig.start()
    ack = await rig.cmd(bytes([0xA5, 7, 5, 0xA5, 0xA5, 0xA5, 0xA5, 0xA5, 0x00]))
    assert ack.errors == ["length/type"]
    ack = await rig.cmd(P.frame(P.FCW, b"\x00" * 3))                 # FCW must be 8 bytes
    ack = await rig.cmd(P.ping())
    assert ack.errors == ["length/type"] and ack.fcw_queued == 0 and len(rig.acks) == 3
    await rig.send(bytes([0x00, 0x13, 0xFF, 0x41]))                  # garbage between frames
    ack = await rig.cmd(P.ping())
    assert len(rig.acks) == 4


@cocotb.test()
async def buffer_full_rejects_frame(dut):
    rig = Rig(dut)
    await rig.start()
    for _ in range((1 << BUF_AW) // 255):
        ack = await rig.cmd(P.frame(P.DATA, bytes(255)))
        assert ack.err == 0
    free = (1 << BUF_AW) % 255
    assert ack.free == free
    ack = await rig.cmd(P.frame(P.DATA, bytes(255)))
    assert ack.errors == ["no buffer room"] and ack.free == free
    ack = await rig.cmd(P.frame(P.DATA, bytes(free)))                # exactly what fits
    ack = await rig.cmd(P.ping())
    assert ack.free == 0
    ack = await rig.cmd(P.ctrl(flush=True, clr_err=True))            # flush empties it
    ack = await rig.cmd(P.ping())
    assert ack.free == 1 << BUF_AW and ack.err == 0


@cocotb.test()
async def truncated_frame_times_out(dut):
    rig = Rig(dut)
    await rig.start()
    await rig.send(bytes([0xA5, P.DATA, 16]) + bytes(5))             # 5 of 16 payload bytes
    await ClockCycles(dut.clk, (1 << TIMEOUT_BITS) + 50)
    await FallingEdge(dut.clk)
    ack = await rig.cmd(P.ping())
    assert ack.errors == ["timeout"] and ack.free == 1 << BUF_AW     # partial data rolled back
    ack = await rig.cmd(P.frame(P.DATA, bytes(16)))
    ack = await rig.cmd(P.ping())
    assert ack.free == (1 << BUF_AW) - 16


@cocotb.test()
async def uart_framing_error_flagged(dut):
    rig = Rig(dut)
    await rig.start()
    dut.rx_frame_err.value = 1
    await FallingEdge(dut.clk)
    dut.rx_frame_err.value = 0
    ack = await rig.cmd(P.ping())
    assert ack.errors == ["uart framing"]


@cocotb.test()
async def fcw_queue_depth_two(dut):
    rig = Rig(dut)
    await rig.start()
    for k in range(2):
        ack = await rig.cmd(P.fcw(1000 + k, 2000 + k))
    assert ack.fcw_queued == 2 and ack.err == 0
    ack = await rig.cmd(P.fcw(1, 2))
    ack = await rig.cmd(P.ping())
    assert ack.errors == ["fcw queue full"] and ack.fcw_queued == 2
    ack = await rig.cmd(P.load(5))                                   # LOAD clears the queue
    ack = await rig.cmd(P.ping())
    assert ack.fcw_queued == 0


# ---------------------------------------------------------------- end-to-end

class RecTracker(HwTracker):
    """HwTracker that also records the FCW word pair used for each period."""
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.fcws = list(self.pending)           # periods 0 and 1 start from the initial words

    def step(self, *a):
        super().step(*a)
        self.fcws.append(self.pending[-1])       # computed from period k, used by period k + 2


def make_signal(prn, periods, seed):
    """Code replica at zero Doppler with some noise: keeps the loops sane but the
    result still has to match bit for bit whatever the data is."""
    nco, rng = NcoChannel(prn), random.Random(seed)
    f = code_word(CHIP_RATE)
    n = periods * 2048 + 300
    ic, qc, iv, qv = [], [], [], []
    for _ in range(n):
        chip = nco.sample(f, 0)["chip"]
        v = (-3 if chip else 3) if rng.random() > 0.2 else (-1 if chip else 1)
        w = rng.choice((-3, -1, 1, 3))
        iv.append(v)
        qv.append(w)
        ic.append((int(v < 0) << 1) | int(abs(v) == 3))
        qc.append((int(w < 0) << 1) | int(abs(w) == 3))
    return ic, qc, iv, qv


async def run_e2e(dut, rig, prn, periods, rate, trickle, seed, answer_delay=0, pre=None,
                  on_result=None, masked=False):
    ic, qc, iv, qv = make_signal(prn, periods, seed)
    import numpy as np
    tr = RecTracker(prn, 0.0, 0.0)
    tr.process(np.array(iv, dtype=np.int64), np.array(qv, dtype=np.int64))
    rows = tr.rows
    assert len(rows) >= periods - 1
    payload = P.pack_samples(ic, qc)

    if pre:
        await pre()                                     # e.g. detector settings, before LOAD
    await rig.cmd(P.load(prn, 0x7F))
    await rig.cmd(P.ctrl(flush=True, lockstep=True, rate=rate, clr_err=True))
    await rig.cmd(P.fcw(*tr.fcws[0]))
    await rig.cmd(P.fcw(*tr.fcws[1]))
    rig.sampled.clear()
    rig.times.clear()
    rig.results.clear()
    rig.stall_clocks = 0
    rig.watch_samples()

    chunk, idle = (60, 6) if trickle else (255, 0)
    frames = P.data_frames(payload)
    if trickle:
        frames = [P.frame(P.DATA, payload[k:k + chunk]) for k in range(0, len(payload), chunk)]
    sent, free = 0, 1 << BUF_AW
    if trickle:
        for _ in range(2):                               # a little data before starting
            await rig.send(frames[sent], idle)
            sent += 1
    else:                                                # fill the buffer first, like play.py
        while sent < len(frames) and free >= len(frames[sent]):
            free = (await rig.cmd(frames[sent], want_type=P.DATA)).free
            sent += 1
    await rig.cmd(P.ctrl(play=True, lockstep=True, rate=rate))

    answered, clocks = 0, 0
    while len(rig.results) < len(rows) and clocks < 400_000:
        if answered < len(rig.results):                  # RESULT k in: send FCW for period k+2
            k = answered
            answered += 1
            if on_result:
                await on_result(k)
            if k + 2 < len(tr.fcws):
                if answer_delay:                         # a slow host: longer than a period
                    await ClockCycles(dut.clk, answer_delay)
                await rig.send(P.fcw(*tr.fcws[k + 2]))
        elif sent < len(frames) and (trickle or free >= len(frames[sent])):
            if trickle:
                await rig.send(frames[sent], idle)
            else:
                free = (await rig.cmd(frames[sent], want_type=P.DATA)).free
            sent += 1
        elif sent < len(frames) and rig.acks[-1].free > free:    # playback made room
            free = rig.acks[-1].free
            await FallingEdge(dut.clk)
        else:
            await FallingEdge(dut.clk)
        clocks += 1
    await ClockCycles(dut.clk, 200)

    assert len(rig.results) == len(rows), f"{len(rig.results)} results, model has {len(rows)}"
    for k, (res, row) in enumerate(zip(rig.results, rows)):
        taps = row[5:]
        want_i, want_q = [int(t.real) for t in taps], [int(t.imag) for t in taps]
        if masked:       # adaptive taps: enabled taps match the 7-tap model, disabled read 0
            want_i = [v if res.sum_en >> n & 1 else 0 for n, v in enumerate(want_i)]
            want_q = [v if res.sum_en >> n & 1 else 0 for n, v in enumerate(want_q)]
        else:
            assert res.sum_en == 0x7F
        assert res.seq == k
        assert res.i == want_i and res.q == want_q, f"period {k}: I {res.i} vs {want_i}"
    assert rig.parser.bad == 0
    ack = await rig.cmd(P.ping())
    assert ack.err == 0, ack.errors
    return tr


def check_boundaries(rig, prn, fcws):
    """Replay the NCO in the model and compare with what the RTL saw at every sample_en."""
    nco, wrapped, pidx = NcoChannel(prn), True, -1
    assert len(rig.sampled) > 3 * 2048
    for s, (pnext, cf, kf) in enumerate(rig.sampled):
        assert pnext == int(wrapped), f"sample {s}: period_next={pnext}, expected {int(wrapped)}"
        if wrapped:
            pidx += 1
        assert (cf, kf) == fcws[pidx], f"sample {s} (period {pidx}): FCW {(cf, kf)} != {fcws[pidx]}"
        before = nco.code_total
        nco.sample(*fcws[pidx])
        wrapped = nco.code_total < before
    return pidx + 1


@cocotb.test()
async def e2e_consecutive_samples(dut):
    """rate 1: sample_en on every clock the buffer has data (back-to-back samples).
    The host answers each result after 2600 clocks (> one period), so playback must
    stall at every boundary until the FCW for period k+2 arrives."""
    rig = Rig(dut)
    await rig.start()
    tr = await run_e2e(dut, rig, prn=11, periods=5, rate=1, trickle=False, seed=1,
                       answer_delay=2600)
    assert check_boundaries(rig, 11, tr.fcws) >= 5
    assert rig.stall_clocks > 0, "lockstep never had to wait for the host (no feedback delay?)"
    assert 1 in {b - a for a, b in zip(rig.times, rig.times[1:])}      # truly back-to-back samples


@cocotb.test()
async def e2e_valid_gaps(dut):
    """Slow sample rate plus a slow data feed: sample_en gaps of irregular length,
    including gaps right at period boundaries."""
    rig = Rig(dut)
    await rig.start()
    tr = await run_e2e(dut, rig, prn=23, periods=4, rate=3, trickle=True, seed=2)
    assert check_boundaries(rig, 23, tr.fcws) >= 4
    gaps = {b - a for a, b in zip(rig.times, rig.times[1:])}
    assert min(gaps) >= 3 and len(gaps) > 3, sorted(gaps)[:10]     # irregular, never faster than rate


@cocotb.test()
async def reset_recovers(dut):
    """Reset in the middle of playback, then a complete run works again."""
    rig = Rig(dut)
    await rig.start()
    await rig.cmd(P.load(7))
    await rig.cmd(P.fcw(code_word(CHIP_RATE), 0))
    await rig.cmd(P.fcw(code_word(CHIP_RATE), 0))
    for _ in range(3):
        await rig.send(P.frame(P.DATA, bytes(255)))
    await rig.cmd(P.ctrl(play=True, lockstep=False, rate=1))
    await ClockCycles(dut.clk, 300)
    await rig.reset()
    ack = await rig.cmd(P.ping())
    assert not ack.playing and ack.err == 0 and ack.free == 1 << BUF_AW
    assert ack.fcw_queued == 0 and ack.buffer_empty
    await run_e2e(dut, rig, prn=7, periods=3, rate=1, trickle=False, seed=3)


def test_core():
    from sim import run
    run("spoofguard_core", SOURCES, "test_core",
        parameters={"BUF_AW": BUF_AW, "TIMEOUT_BITS": TIMEOUT_BITS})
