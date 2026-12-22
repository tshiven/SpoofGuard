"""Software stand-in for the board: speaks the same wire protocol and plays samples
through hw_tracker's period model with the RTL's rules (a queue of two FCWs, an FCW is
popped when its period starts, the result of period k is sent when period k+1 starts,
and playback stalls at a boundary until the next FCW is queued). It looks like a
pyserial port, so host code and tests run without hardware. It checks the protocol and
the host's flow control, not the Verilog; the cocotb tests do that.
"""
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import protocol as P  # noqa: E402
from hw_model import CODES, SEVEN_TAP, decode_sample  # noqa: E402
from hw_tracker import correlate_period, period_length  # noqa: E402


class FakeFpga:
    def __init__(self, buf_bytes=1 << 15):
        self.size, self.out, self.rx = buf_bytes, bytearray(), bytearray()
        self.samples = []                       # decoded (i, q) values not yet played
        self.fcw, self.cur, self.held = [], None, None
        self.err, self.play, self.lockstep = 0, False, True
        self.prn, self.tap_en, self.seq = 1, SEVEN_TAP, 0
        self.code_total = self.carr = 0
        self.in_waiting = 0
        self.timeout, self.last_rx = 0.084, 0.0   # proto_rx: 2^22 clocks at 50 MHz

    # ---- pyserial-like surface
    def write(self, data):
        self._expire()
        self.rx += data
        self.last_rx = time.time()
        self._parse()
        self._run()
        self.in_waiting = len(self.out)

    def read(self, n):
        self._expire()
        data, self.out = bytes(self.out[:n]), self.out[n:]
        self.in_waiting = len(self.out)
        return data

    def _expire(self):
        """A frame that stops arriving mid-way is dropped after the timeout (error 4)."""
        if self.rx and time.time() - self.last_rx > self.timeout:
            if self.rx[0] == P.SYNC:
                self.err |= 1 << 4
                self._ack(0)
            self.rx.clear()
            self.in_waiting = len(self.out)

    # ---- protocol
    def _parse(self):
        while True:
            while self.rx and self.rx[0] != P.SYNC:
                del self.rx[0]
            if len(self.rx) < 3 or len(self.rx) < 4 + self.rx[2]:
                return
            frame = bytes(self.rx[:4 + self.rx[2]])
            del self.rx[:len(frame)]
            body = frame[1:-1]
            if P.checksum(body) != frame[-1]:
                self.err |= 1
                self._ack(0)
                continue
            self._execute(body[0], body[2:])
            self._ack(body[0])

    def _execute(self, ftype, payload):
        if ftype == P.LOAD:
            self.prn, self.tap_en = payload[0] & 63, payload[1]
            self.fcw.clear()
            self.cur = self.held = None
            self.code_total = self.carr = self.seq = 0
        elif ftype == P.FCW:
            if len(self.fcw) >= 2:
                self.err |= 1 << 5
            else:
                self.fcw.append((int.from_bytes(payload[:4], "big"),
                                 int.from_bytes(payload[4:], "big")))
        elif ftype == P.CTRL:
            self.play, self.lockstep = bool(payload[0] & 1), bool(payload[0] & 2)
            if payload[0] & 4:
                self.samples.clear()
            if payload[0] & 8:
                self.err = 0
        elif ftype == P.TAPS:
            self.tap_en = payload[0]
        elif ftype == P.DATA:
            if len(payload) > self.size - len(self.samples) // 2:
                self.err |= 1 << 2
            else:
                for b in payload:
                    self.samples += [(decode_sample(b >> 6 & 3), decode_sample(b >> 4 & 3)),
                                     (decode_sample(b >> 2 & 3), decode_sample(b & 3))]

    def _ack(self, last):
        free = self.size - len(self.samples) // 2
        stall = self.cur is None and not self.fcw          # RTL: at a boundary, no FCW queued
        status = (int(self.play) | int(self.lockstep) << 1 | int(not self.samples) << 2
                  | int(stall) << 3 | len(self.fcw) << 4)
        self.out += P.ack_frame(last, status, self.err, free, self.seq)

    # ---- playback
    def _run(self):
        while self.play:
            if self.cur is None:                      # at a period boundary
                if not self.fcw or not self.samples:
                    return                            # stall: no FCW yet / no data
                if self.held:                         # first sample of this period releases
                    ti, tq = self.held                # the previous period's result
                    self.out += P.result_frame(self.seq, self.tap_en, ti, tq)
                    self.seq, self.held = self.seq + 1, None
                self.cur = self.fcw.pop(0)
            code_fcw, carr_fcw = self.cur
            n = period_length(self.code_total, code_fcw)
            if len(self.samples) < n:
                return
            i = np.array([s[0] for s in self.samples[:n]], dtype=np.int64)
            q = np.array([s[1] for s in self.samples[:n]], dtype=np.int64)
            signs = 1 - 2 * np.array(CODES[self.prn], dtype=np.int64)
            ti, tq, self.code_total, self.carr = correlate_period(
                i, q, signs, self.code_total, self.carr, code_fcw, carr_fcw, self.tap_en)
            del self.samples[:n]
            self.held, self.cur = (ti, tq), None
