"""Find which GPS satellites are in the recording (FFT acquisition).

For each PRN, try every Doppler (-5 to +5 kHz) and every code shift, and
measure how well the recording matches that satellite's C/A code.

Run from the repo root with: python python/acquisition.py
"""
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy.fft import fft, ifft
from scipy.stats import gamma

from ca_code import TAPS, ca_code
from resample import FS, load_2bit, load_float

N = round(FS / 1000)                     # 2048 samples = 1 ms = one code period
BLOCKS = 10                              # number of 1 ms results added together
DOPPLERS = np.arange(-5000, 5001, 500)   # Hz
CHIPS_PER_SAMPLE = 1023 / N

# We accept a 1 % chance that any of the 32 PRNs is found by mistake.
FALSE_ALARM = 0.01

# What the threshold would be if the recording held only noise: each 1 ms power
# is then exponential, so a sum of 10 follows a gamma(10) distribution.
# This is too low for real data, because strong satellites leak a little into
# every other code. It is printed only for comparison; see measure_threshold().
CELLS = len(TAPS) * len(DOPPLERS) * N
NOISE_ONLY_THRESHOLD = gamma.isf(FALSE_ALARM / CELLS, BLOCKS) / BLOCKS


def sampled_code(prn):
    """One code period as +1/-1, sampled at FS (about 2 samples per chip)."""
    return sample(1 - 2 * np.array(ca_code(prn)))


