"""Add a synthetic spoofer to the clean recording, so attacks can be controlled exactly.

TEXBAT has only a few attacks, and they move the correlation peak in ways a 3-tap
detector already sees. To find what 3 taps miss, this file builds a counterfeit of
one satellite: the same C/A code and navigation bits, a chosen delay tau (chips,
+ = late) and power relative to the real signal, and a carrier that slowly beats
against the real one (a spoofer that is not carrier-phase aligned). The counterfeit
is band-limited like the recording, added to the float recording, quantized with
the recording's own fixed 2-bit threshold, and tracked by hw_tracker. The start
time and geometry are known exactly, which TEXBAT does not provide.

The real signal's code phase, Doppler, bits and strength come from the float
tracker's results on clean300 (validate_hw.py), so the counterfeit lines up with it.

    python python/inject.py               all scenarios on PRNS
Output: data/inj_<scenario>_prnNN.npz (same fields as tracking results)
"""
import sys
from multiprocessing import Pool

import numpy as np
from scipy.signal import firwin, resample_poly

from hw_model import CODES
from hw_tracker import HwTracker
from resample import FS, quantize_2bit
from sqm import bit_signs
from tracking import CHIP_RATE, P, read_chunks

PRNS = (13, 7, 20, 32)          # strong to weakest (49, 45, 40, 36 dB-Hz)
ON, END = 70.0, 130.0           # s: attack starts after the detector has learned (5-37 s)
BEAT = 0.1                      # Hz: carrier offset from the real signal
OVERSAMPLE = 4
TAPS = firwin(129, 0.96e6, fs=OVERSAMPLE * FS)   # like the 0.9 MHz resampling filter


def scenario(name):
    """(power vs real signal in dB, tau(t) in chips) for each named attack."""
    ramp = lambda t: np.clip((t - ON) * 0.025, 0, 1.5)        # 0 -> 1.5 chips in 60 s
    table = {
        "off025": (-3, lambda t: np.full_like(t, 0.25)),
        "off05": (-3, lambda t: np.full_like(t, 0.5)),
        "off10": (-3, lambda t: np.full_like(t, 1.0)),
        "off15": (-3, lambda t: np.full_like(t, 1.5)),
        "drag": (3, ramp),
    }
    return table[name]


class Counterfeit:
    def __init__(self, prn, reference, ratio_db, tau, seed=0):
        self.chips = (1 - 2 * np.array(CODES[prn])).astype(np.float32)
        t, shift, dop = reference["time"], reference["code_shift"], reference["doppler"]
        self.t, self.shift, self.dop = t, shift, dop
        # carrier phase (cycles) at each row start, as the float tracker's NCO had it
        self.turns = np.r_[0, np.cumsum(dop[:-1] * np.diff(t))]
        first, sign = bit_signs(reference["I"][:, P].astype(float))
        bits = np.sign(reference["I"][:, P]).astype(np.float32)
        bits[first:first + len(sign)] = sign
        self.bits = bits
        # real signal amplitude per sample: bit-wiped prompt over a 1 s average
        wiped = np.convolve(reference["I"][:, P] * bits, np.ones(1000) / 1000, "same")
        self.amp = wiped / (FS * 1e-3 * self._gain())
        self.scale = 10 ** (ratio_db / 20)
        self.tau = tau
        self.phase0 = np.random.default_rng(seed).uniform()

    def _gain(self):
        """Prompt correlation of a unit filtered code with the tracker's replica, per sample."""
        n = np.arange(2048)
        pos = n * CHIP_RATE / FS
        x = self._waveform_any(pos)
        return float(np.real(x @ self.chips[np.floor(pos).astype(int) % 1023]) / len(n))

    def signal(self, n0, count):
        """Counterfeit for samples n0 .. n0+count-1 (zero before ON)."""
        t = (n0 + np.arange(count)) / FS
        out = np.zeros(count, np.complex64)
        on = t >= ON
        if not on.any():
            return out
        t = t[on]
        row = np.clip(np.searchsorted(self.t, t, "right") - 1, 0, len(self.t) - 1)
        position = t * CHIP_RATE - np.interp(t, self.t, self.shift) - self.tau(t)
        code = self._waveform_any(position)
        turns = self.turns[row] + self.dop[row] * (t - self.t[row]) + BEAT * t + self.phase0
        out[on] = (self.scale * self.amp[row] * self.bits[row] * code *
                   np.exp(2j * np.pi * turns)).astype(np.complex64)
        return out

    def _waveform_any(self, position):
        # positions are nearly uniformly spaced; filter in 0.1 s pieces for accuracy
        out = np.empty(len(position))
        for s in range(0, len(position), 204_800):
            p = position[s:s + 204_800]
            fine_step = np.diff(p).mean() if len(p) > 1 else CHIP_RATE / FS
            pad = 4 * 40   # multiple of OVERSAMPLE, so decimated samples stay on the grid
            fine = p[0] + (np.arange(OVERSAMPLE * len(p) + 2 * pad) - pad) * fine_step / OVERSAMPLE
            y = resample_poly(self.chips[np.floor(fine).astype(int) % 1023], 1, OVERSAMPLE,
                              window=TAPS)
            out[s:s + len(p)] = y[pad // OVERSAMPLE:pad // OVERSAMPLE + len(p)]
        return out


def run(job):
    name, prn = job
    with np.load(f"data/val_clean300_float_prn{prn:02d}.npz") as f:
        ref = {k: f[k] for k in f.files}
    with np.load("data/clean300_progress.npz") as f:
        sigma = float(f["sigma"])
    ratio, tau = scenario(name)
    fake = Counterfeit(prn, ref, ratio, tau, seed=prn)
    tracker = HwTracker(prn, float(ref["start_shift"]), float(ref["start_doppler"]),
                        delay=1, preload=True)
    n0 = 0
    for chunk in read_chunks("data/clean300_2048k_float32.bin"):
        if n0 >= END * FS:
            break
        x = chunk + fake.signal(n0, len(chunk))
        iq = quantize_2bit(x.view(np.float32), sigma).astype(np.int64)
        tracker.process(iq[0::2], iq[1::2])
        n0 += len(chunk)
    r = tracker.results()
    np.savez(f"data/inj_{name}_prn{prn:02d}.npz", prn=prn, on=ON, scenario=name, **r)
    return name, prn


def main(names):
    jobs = [(name, prn) for name in names for prn in PRNS]
    with Pool() as pool:
        for name, prn in pool.imap_unordered(run, jobs):
            print(f"{name} PRN {prn} done", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:] or ["off025", "off05", "off10", "off15", "drag"])
