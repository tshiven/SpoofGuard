"""Host-side tests (no hardware): protocol codec, flow control and the closed-loop replay
against the software stand-in board. Run: python -m pytest host"""
import random
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import protocol as P  # noqa: E402
from fake_fpga import FakeFpga  # noqa: E402
from fpga_link import FpgaError, FpgaLink  # noqa: E402
from hw_model import NcoChannel  # noqa: E402
from hw_tracker import code_word  # noqa: E402
from play import build_reference, pack, run_session  # noqa: E402
from tracking import CHIP_RATE  # noqa: E402


def test_frame_roundtrip_and_checksum():
    f = P.fcw(0x12345678, 0xFFFFFFFE)
    assert f[0] == P.SYNC and f[1] == P.FCW and f[2] == 8 and len(f) == 12
    assert P.checksum(f[1:-1]) == f[-1]
    assert P.checksum(f[1:]) == 0                       # CHK included: XOR is zero
    assert P.ctrl(play=True, lockstep=True, flush=False, clr_err=True, rate=0x0102)[3:6] == bytes([0b1011, 1, 2])


def test_pack_samples_nibble_order():
    # sample 0 in the high nibble, {I, Q} within a nibble
    assert P.pack_samples([0b10, 0b01], [0b11, 0b00]) == bytes([0b1011_0100])
    with pytest.raises(ValueError):
        P.pack_samples([1], [1])
    assert pack(np.array([-3, 1]), np.array([3, -1])) == bytes([0b1101_0010])


def test_result_and_ack_parsing_with_noise_and_split_reads():
    stream = (b"\x00\xA5\xFF" + P.ack_frame(4, 0x25, 0, 1000, 7)
              + P.result_frame(3, 0x7F, [1, -2, 3, -32768, 32767, 0, -1], [5, 4, 3, 2, 1, 0, -5]))
    p = P.Parser()
    got = []
    for k in range(0, len(stream), 5):                  # arrives in awkward pieces
        got += p.feed(stream[k:k + 5])
    assert [type(o) for o in got] == [P.Ack, P.Result]
    assert got[0].free == 1000 and got[0].playing and got[0].fcw_queued == 2
    assert got[1].i == [1, -2, 3, -32768, 32767, 0, -1] and got[1].q[-1] == -5 and got[1].seq == 3


def test_parser_resyncs_after_corrupt_frame():
    bad = bytearray(P.ack_frame(1, 0, 0, 5, 0))
    bad[5] ^= 0xFF
    p = P.Parser()
    got = p.feed(bytes(bad) + P.ack_frame(2, 0, 0, 6, 0))
    assert p.bad >= 1 and len(got) == 1 and got[0].last_type == 2


def test_link_gives_up_on_a_frame_that_is_always_bad():
    link = FpgaLink(FakeFpga(), frame_timeout=0.0)
    bad = bytearray(P.ping())
    bad[-1] ^= 1
    with pytest.raises(FpgaError, match="failed"):
        link.command(bytes(bad))
    assert link.stats["retries"] == link.retries


def synthetic(prn, periods, seed):
    nco, rng = NcoChannel(prn), random.Random(seed)
    f = code_word(CHIP_RATE)
    i, q = [], []
    for _ in range((periods + 3) * 2048):
        chip = nco.sample(f, 0)["chip"]
        i.append((-3 if chip else 3) if rng.random() > 0.2 else (-1 if chip else 1))
        q.append(rng.choice((-3, -1, 1, 3)))
    return np.array(i), np.array(q)


def test_closed_loop_replay_against_fake_board():
    """Full host flow (flush, load, two FCWs, play, one FCW per result, flow control with a
    buffer smaller than the recording) matches the software model bit for bit."""
    i, q = synthetic(17, 12, seed=9)
    tr, payload, rows = build_reference(i, q, 17, 0.0, 0.0, periods=10)
    link = FpgaLink(FakeFpga(buf_bytes=3 * 1024))        # holds ~3 periods; must stream
    stats = run_session(link, tr, payload, rows, 17, log=lambda *_: None)
    assert stats["periods"] == 10 and len(link.results) == 10


def test_closed_loop_survives_injected_faults():
    """Corrupted frames, dropped bytes and ACKs lost after the FPGA accepted the frame:
    every DATA and FCW must still take effect exactly once, so the results stay bit-exact
    (a duplicated or missing sample or FCW would break them)."""
    i, q = synthetic(17, 12, seed=9)
    tr, payload, rows = build_reference(i, q, 17, 0.0, 0.0, periods=10)
    link = FpgaLink(FakeFpga(buf_bytes=3 * 1024), frame_timeout=0.1, seed=3,
                    inject=dict(corrupt=0.08, drop=0.04, lose_ack=0.08))
    stats = run_session(link, tr, payload, rows, 17, log=lambda *_: None)
    assert stats["periods"] == 10
    assert stats["injected_corrupt"] and stats["injected_drop"] and stats["taken_without_ack"]


def test_detector_frames():
    from hw_detector import Registers
    regs = Registers(mode="adaptive", p_min=123456)
    f = P.detcfg(regs, run=True, adaptive=True, lock=False)
    assert f[1] == P.DETCFG and f[2] == 15 and len(f) == 19 and P.checksum(f[1:]) == 0
    assert f[3] == 0b0010_1011                      # run, adaptive, no lock, power trigger, mode 2
    assert int.from_bytes(f[4:6], "big") == regs.h3_2 and int.from_bytes(f[15:19 - 1][-4:], "big") == 123456
    assert P.lock(True)[3] == 1 and P.lock(False)[3] == 0

    p = P.Parser()
    (d,) = p.feed(P.detect_frame(0b0001_0000_0001_0101, 77, 0xFFFFFFFF))
    assert isinstance(d, P.Detect) and d.alarm_shape and not d.alarm_power and d.window_ok
    assert d.mode7 and d.phase == 2
    assert d.cusum_u == 77 and d.cusum_d == 0xFFFFFFFF
    assert P.Ack(0, 0x80, 0, 0, 0).alarm_latched
