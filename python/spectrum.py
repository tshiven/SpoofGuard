"""Load the raw recording and plot its spectrum.

Run from the repo root with: python python/spectrum.py
"""
# This program reads a specified duration of raw GPS data
# from the downloaded TEXBAT recording.
#
# It uses the starting time, duration and sampling rate
# to determine which I/Q samples to read from the file.
# After checking that sufficient data exists, it combines
# the I and Q values into complex samples (I + jQ).
#
# Welch's method divides the signal into overlapping
# segments, calculates their power spectral densities,
# and averages them to obtain a smoother spectrum.
#
# The spectrum is converted to decibels and normalized
# relative to its median level, allowing us to visualize
# which frequency regions contain relatively more power.
#
# This serves as an initial sanity check of the recorded
# GPS data before preprocessing and satellite acquisition.

import matplotlib

matplotlib.use("Agg")  # draw straight to a file, no window needed
import matplotlib.pyplot as plt
import numpy as np
from scipy.signal import welch

RAW_FILE = "data/cleanStatic_first1GB.bin"
RAW_FS = 25e6  # samples per second


def load_raw(path=RAW_FILE, seconds=1.0, start=0.0):
    """Read int16 I,Q,I,Q,... and return complex samples I + jQ."""
    first = round(start * RAW_FS)
    count = round(seconds * RAW_FS)
    # one complex sample = 2 numbers x 2 bytes = 4 bytes
    pairs = np.fromfile(path, dtype="<i2", count=2 * count, offset=4 * first)
    if len(pairs) < 2 * count:
        raise ValueError(f"{path} ends before {start + seconds} s")
    return pairs[0::2].astype(np.float32) + 1j * pairs[1::2].astype(np.float32)


def spectrum(x, fs, nfft=4096):
    """Averaged power spectrum: (frequency in Hz, power density in dB)."""
    f, p = welch(x, fs, nperseg=nfft, return_onesided=False, detrend=False)
    return np.fft.fftshift(f), 10 * np.log10(np.fft.fftshift(p))


def plot_spectrum(x, fs, title, out):
    f, p = spectrum(x, fs)
    p = p - np.median(p)  # 0 dB = the typical level in this plot
    fig, ax = plt.subplots(figsize=(9, 4.5), layout="constrained")
    ax.plot(f / 1e6, p, color="#2a78d6", lw=1.2)
    ax.set_title(title, loc="left")
    ax.set_xlabel("Offset from recording center (MHz)")
    ax.set_ylabel("Power density (dB, relative to median)")
    ax.set_xlim(-fs / 2e6, fs / 2e6)
    ax.grid(color="#e4e4e0", lw=0.6)
    ax.spines[["top", "right"]].set_visible(False)
    fig.savefig(out, dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    x = load_raw(seconds=1.0)
    plot_spectrum(x, RAW_FS, "cleanStatic: raw recording, 25 MS/s, 1 s average",
                  "plots/spectrum_raw_25msps.png")
    print("saved plots/spectrum_raw_25msps.png")
