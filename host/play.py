"""Play a recorded 2-bit I/Q file through the FPGA correlator and check every result.

The laptop streams the recording into the board's buffer, starts playback and then closes
the tracking loop's feedback exactly as the hardware model assumes: each code period's
result comes back, and the FCWs computed from it go out for the period after the next
(hw_tracker.py's delay of one). In parallel the same recording runs through
hw_tracker.HwTracker in software; the FPGA's integer sums must match it bit for bit.

    python host/play.py --port COM5 --file data/clean300_2048k_2bit.bin --prn 23 \\
        --from-val data/val_clean300_hw_prn23.npz --periods 50
    python host/play.py --fake ...        # no hardware: protocol-level stand-in board

This is replay, not real time: the speed is set by the serial link (printed at the end).
The correlator itself accepts one sample per clock (50 MS/s at 50 MHz) against the
2.048 MS/s the recording needs; the UART delivers at most baud/10 bytes/s, 2 samples each.
"""
import argparse
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import protocol as P  # noqa: E402
from fpga_link import FpgaError, FpgaLink  # noqa: E402
from hw_tracker import HwTracker  # noqa: E402
from resample import FS  # noqa: E402


class RecTracker(HwTracker):
    """HwTracker that also records the FCW pair used by each period."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.fcws = list(self.pending)          # periods 0 and 1 start from the initial words

    def step(self, *a):
        super().step(*a)
        self.fcws.append(self.pending[-1])      # computed from period k, used by period k + 2


def codes(v):
    """-3/-1/+1/+3 -> 2-bit {sign, mag}."""
    v = np.asarray(v)
    return ((v < 0).astype(np.uint8) << 1) | (np.abs(v) == 3).astype(np.uint8)


def pack(i, q):
    nib = (codes(i) << 2) | codes(q)
    if len(nib) % 2:
        nib = np.append(nib, 0)
    return ((nib[0::2] << 4) | nib[1::2]).astype(np.uint8).tobytes()


def build_reference(i, q, prn, shift, doppler, periods):
    """Run the software model; returns (tracker, sample bytes to play, rows to expect)."""
    tr = RecTracker(prn, shift, doppler, preload=False)   # the RTL starts the code at phase 0
    tr.process(i, q)
    rows = tr.rows[:periods]
    assert len(rows) == periods, f"recording too short: {len(tr.rows)} periods"
    start = HwTracker(prn, shift, doppler).skip           # the host loads at the first period start
    need = start + (periods + 1) * 2048 + 8
    return tr, pack(i[start:need], q[start:need]), rows


def run_session(link, tr, payload, rows, prn, rate=1, tap_en=0x7F, timeout=600, log=print):
    """Drive one tracking run on `link` (FpgaLink). Returns stats; raises on mismatch."""
    t0 = time.time()
    link.ping()
    link.command(P.load(prn, tap_en))
    link.command(P.ctrl(play=False, lockstep=True, flush=True, clr_err=True, rate=rate))
    link.command(P.fcw(*tr.fcws[0]))
    link.command(P.fcw(*tr.fcws[1]))
    sent, ack = link.stream(payload, link.ping())          # fill the buffer first
    link.command(P.ctrl(play=True, lockstep=True, rate=rate))

    answered = checked = 0
    deadline = time.time() + timeout
    while checked < len(rows):
        link.poll()
        if time.time() > deadline:
            raise FpgaError(f"timeout: {checked}/{len(rows)} results")
        while checked < len(link.results):                 # a result: verify, then feed back
            res, row = link.results[checked], rows[checked]
            want_i = [int(t.real) for t in row[5:]]
            want_q = [int(t.imag) for t in row[5:]]
            if res.seq != checked or res.i != want_i or res.q != want_q:
                raise FpgaError(f"period {checked}: FPGA {res.i} / {res.q} != model {want_i} / {want_q}")
            checked += 1
            k = checked - 1
            if k + 2 < len(tr.fcws):
                ack = link.command(P.fcw(*tr.fcws[k + 2]))     # delay of one period
        if sent < len(payload) and link.acks[-1].free >= P.MAX_DATA:
            n, ack = link.stream(payload[sent:sent + P.MAX_DATA], link.acks[-1])
            sent += n
    secs = time.time() - t0
    played = 2 * len(payload)
    log(f"{checked} periods bit-exact with the model")
    return dict(periods=checked, seconds=secs, bytes_out=link.bytes_out, bytes_in=link.bytes_in,
                samples=played, real_time_factor=(checked * 2048 / FS) / secs)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port"), ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--fake", action="store_true", help="use the software stand-in board")
    ap.add_argument("--file", required=True, help="int8 interleaved I/Q recording, -3/-1/1/3")
    ap.add_argument("--prn", type=int, required=True)
    ap.add_argument("--shift", type=float), ap.add_argument("--doppler", type=float)
    ap.add_argument("--from-val", help="data/val_*.npz holding start_shift and start_doppler")
    ap.add_argument("--periods", type=int, default=20)
    ap.add_argument("--rate", type=int, default=1, help="FPGA clocks per sample (1 = fastest)")
    a = ap.parse_args()

    if a.from_val:
        with np.load(a.from_val) as f:
            shift, doppler = float(f["start_shift"]), float(f["start_doppler"])
    elif a.shift is not None and a.doppler is not None:
        shift, doppler = a.shift, a.doppler
    else:
        ap.error("give --from-val, or both --shift and --doppler")
    count = HwTracker(a.prn, shift, doppler).skip + (a.periods + 2) * 2048
    iq = np.fromfile(a.file, dtype=np.int8, count=2 * count).astype(np.int64)
    tr, payload, rows = build_reference(iq[0::2], iq[1::2], a.prn, shift, doppler, a.periods)

    if a.fake:
        sys.path.insert(0, str(Path(__file__).parent))
        from fake_fpga import FakeFpga
        link = FpgaLink(FakeFpga())
    else:
        if not a.port:
            ap.error("--port is required unless --fake")
        link = FpgaLink.open(a.port, a.baud)
    stats = run_session(link, tr, payload, rows, a.prn, a.rate)
    print(f"{stats['seconds']:.1f} s for {stats['periods']} ms of signal "
          f"= {stats['real_time_factor']:.4f}x real time; "
          f"{stats['bytes_out']} B out, {stats['bytes_in']} B in over the link")


if __name__ == "__main__":
    main()
