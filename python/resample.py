"""Shrink the recording: 25 MS/s int16 I/Q -> 2.048 MS/s 2-bit I/Q.
** GPS Signal Preprocessing

Reduce the size of the original TEXBAT recording
before performing satellite acquisition and tracking.

1. Filter Design:
   Designs a low-pass FIR filter to preserve frequencies
   within 0.9 MHz and suppress unwanted higher frequencies
   to prevent aliasing during resampling.

2. Resampling:
   Reduces the sampling rate from 25 MS/s to 2.048 MS/s
   using rational resampling factors of 256 and 3125.
   The recording is processed in chunks to reduce memory
   usage. Padding provides neighboring samples so that
   filtering remains accurate near chunk boundaries.
   The extra padding is discarded after resampling.

3. Quantization:
   Maps each I and Q component to one of four possible
   values (-3, -1, +1, +3), preserving its sign and
   relative magnitude.

   This allows each component to be represented using
   two bits at the expense of some signal information.
   Currently, these values are stored as int8.
"""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy.signal import firwin, kaiserord, resample_poly

from spectrum import RAW_FILE, RAW_FS, spectrum

# 25 MS/s x 256 / 3125 = 2.048 MS/s exactly
UP, DOWN = 256, 3125
FS = RAW_FS * UP / DOWN

FLOAT_FILE = "data/cleanStatic_2048k_float32.bin"  # unquantized, for comparison
QUANT_FILE = "data/cleanStatic_2048k_2bit.bin"     # -3,-1,+1,+3, one int8 per value

CHUNK = 800 * DOWN  # 0.1 s of input
PAD = DOWN          # extra input on each side, longer than half the filter


def design_filter():
    """Low-pass: keep up to 0.9 MHz, 60 dB down from 1.024 MHz (the new limit)."""
    keep, stop = 0.9e6, FS / 2
    nyquist = RAW_FS * UP / 2  # resample_poly filters at 256 x the input rate
    taps, beta = kaiserord(60, (stop - keep) / nyquist)
    return firwin(taps | 1, (keep + stop) / 2 / nyquist, window=("kaiser", beta))


class Resampler:
    """Resamples a recording that arrives in pieces, as if it came all at once.

    Each 0.1 s chunk is filtered with PAD real neighbouring samples on both sides,
    which are then cut off, so the chunks join without seams. `tail` holds the
    samples still needed for the next chunk. Saving it is enough to stop and
    continue later.
    """

    def __init__(self, taps, tail=None):
        self.taps = taps
        # nothing comes before the recording, so start with zeros
        self.tail = np.zeros(2 * PAD, np.float32) if tail is None else tail

    def feed(self, raw):
        """Take I,Q,I,Q,... and return the resampled complex samples that are ready."""
        data = np.concatenate([self.tail, np.asarray(raw, dtype=np.float32)])
        out, at = [], 0
        while len(data) - at >= 2 * (CHUNK + 2 * PAD):
            out.append(self._filter(data[at:at + 2 * (CHUNK + 2 * PAD)]))
            at += 2 * CHUNK
        self.tail = data[at:].copy()
        return np.concatenate(out) if out else np.empty(0, np.complex64)

    def finish(self):
        """Return the last samples, as if zeros follow the recording."""
        left = len(self.tail) // 2 - PAD  # samples not converted yet
        ready = self.feed(np.zeros(2 * PAD, np.float32)) if left >= CHUNK else None
        keep = (left - (CHUNK if ready is not None else 0)) // DOWN * DOWN
        data = np.concatenate([self.tail, np.zeros(2 * PAD, np.float32)])
        last = self._filter(data[:2 * (keep + 2 * PAD)]) if keep else np.empty(0, np.complex64)
        return last if ready is None else np.concatenate([ready, last])

    def _filter(self, pairs):
        y = resample_poly(np.ascontiguousarray(pairs).view(np.complex64), UP, DOWN,
                          window=self.taps)
        extra = PAD // DOWN * UP
        return y[extra:len(y) - extra].astype(np.complex64)