def sample(chips):
    return chips[np.arange(N) * 1023 // N]


def doppler_ffts(x):
    """Undo each trial Doppler, cut into 1 ms rows, and FFT every row."""
    x = x[:BLOCKS * N]
    if len(x) < BLOCKS * N:
        raise ValueError(f"need {BLOCKS} ms of samples")
    t = np.arange(BLOCKS * N) / FS
    wiped = x * np.exp(-2j * np.pi * DOPPLERS[:, None] * t)
    return fft(wiped.reshape(len(DOPPLERS), BLOCKS, N).astype(np.complex64))


def correlate(ffts, code):
    """Return power[doppler, code shift], scaled so the mean noise is 1."""
    # multiplying FFTs correlates with all 2048 code shifts at once
    corr = ifft(ffts * np.conj(fft(code.astype(np.complex64))))
    power = np.sum(corr.real ** 2 + corr.imag ** 2, axis=1)  # add the 10 rows
    # The median ignores a satellite's peak. Convert median noise to mean noise.
    return power / (np.median(power) * BLOCKS / gamma.median(BLOCKS))


def search(x, code):
    return correlate(doppler_ffts(x), code)


def best(power):
    """Return (Doppler in Hz, code shift in chips, peak strength)."""
    d, s = np.unravel_index(np.argmax(power), power.shape)
    return int(DOPPLERS[d]), s * CHIPS_PER_SAMPLE, power[d, s]


def unused_chips():
    """13 valid codes from G2 tap pairs that PRN 1-32 don't use: a "no satellite" check."""
    pairs = set(combinations(range(1, 11), 2)) - set(TAPS.values())
    for pair in sorted(pairs):
        TAPS[0] = pair
        try:
            yield 1 - 2 * np.array(ca_code(0))
        finally:
            del TAPS[0]


def unused_codes():
    """The unused codes, sampled like sampled_code()."""
    return map(sample, unused_chips())


def measure_threshold(x):
    """Set the threshold from codes that no satellite sends.

    Search for the 13 unused codes in every 10 ms window except the first, which
    is the one we test. Any peak there is a false alarm caused by noise plus
    leakage from strong satellites. Return the level that only
    FALSE_ALARM / 32 of those searches exceed.
    """
    codes = list(unused_codes())

    def window_peaks(start):
        ffts = doppler_ffts(x[start:start + BLOCKS * N])
        return [correlate(ffts, code).max() for code in codes]

    starts = range(BLOCKS * N, len(x) - BLOCKS * N + 1, BLOCKS * N)
    with ThreadPoolExecutor() as pool:  # same answer, just uses every CPU core
        peaks = np.concatenate(list(pool.map(window_peaks, starts)))
    return np.quantile(peaks, 1 - FALSE_ALARM / len(TAPS)), peaks


def repeats(first, later, seconds):
    """Is a later peak where a real satellite should have moved to?

    Doppler squeezes the code too, so the shift drifts by Doppler / 1540 chips
    per second. A chance peak has no reason to follow that.
    """
    drift = -first[0] / 1540 * seconds
    miss = (later[1] - first[1] - drift + 511.5) % 1023 - 511.5
    return abs(later[0] - first[0]) <= 500 and abs(miss) < 1.5


def plot_found_and_missing(grids, threshold, found, missing, out):
    fig, axes = plt.subplots(2, 1, figsize=(9, 7), sharex=True, sharey=True,
                             layout="constrained")
    for ax, prn, word in zip(axes, (found, missing), ("found", "not found")):
        doppler, shift, peak = best(grids[prn])
        row = grids[prn][list(DOPPLERS).index(doppler)]
        ax.plot(np.arange(N) * CHIPS_PER_SAMPLE, row, color="#257de0", lw=1)
        ax.axhline(threshold, color="#f47230", lw=1.2, ls="--",
                   label=f"Threshold {threshold:.2f}")
        ax.set_title(f"PRN {prn} {word}: peak {peak:.1f} at {shift:.1f} chips, "
                     f"{doppler:+d} Hz", loc="left")
        ax.set_ylabel("Power (1 = mean noise)")
        ax.grid(color="#e4e4e0", lw=0.6)
        ax.spines[["top", "right"]].set_visible(False)
        ax.legend(frameon=False, loc="upper right")
    axes[0].set_xlim(0, 1023)
    axes[0].set_ylim(bottom=0)
    axes[1].set_xlabel("Code shift (chips)")
    fig.savefig(out, dpi=150)
    plt.close(fig)


def main():
    signals = {"float32": load_float(), "2-bit": load_2bit()}
    codes = {prn: sampled_code(prn) for prn in TAPS}
    later = 5  # seconds
    grids, results, again, limits = {}, {}, {}, {}
    print(f"Noise-only threshold would be {NOISE_ONLY_THRESHOLD:.2f}")
    for name, x in signals.items():
        limits[name], peaks = measure_threshold(x)
        print(f"{name}: threshold {limits[name]:.2f}, from {len(peaks)} searches for unused "
              f"codes ({np.mean(peaks > NOISE_ONLY_THRESHOLD):.0%} of them beat the noise-only one)")
        ffts, ffts_later = doppler_ffts(x), doppler_ffts(x[round(later * FS):])
        grids[name] = {prn: correlate(ffts, c) for prn, c in codes.items()}
        results[name] = {prn: best(g) for prn, g in grids[name].items()}
        again[name] = {prn: repeats(results[name][prn], best(correlate(ffts_later, c)), later)
                       for prn, c in codes.items()}

    print("\n     |              float32               |               2-bit")
    print(" PRN |    Hz   chips    peak  result      |    Hz   chips    peak  result")
    for prn in codes:
        parts = []
        for name in signals:
            doppler, shift, peak = results[name][prn]
            word = "FOUND" if peak > limits[name] else "not found"
            parts.append(f"{doppler:+5d}  {shift:6.1f}  {peak:6.2f}  {word:9s}")
        print(f"  {prn:2d} | {parts[0]}  | {parts[1]}")

    print()
    for name in signals:
        hits = [prn for prn in codes if results[name][prn][2] > limits[name]]
        print(f"{name}: found {len(hits)}: {hits}")
        print(f"  same satellite again {later} s later: {[p for p in codes if again[name][p]]}")
        if len(hits) < 4:
            print("  FEWER THAN 4 satellites: not enough for a position fix")
    loss = [10 * np.log10((results["float32"][p][2] - 1) / (results["2-bit"][p][2] - 1))
            for p in hits]
    if hits:
        print(f"2-bit loses {np.mean(loss):.2f} dB of signal-to-noise on average")

    r = results["2-bit"]
    misses = [prn for prn in codes if prn not in hits]
    if hits and misses:
        out = "plots/acquisition_found_missing.png"
        # strongest satellite, and the weakest PRN, which has no sign of a signal
        plot_found_and_missing(grids["2-bit"], limits["2-bit"],
                               max(hits, key=lambda p: r[p][2]),
                               min(misses, key=lambda p: r[p][2]), out)
        print(f"saved {out}")


if __name__ == "__main__":
    main()
