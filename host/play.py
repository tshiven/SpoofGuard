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


def build_reference(i, q, prn, shift, doppler, periods, tap_en=0x7F):
    """Run the software model; returns (tracker, sample bytes to play, rows to expect)."""
    tr = RecTracker(prn, shift, doppler, preload=False, tap_en=tap_en)   # the RTL starts the code at phase 0
    tr.process(i, q)
    rows = tr.rows[:periods]
    assert len(rows) == periods, f"recording too short: {len(tr.rows)} periods"
    start = HwTracker(prn, shift, doppler).skip           # the host loads at the first period start
    need = start + (periods + 1) * 2048 + 8
    return tr, pack(i[start:need], q[start:need]), rows


def run_session(link, tr, payload, rows, prn, rate=1, tap_en=0x7F, timeout=600, log=print, detcfg=None,
                masks=None):
    """Drive one tracking run on `link` (FpgaLink). Returns stats; raises on mismatch.

    masks: adaptive taps (the detector drives them). The FPGA's tap set may then be any of
    `masks`; the enabled taps must equal the 7-tap model and the disabled ones read 0.

    Order per result k: verify it, top the buffer up (the FPGA is then stalled at the
    boundary of period k+2, waiting, so DATA can be checked exactly), then send the FCW
    for period k+2. Every DATA and FCW goes through FpgaLink's exactly-once path."""
    t0 = time.time()
    link.ping()
    link.command(P.load(prn, tap_en))
    if detcfg:                                              # after LOAD: it restarts the detector
        link.command(detcfg)
    link.ctrl(play=False, lockstep=True, rate=rate, flush=True, clr_err=True)
    link.fcw(*tr.fcws[0])
    link.fcw(*tr.fcws[1])
    sent, _ = link.stream(payload)                          # fill the buffer first
    t_fill = time.time()
    link.ctrl(play=True)

    checked, last_seen = 0, time.time()
    deadline = time.time() + timeout
    while checked < len(rows):
        link.poll()
        if time.time() > deadline:
            raise FpgaError(f"timeout: {checked}/{len(rows)} results")
        if len(link.results) > checked:
            res, row = link.results[checked], rows[checked]
            if res.seq != checked % 256:
                raise FpgaError(f"result {checked} missing (got seq {res.seq}): lost on the way back")
            want_i = [int(t.real) for t in row[5:]]
            want_q = [int(t.imag) for t in row[5:]]
            if masks:
                if res.sum_en not in masks:
                    raise FpgaError(f"period {checked}: FPGA used taps {res.sum_en:#04x}, not one of {masks}")
                want_i = [v if res.sum_en >> n & 1 else 0 for n, v in enumerate(want_i)]
                want_q = [v if res.sum_en >> n & 1 else 0 for n, v in enumerate(want_q)]
            elif res.sum_en != tap_en:
                raise FpgaError(f"period {checked}: FPGA used taps {res.sum_en:#04x}, expected {tap_en:#04x}")
            if res.i != want_i or res.q != want_q:
                raise FpgaError(f"period {checked}: FPGA {res.i} / {res.q} != model {want_i} / {want_q}")
            checked += 1
            last_seen = time.time()
            if sent < len(payload):
                n, _ = link.stream(payload[sent:])
                sent += n
            if checked < len(rows) and checked + 1 < len(tr.fcws):
                link.fcw(*tr.fcws[checked + 1])             # result k -> FCW for period k+2
        elif time.time() - last_seen > 1.0:                 # nothing for a while: ask why
            s = link.state()
            raise FpgaError(f"no result {checked} for 1 s; FPGA has sent {s.results_sent}, "
                            f"status {s.status:#04x}, free {s.free}")
    secs = time.time() - t0
    log(f"{checked} periods bit-exact with the model")
    return dict(periods=checked, seconds=secs, fill_seconds=t_fill - t0, bytes_out=link.bytes_out,
                bytes_in=link.bytes_in, payload_bytes=len(payload), samples=2 * len(payload),
                payload_Bps=len(payload) / secs, real_time_factor=(checked * 2048 / FS) / secs,
                **link.stats)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port"), ap.add_argument("--baud", type=int, default=2_000_000)
    ap.add_argument("--chunk", type=int, default=32, help="bytes per write (debugger holds ~64)")
    ap.add_argument("--pace", type=float, default=40_000, help="max host write rate, bytes/s")
    ap.add_argument("--inject", default="", help="fault injection, e.g. corrupt=0.02,drop=0.02,lose_ack=0.02")
    ap.add_argument("--seed", type=int, default=0, help="seed for --inject")
    ap.add_argument("--log", help="append a JSON line with the run's statistics")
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
        inj = {k: float(v) for k, v in (x.split("=") for x in a.inject.split(",") if x)}
        link = FpgaLink.open(a.port, a.baud, chunk=a.chunk, rate=a.pace, inject=inj, seed=a.seed)
    stats = run_session(link, tr, payload, rows, a.prn, a.rate)
    if a.log:
        import json
        with open(a.log, "a") as f:
            f.write(json.dumps(dict(stats, prn=a.prn, file=a.file, baud=a.baud, chunk=a.chunk,
                                    pace=a.pace, inject=a.inject, seed=a.seed, periods_req=a.periods,
                                    time=time.strftime("%Y-%m-%d %H:%M:%S"))) + "\n")
    print(f"{stats['seconds']:.1f} s for {stats['periods']} ms of signal "
          f"= {stats['real_time_factor']:.4f}x real time; "
          f"{stats['bytes_out']} B out, {stats['bytes_in']} B in over the link")


if __name__ == "__main__":
    main()
