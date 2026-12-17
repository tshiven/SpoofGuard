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
                   code_phase=self.code_total & MASK32)
        out["cos"], out["sin"] = LUT[self.carr >> 29]
        self.code_total = (self.code_total + code_fcw) % (CODE_LEN << 32)
        self.carr = (self.carr + carr_fcw) & MASK32
        return out


def mix(i, q, cos, sin):
    """carrier_mixer.v: (I + jQ) * (cos - j sin), as in tracking.py's x * exp(-j theta)."""
    return i * cos + q * sin, q * cos - i * sin
