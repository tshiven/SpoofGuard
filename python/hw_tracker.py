"""Track a satellite the way the FPGA will: integer correlator, host-side loops.

This is the bridge between the RTL and the float research code. The correlation
is bit-exact with correlator_channel.v (2-bit samples, 32-bit NCOs, the 8-phase
carrier table, quarter-chip taps, 16-bit accumulate-and-dump). The PLL/DLL are the
same loops as tracking.py, run in float, as the host PC will run them. Each 1 ms
dump is turned into new frequency words (FCWs) for the NCOs.

One timing difference from tracking.py is real and is modeled: the FPGA reports a
period's sums only after the next period has started, so new FCWs reach the
hardware one period later (DELAY = 1). FCWs change only at period boundaries
(double-buffered), so every period is integrated at one fixed rate. DELAY = 0
reproduces tracking.py's timing, e.g. if playback paused for the host each ms.

The period loop is vectorized with numpy for speed. test_hw_tracker.py checks it
sample by sample against hw_model.CorrelatorChannel, which the RTL tests use.

Output rows match tracking.Tracker.results(), so sqm.py and lock_checks work on it.
"""
import numpy as np

from hw_model import CODES, LUT, MASK32, SEVEN_TAP, TAP_QUARTERS, wrap
from resample import FS
from tracking import (CHIP_RATE, DLL_P, E, L, L1, P, PLL_I, PLL_P, TAP_NAMES, TAP_OFFSETS,
                      code_start)

PERIOD = 1023 << 32                   # code NCO total for one code period
COS = np.array([c for c, _ in LUT])
SIN = np.array([s for _, s in LUT])


def code_word(rate):
    """Chips/s -> 32-bit code FCW (chips per sample * 2^32)."""
    return int(round(rate / FS * 2**32)) & MASK32


def carrier_word(doppler):
    """Hz -> 32-bit carrier FCW, two's complement."""
    return int(round(doppler / FS * 2**32)) & MASK32