def resample_chunks(raw, taps):
    """Yield resampled complex chunks from a whole array of I,Q,I,Q,..."""
    stream = Resampler(taps)
    for start in range(0, len(raw), 2 * CHUNK):
        yield stream.feed(raw[start:start + 2 * CHUNK])
    yield stream.finish()


def quantize_2bit(v, sigma):
    """Real values -> -3, -1, +1, +3 (a sign bit and a bigger-than-sigma bit)."""
    size = np.where(np.abs(v) > sigma, 3, 1)
    return np.where(v < 0, -size, size).astype(np.int8)


def convert():
    raw = np.memmap(RAW_FILE, dtype="<i2", mode="r")
    sigma = None
    with open(FLOAT_FILE, "wb") as f_float, open(QUANT_FILE, "wb") as f_quant:
        for y in resample_chunks(raw, design_filter()):
            iq = y.view(np.float32)  # I,Q,I,Q,...
            if sigma is None and len(iq):
                sigma = iq.std()  # set once from the first 0.1 s, then fixed
            iq.tofile(f_float)
            quantize_2bit(iq, sigma).tofile(f_quant)
    return sigma


def load_float(count=-1):
    return np.fromfile(FLOAT_FILE, dtype=np.complex64, count=count)


def load_2bit(count=-1):
    iq = np.fromfile(QUANT_FILE, dtype=np.int8, count=2 * count if count > 0 else -1)
    return iq.astype(np.float32).view(np.complex64)


def plot_before_after(out):
    raw = np.fromfile(RAW_FILE, dtype="<i2", count=2 * int(RAW_FS)).astype(np.float32)
    raw = raw.view(np.complex64)
    y, q = load_float(int(FS)), load_2bit(int(FS))
    q = q * np.vdot(q, y).real / np.vdot(q, q).real  # back to the same volume
    f0, p0 = spectrum(raw, RAW_FS)
    f1, p1 = spectrum(y, FS, 1024)
    f2, p2 = spectrum(q, FS, 1024)
    ref = np.median(p0)

    fig, (a, b) = plt.subplots(2, 1, figsize=(9, 7.5), layout="constrained")
    a.axvspan(-FS / 2e6, FS / 2e6, color="#ececea", lw=0)
    a.plot(f0 / 1e6, p0 - ref, color="#257de0", lw=1.2)
    a.set_title("Before: 25 MS/s, 16-bit (gray = the part we keep)", loc="left")
    a.set_xlim(-RAW_FS / 2e6, RAW_FS / 2e6)
    b.plot(f1 / 1e6, p1 - ref, color="#257de0", lw=1.5, label="Resampled, unquantized")
    b.plot(f2 / 1e6, p2 - ref, color="#f47230", lw=1.5, label="Resampled, 2-bit")
    b.set_title("After: 2.048 MS/s", loc="left")
    b.set_xlim(-FS / 2e6, FS / 2e6)
    b.legend(frameon=False, loc="lower center")
    for ax in (a, b):
        ax.set_xlabel("Offset from recording center (MHz)")
        ax.set_ylabel("Power density (dB)")
        ax.grid(color="#e4e4e0", lw=0.6)
        ax.spines[["top", "right"]].set_visible(False)
    fig.savefig(out, dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    sigma = convert()
    y, q = load_float(), load_2bit()
    print(f"{len(y)} samples = {len(y) / FS:.3f} s at {FS / 1e6} MS/s, sigma {sigma:.1f}")
    levels, counts = np.unique(q.view(np.float32), return_counts=True)
    print("2-bit levels:", {int(v): f"{c / counts.sum():.1%}" for v, c in zip(levels, counts)})
    match = abs(np.vdot(q, y)) ** 2 / (np.vdot(q, q).real * np.vdot(y, y).real)
    print(f"2-bit vs unquantized match {match:.1%}: expect about {-10 * np.log10(match):.2f} dB SNR loss")
    plot_before_after("plots/spectrum_before_after.png")
    print("saved plots/spectrum_before_after.png")
