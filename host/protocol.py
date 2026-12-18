"""SpoofGuard wire protocol: frame building and parsing, shared by the host script and
the cocotb tests (so the tests exercise exactly what the real host sends).

A frame is   A5 | TYPE | LEN | PAYLOAD (LEN bytes) | CHK   with CHK = XOR of TYPE..PAYLOAD.
Host -> FPGA: LOAD, FCW, CTRL, DATA, PING, TAPS.  FPGA -> host: ACK and RESULT.
Samples travel packed two per byte, {I[1:0], Q[1:0]} per nibble, first sample in the
high nibble, using hw_model's 2-bit encoding (sign, magnitude). See rtl/proto_rx.v
and rtl/proto_tx.v for the hardware side.
"""
from dataclasses import dataclass

SYNC = 0xA5
LOAD, FCW, CTRL, DATA, PING, TAPS = 1, 2, 3, 4, 5, 6
ACK, RESULT = 0x80, 0x82
EXPECT_LEN = {ACK: 6, RESULT: 30}   # payload length of each FPGA -> host frame
MAX_DATA = 255                     # payload bytes per DATA frame = 510 samples

ERR_BITS = {0: "checksum", 1: "length/type", 2: "no buffer room", 3: "uart framing",
            4: "timeout", 5: "fcw queue full", 6: "result lost"}
TAP_NAMES = ["VE", "E", "EM", "P", "LM", "L", "VL"]


def checksum(body):
    x = 0
    for b in body:
        x ^= b
    return x


def frame(ftype, payload=b""):
    body = bytes([ftype, len(payload)]) + bytes(payload)
    return bytes([SYNC]) + body + bytes([checksum(body)])


def load(prn, tap_en=0x7F):
    return frame(LOAD, bytes([prn & 0x3F, tap_en & 0x7F]))


def fcw(code_fcw, carr_fcw):
    return frame(FCW, (code_fcw & 0xFFFFFFFF).to_bytes(4, "big") + (carr_fcw & 0xFFFFFFFF).to_bytes(4, "big"))


def ctrl(play=False, lockstep=True, flush=False, clr_err=False, rate=1):
    flags = int(play) | int(lockstep) << 1 | int(flush) << 2 | int(clr_err) << 3
    return frame(CTRL, bytes([flags]) + rate.to_bytes(2, "big"))


def taps(tap_en):
    return frame(TAPS, bytes([tap_en & 0x7F]))


def ping():
    return frame(PING)


def pack_samples(i_bits, q_bits):
    """2-bit I and Q codes (0..3) -> bytes, two samples each. Needs an even count."""
    if len(i_bits) != len(q_bits) or len(i_bits) % 2:
        raise ValueError("need equal, even-length I and Q")
    nib = [((int(i) & 3) << 2) | (int(q) & 3) for i, q in zip(i_bits, q_bits)]
    return bytes(a << 4 | b for a, b in zip(nib[0::2], nib[1::2]))


def data_frames(payload):
    """Split packed sample bytes into DATA frames of at most MAX_DATA bytes."""
    return [frame(DATA, payload[k:k + MAX_DATA]) for k in range(0, len(payload), MAX_DATA)]


def _signed16(hi, lo):
    v = hi << 8 | lo
    return v - 65536 if v & 0x8000 else v


@dataclass
class Ack:
    last_type: int
    status: int
    err: int
    free: int
    results_sent: int

    @property
    def errors(self):
        return [name for bit, name in ERR_BITS.items() if self.err >> bit & 1]

    @property
    def fcw_queued(self):
        return self.status >> 4 & 3

    playing = property(lambda s: bool(s.status & 1))
    stalled = property(lambda s: bool(s.status >> 3 & 1))
    buffer_empty = property(lambda s: bool(s.status >> 2 & 1))


@dataclass
class Result:
    seq: int
    sum_en: int
    i: list          # 7 signed sums, tap order VE..VL
    q: list


class Parser:
    """Incremental FPGA -> host frame parser. feed() returns completed Ack/Result
    objects; bad frames are counted in .bad and skipped (resync on the next A5)."""

    def __init__(self):
        self.buf = bytearray()
        self.bad = 0

    def feed(self, data):
        self.buf += data
        out = []
        while True:
            while self.buf and self.buf[0] != SYNC:
                del self.buf[0]
            if len(self.buf) < 3:
                return out
            if EXPECT_LEN.get(self.buf[1]) != self.buf[2]:   # not a real header: noise
                self.bad += 1
                del self.buf[0]
                continue
            total = 4 + self.buf[2]
            if len(self.buf) < total:
                return out
            body = bytes(self.buf[1:total - 1])
            if checksum(body) != self.buf[total - 1]:
                self.bad += 1
                del self.buf[0]            # drop this A5, hunt for the next
                continue
            del self.buf[:total]
            ftype, payload = body[0], body[2:]
            if ftype == ACK and len(payload) == 6:
                out.append(Ack(payload[0], payload[1], payload[2],
                               payload[3] << 8 | payload[4], payload[5]))
            elif ftype == RESULT and len(payload) == 30:
                s = payload[2:]
                out.append(Result(payload[0], payload[1],
                                  [_signed16(s[2 * k], s[2 * k + 1]) for k in range(7)],
                                  [_signed16(s[14 + 2 * k], s[15 + 2 * k]) for k in range(7)]))
            else:
                self.bad += 1


def ack_frame(last_type, status, err, free, results_sent):
    """FPGA -> host ACK (used by host/fake_fpga.py and tests)."""
    return frame(ACK, bytes([last_type, status, err, free >> 8 & 255, free & 255, results_sent & 255]))


def result_frame(seq, sum_en, i, q):
    body = bytes([seq & 255, sum_en & 127])
    for v in list(i) + list(q):
        body += (v & 0xFFFF).to_bytes(2, "big")
    return frame(RESULT, body)
