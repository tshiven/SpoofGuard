"""Bit-exact Python models of the RTL blocks. The cocotb tests compare against these.

Everything here is integer arithmetic that matches the Verilog exactly; nothing is
rounded or approximated. Sample encoding on the FPGA: 2 bits {sign, mag},
value = (-1 if sign else +1) * (3 if mag else 1), the same -3/-1/+1/+3 as
resample.quantize_2bit.
"""
from ca_code import TAPS, ca_code

MASK32 = (1 << 32) - 1
CODE_LEN = 1023
CODES = {prn: ca_code(prn) for prn in TAPS}

# carrier_lut.v: cos/sin at the middle of each 45-degree slice, quantized to +-1/+-2
LUT = [(2, 1), (1, 2), (-1, 2), (-2, 1), (-2, -1), (-1, -2), (1, -2), (2, -1)]


def code_fcw(doppler_hz, fs=2.048e6):
    """Code NCO word: chip rate with carrier aiding (Doppler / 1540), per sample."""
    return round((1.023e6 + doppler_hz / 1540) / fs * 2**32) & MASK32


def carr_fcw(doppler_hz, fs=2.048e6):
    """Carrier NCO word, two's complement (negative Doppler wraps the other way)."""
    return round(doppler_hz / fs * 2**32) & MASK32


def encode_sample(v):
    """-3/-1/+1/+3 -> 2-bit {sign, mag}."""
    return (int(v < 0) << 1) | int(abs(v) == 3)


def decode_sample(bits):
    return (-1 if bits & 2 else 1) * (3 if bits & 1 else 1)


class NcoChannel:
    """nco_channel.v: what each sample after `load` reports (state before its step)."""

    def __init__(self, prn=1):
        self.load(prn)

    def load(self, prn):
        self.code = CODES.get(prn, CODES[1])  # invalid PRN -> PRN 1, like the RTL
        self.code_total = 0                   # chips * 2^32, mod 1023 * 2^32
        self.carr = 0

    def sample(self, code_fcw, carr_fcw):
        index = self.code_total >> 32
        out = dict(chip=self.code[index], epoch=int(index == CODE_LEN - 1),
                   code_phase=self.code_total & MASK32,
                   chip_prev=self.code[(index - 1) % CODE_LEN],
                   chip_next=self.code[(index + 1) % CODE_LEN])
        out["cos"], out["sin"] = LUT[self.carr >> 29]
        self.code_total = (self.code_total + code_fcw) % (CODE_LEN << 32)
        self.carr = (self.carr + carr_fcw) & MASK32
        return out


def mix(i, q, cos, sin):
    """carrier_mixer.v: (I + jQ) * (cos - j sin), as in tracking.py's x * exp(-j theta)."""
    return i * cos + q * sin, q * cos - i * sin


# Correlator taps, in tracking.py's order and offsets (+ = early), in quarter chips.
TAP_NAMES = ["VE", "E", "EM", "P", "LM", "L", "VL"]
TAP_QUARTERS = [4, 2, 1, 0, -1, -2, -4]
THREE_TAP = 0b0101010    # E, P, L  (bit n = tap n)
SEVEN_TAP = 0b1111111


def tap_chips(prev, cur, nxt, quarter):
    """tap_select.v: chip each tap sees. Tap n reads chip floor(P + offset_n); with
    P = index + (quarter + f) / 4 and a whole-quarter offset that is
    index + floor((quarter + offset_quarters) / 4), i.e. -1, 0 or +1."""
    return [(prev, cur, nxt)[(quarter + o) // 4 + 1] for o in TAP_QUARTERS]


def wrap(value, bits):
    """Two's complement wrap to `bits` bits, as a signed int."""
    value &= (1 << bits) - 1
    return value - (1 << bits) if value >> (bits - 1) else value


class AccumDump:
    """accum_dump.v. clock() is one rising edge; returns the dump (i, q, sum_en)
    that becomes visible after that edge, or None."""

    def __init__(self, n=7, aw=16, tap_en=SEVEN_TAP):
        self.n, self.aw = n, aw
        self.reset(tap_en)

    def reset(self, tap_en):
        self.i = [0] * self.n
        self.q = [0] * self.n
        self.en = tap_en

    def clock(self, i_in, q_in, tap_chip, tap_en, dump):
        """One valid sample. tap_chip: list of 0/1 per tap."""
        terms = [(-i_in, -q_in) if c else (i_in, q_in) for c in tap_chip]
        out = None
        if dump:
            on = [(self.en >> k) & 1 for k in range(self.n)]
            out = ([self.i[k] if on[k] else 0 for k in range(self.n)],
                   [self.q[k] if on[k] else 0 for k in range(self.n)], self.en)
            for k in range(self.n):
                if (tap_en >> k) & 1:
                    self.i[k], self.q[k] = (wrap(t, self.aw) for t in terms[k])
            self.en = tap_en
        else:
            for k in range(self.n):
                if (self.en >> k) & 1:
                    self.i[k] = wrap(self.i[k] + terms[k][0], self.aw)
                    self.q[k] = wrap(self.q[k] + terms[k][1], self.aw)
        return out


class CorrelatorChannel:
    """correlator_channel.v at the sample level: feed samples in order; returns the
    dump each one causes (or None). Pipeline timing is the testbench's job."""

    def __init__(self, prn=1, aw=16, tap_en=SEVEN_TAP):
        self.nco, self.acc = NcoChannel(prn), AccumDump(7, aw, tap_en)
        self.last_epoch = 0

    def load(self, prn, tap_en):
        self.nco.load(prn)
        self.acc.reset(tap_en)
        self.last_epoch = 0

    def nco_step(self, code_fcw, carr_fcw):
        """Done when the sample enters (sample_en); returns the NCO outputs."""
        return self.nco.sample(code_fcw, carr_fcw)

    def accumulate(self, i_bits, q_bits, o, tap_en):
        """Done when the mixed sample reaches the accumulators."""
        i, q = mix(decode_sample(i_bits), decode_sample(q_bits), o["cos"], o["sin"])
        chips = tap_chips(o["chip_prev"], o["chip"], o["chip_next"], o["code_phase"] >> 30)
        dump = self.last_epoch and not o["epoch"]
        self.last_epoch = o["epoch"]
        return self.acc.clock(i, q, chips, tap_en, dump)