def correlate_period(i_in, q_in, signs, code_total, carr, code_fcw, carr_fcw, tap_en, aw=16):
    """One code period through the hardware datapath.

    i_in, q_in: sample values (-3..3) for the whole period, starting at the period's
    first sample. signs: the PRN's chips as +1/-1. code_total and carr are the NCO
    states at the first sample. Returns the dumped (I, Q) per tap as ints, with
    disabled taps 0, and the NCO states at the next period's first sample.
    """
    n = len(i_in)
    s = np.arange(n, dtype=np.int64)
    total = code_total + s * code_fcw               # < 1023 * 2^32 inside a period
    index = total >> 32
    quarter = (total >> 30) & 3
    slot = ((carr + s * carr_fcw) & MASK32) >> 29   # top 3 bits pick the table entry
    cos, sin = COS[slot], SIN[slot]
    mi = (i_in * cos + q_in * sin).astype(np.float64)   # integers, exact in float64
    mq = (q_in * cos - i_in * sin).astype(np.float64)
    out_i, out_q = [0] * 7, [0] * 7
    for k, o in enumerate(TAP_QUARTERS):
        if not (tap_en >> k) & 1:
            continue
        chip_sign = signs[(index + (quarter + o) // 4) % 1023]   # offset -1, 0 or +1 chip
        out_i[k] = wrap(int(chip_sign @ mi), aw)
        out_q[k] = wrap(int(chip_sign @ mq), aw)
    return out_i, out_q, code_total + n * code_fcw - PERIOD, (carr + n * carr_fcw) & MASK32


def period_length(code_total, code_fcw):
    """Samples until the code index wraps from 1022 to 0."""
    return -(-(PERIOD - code_total) // code_fcw)


class HwTracker:
    """Same interface as tracking.Tracker, but the samples are 2-bit integers.

    Starts like tracking.Tracker: skip to the first sample at or after a code period
    start, then `load` the channel there with carrier phase 0. The current RTL loads
    code phase 0, so the replica begins up to one sample (about 0.5 chip) late and
    the 1 Hz DLL needs about 1.5 s to pull it in. preload=True models loading the
    fractional start phase instead, as tracking.Tracker does.
    """

    def __init__(self, prn, shift, doppler, delay=1, tap_en=SEVEN_TAP, preload=False):
        self.signs = 1 - 2 * np.array(CODES[prn], dtype=np.int64)
        self.skip, self.start_phase = code_start(shift, doppler)
        self.delay, self.tap_en = delay, tap_en
        self.doppler = doppler
        self.code_rate = CHIP_RATE * (1 + doppler / L1)
        self.last_pll_error = None
        self.code_total = round(self.start_phase * 2**32) if preload else 0
        self.carr = 0
        words = (code_word(self.code_rate), carrier_word(doppler))
        self.pending = [words] * (delay + 1)   # pending[0] is used by the next period
        self.sample = 0
        self.buf_i = np.empty(0, np.int64)
        self.buf_q = np.empty(0, np.int64)
        self.rows, self.peak_sum = [], 0

    def process(self, i_chunk, q_chunk):
        i = np.concatenate([self.buf_i, i_chunk])
        q = np.concatenate([self.buf_q, q_chunk])
        used = 0
        if self.skip:
            used = min(self.skip, len(i))
            self.skip -= used
            self.sample += used
        while not self.skip:
            code_fcw, carr_fcw = self.pending[0]
            n = period_length(self.code_total, code_fcw)
            if used + n > len(i):
                break
            self.step(i[used:used + n], q[used:used + n], code_fcw, carr_fcw)
            used += n
        self.buf_i, self.buf_q = i[used:].copy(), q[used:].copy()

    def step(self, i, q, code_fcw, carr_fcw):
        start_total = self.code_total
        ti, tq, self.code_total, self.carr = correlate_period(
            i, q, self.signs, self.code_total, self.carr, code_fcw, carr_fcw, self.tap_en)
        self.peak_sum = max(self.peak_sum, *map(abs, ti), *map(abs, tq))
        taps = np.array(ti, float) + 1j * np.array(tq, float)

        # Host side: identical to tracking.Tracker.step.
        pi, pq = taps[P].real, taps[P].imag
        pll_error = np.arctan(pq / pi) / (2 * np.pi) if pi else 0.0
        early, late = abs(taps[E]), abs(taps[L])
        dll_error = 0.5 * (early - late) / (early + late) if early + late else 0.0

        now = self.sample / FS
        # code phase of this period's first sample, in chips, as the float tracker
        # defines it (the hardware's code phase is 0 at the load sample)
        phase = start_total / 2**32
        self.rows.append((now, now * CHIP_RATE - phase, self.doppler, pll_error,
                          dll_error, *taps))
        self.sample += len(i)

        if self.last_pll_error is None:
            self.last_pll_error = pll_error
        self.doppler += PLL_I * pll_error + PLL_P * (pll_error - self.last_pll_error)
        self.last_pll_error = pll_error
        self.code_rate = CHIP_RATE * (1 + self.doppler / L1) + DLL_P * dll_error
        # The words just computed are used `delay` periods from now.
        self.pending = self.pending[1:] + [(code_word(self.code_rate),
                                            carrier_word(self.doppler))]

    def results(self):
        table = np.array(self.rows)
        time, shift, doppler, pll_error, dll_error = table[:, :5].real.T
        shift = shift - 1023 * np.arange(len(shift))
        return dict(time=time, I=table[:, 5:].real.astype(np.float32),
                    Q=table[:, 5:].imag.astype(np.float32), doppler=doppler,
                    code_shift=shift, pll_error=pll_error, dll_error=dll_error,
                    tap_names=np.array(TAP_NAMES), tap_offsets=TAP_OFFSETS,
                    peak_sum=self.peak_sum)


def read_2bit_chunks(path, seconds=0.5):
    """Yield (I, Q) int arrays from a -3/-1/+1/+3 int8 recording."""
    count = 2 * round(seconds * FS)
    with open(path, "rb") as f:
        while len(iq := np.fromfile(f, dtype=np.int8, count=count)):
            iq = iq.astype(np.int64)
            yield iq[0::2], iq[1::2]
