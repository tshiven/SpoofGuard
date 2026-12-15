"""Follow each satellite's Doppler and code phase, 1 ms at a time.

Acquisition gives a rough starting point. Tracking keeps a local copy of the
satellite's signal lined up with the recording, using two feedback loops:
  PLL (carrier): turns the copy's phase until all the signal is in I, none in Q.
  DLL (code):    slides the copy's code until Early and Late are equally strong.

Run from the repo root (acquisition runs first, on the first 10 s):
    python python/tracking.py clean        all satellites found by acquisition
    python python/tracking.py ds2 23 13    only PRN 23 and 13, in recording ds2

Satellites are independent, so each one gets its own CPU core.

Output, one row per millisecond, in data/tracking_<recording>_prnNN.npz:
    time        s, start of each 1 ms block
    I, Q        7 correlator taps per row, in the order of tap_names
    doppler     Hz
    code_shift  chips, same meaning as in acquisition.py, but not wrapped at 1023
    pll_error   cycles
    dll_error   chips (+ = our code copy is behind the signal)
    tap_names, tap_offsets (chips), prn, start_doppler (Hz)
"""
import sys
import time as clock
from multiprocessing import Pool

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from acquisition import best, correlate, doppler_ffts, measure_threshold, sample, unused_chips
from ca_code import TAPS as PRNS
from ca_code import ca_code
from resample import FLOAT_FILE, FS

RECORDINGS = {"clean": FLOAT_FILE, "ds2": "data/ds2_2048k_float32.bin",
              "ds3": "data/ds3_2048k_float32.bin"}
ACQUIRE_SECONDS = 10  # acquisition and its threshold use only the start

T = 1e-3             # integration time, one code period
CHIP_RATE = 1.023e6  # chips per second
L1 = 1575.42e6       # carrier, Hz. Doppler moves the code rate by the same fraction

# Correlator taps: our code copy, shifted by these many chips (+ = early).
# The DLL uses E and L. The other taps only watch the peak's shape.
#   0.5  standard for the DLL: halfway down each side of the peak
#   0.25 about half a sample; closer taps would see almost the same thing
#   1.0  the foot of the peak, where a clean signal has almost nothing left,
#        so a second (spoofed or reflected) signal shows up
# All are powers of two, so the FPGA can make them with simple binary offsets.
TAP_NAMES = ["VE", "E", "EM", "P", "LM", "L", "VL"]
TAP_OFFSETS = np.array([1.0, 0.5, 0.25, 0.0, -0.25, -0.5, -1.0])
E, P, L = (TAP_NAMES.index(name) for name in ("E", "P", "L"))

# Loop bandwidths: wider reacts faster, narrower lets in less noise.
PLL_BANDWIDTH = 15.0  # Hz
DLL_BANDWIDTH = 1.0   # Hz. Can be small: the PLL already supplies the code speed
WN = PLL_BANDWIDTH / 0.53   # standard 2nd-order loop with damping 0.707
PLL_P, PLL_I = 1.414 * WN, WN ** 2 * T
DLL_P = 4 * DLL_BANDWIDTH

SETTLE = 500  # ms ignored by the lock checks while the loops pull in


def chips_of(prn):
    """One code period as +1/-1."""
    return 1 - 2 * np.array(ca_code(prn))


def code_start(shift, doppler):
    """First sample at or after the start of a code period, and its code phase."""
    step = CHIP_RATE * (1 + doppler / L1) / FS  # chips per sample
    first = int(np.ceil(shift / step))
    return first, first * step - shift


def refine_doppler(x, chips, shift, coarse, ms=100):
    """Narrow the Doppler from the nearest 500 Hz to about 1 Hz.

    Remove the code and the coarse Doppler, then sum each half millisecond.
    What is left turns slowly at the Doppler error. Squaring removes the bit
    flips, since (-1)^2 = 1, and doubles the frequency. An FFT then reads it.
    """
    first, phase = code_start(shift, coarse)
    half = round(FS * T / 2)
    n = np.arange(2 * ms * half)
    step = CHIP_RATE * (1 + coarse / L1) / FS
    code = chips[np.floor(phase + n * step).astype(int) % 1023]
    wiped = x[first:first + len(n)] * code * np.exp(-2j * np.pi * coarse * n / FS)
    z = wiped.reshape(-1, half).sum(axis=1)
    size = 1 << 14
    peak = np.argmax(np.abs(np.fft.fft(z ** 2, size)))
    return coarse + np.fft.fftfreq(size, T / 2)[peak] / 2


class Tracker:
    """Tracks one satellite. Feed it samples in chunks of any size."""

    def __init__(self, chips, shift, doppler):
        # One period plus a few chips on both sides, so taps can reach past the
        # ends without wrapping the index. Entry i holds chip i - 2.
        self.chips = np.tile(chips, 3)[1021:2051].astype(np.float32)
        self.n = np.arange(2100)
        self.skip, self.code_phase = code_start(shift, doppler)  # samples, chips
        self.doppler = doppler      # Hz
        self.carrier_phase = 0.0    # cycles
        self.last_pll_error = None
        self.code_rate = CHIP_RATE * (1 + doppler / L1)
        self.sample = 0             # number of samples used so far
        self.buffer = np.empty(0, dtype=np.complex64)
        self.rows = []

    def process(self, chunk):
        """Track every whole code period available, keep the rest for next time."""
        x = np.concatenate([self.buffer, chunk])
        used = 0
        if self.skip:  # wait for the first code period to start
            used = min(self.skip, len(x))
            self.skip -= used
            self.sample += used
        while not self.skip:
            # samples until this code period ends: 2048, sometimes 2047 or 2049
            n = int(np.ceil((1023 - self.code_phase) * FS / self.code_rate))
            if used + n > len(x):
                break
            self.step(x[used:used + n])
            used += n
        self.buffer = x[used:].copy()

    def step(self, x):
        """Correlate one code period, then correct the Doppler and code rate."""
        n = self.n[:len(x)]
        turn = self.carrier_phase + n * self.doppler / FS
        wiped = (x * np.exp(-2j * np.pi * turn)).astype(np.complex64)

        # Read the code at fractional positions: chip 10.75 is inside chip 10.
        position = self.code_phase + n * self.code_rate / FS
        index = (position + (TAP_OFFSETS[:, None] + 2)).astype(np.int32)  # rounds down
        pairs = self.chips.take(index) @ wiped.view(np.float32).reshape(-1, 2)
        taps = pairs[:, 0].astype(float) + 1j * pairs[:, 1]

        # Costas: the angle of P, but the same for P and -P, so bits don't matter.
        i, q = taps[P].real, taps[P].imag
        pll_error = np.arctan(q / i) / (2 * np.pi) if i else 0.0
        # Early stronger than Late means our code copy is behind.
        early, late = abs(taps[E]), abs(taps[L])
        dll_error = 0.5 * (early - late) / (early + late) if early + late else 0.0

        now = self.sample / FS
        self.rows.append((now, now * CHIP_RATE - self.code_phase, self.doppler,
                          pll_error, dll_error, *taps))

        # Move to the start of the next block at the current rates...
        self.sample += len(x)
        self.carrier_phase = (self.carrier_phase + len(x) * self.doppler / FS) % 1
        self.code_phase += len(x) * self.code_rate / FS - 1023
        # ...then correct the rates.
        if self.last_pll_error is None:
            self.last_pll_error = pll_error
        self.doppler += PLL_I * pll_error + PLL_P * (pll_error - self.last_pll_error)
        self.last_pll_error = pll_error
        self.code_rate = CHIP_RATE * (1 + self.doppler / L1) + DLL_P * dll_error

    def results(self):
        table = np.array(self.rows)
        time, shift, doppler, pll_error, dll_error = table[:, :5].real.T
        # each block starts 1023 chips after the last: remove that staircase
        shift = shift - 1023 * np.arange(len(shift))
        return dict(time=time, I=table[:, 5:].real.astype(np.float32),
                    Q=table[:, 5:].imag.astype(np.float32), doppler=doppler,
                    code_shift=shift, pll_error=pll_error, dll_error=dll_error,
                    tap_names=np.array(TAP_NAMES), tap_offsets=TAP_OFFSETS)


def read_chunks(path, seconds=0.5):
    """Yield the recording piece by piece, so it never has to fit in memory."""
    with open(path, "rb") as f:
        while len(x := np.fromfile(f, dtype=np.complex64, count=round(seconds * FS))):
            yield x


def lock_checks(r):
    """Numbers that show whether lock is real. Noise gives the values in ( )."""
    i, q = r["I"][SETTLE:, P].astype(float), r["Q"][SETTLE:, P].astype(float)
    # Phase lock: 1 = all power in I (0). Take the worst second, to catch dropouts.
    seconds = np.arange(0, max(len(i) - 999, 1), 1000)
    phase = min(np.sum(i[s:s + 1000] ** 2 - q[s:s + 1000] ** 2) /
                np.sum(i[s:s + 1000] ** 2 + q[s:s + 1000] ** 2) for s in seconds)
    # Bits last 20 ms, so real sign flips all fall on the same ms out of 20 (5-10 %).
    flips = np.flatnonzero(np.sign(i[1:]) != np.sign(i[:-1])) + 1
    share = np.bincount(flips % 20).max() / len(flips) if len(flips) else 0.0
    # Signal strength: I holds signal + noise, Q holds the same amount of noise.
    signal = max(np.mean(i ** 2) - np.mean(q ** 2), 1e-12)
    cn0 = 10 * np.log10(signal / (2 * np.mean(q ** 2)) / T)
    return dict(phase=phase, bits=share, flips=len(flips), cn0=cn0,
                locked=bool(phase > 0.5 and share > 0.9))


def find_satellites(x):
    """Acquisition: {prn: (Doppler, code shift, peak)}, and the best unused code."""
    threshold, _ = measure_threshold(x)
    ffts = doppler_ffts(x)
    found = {prn: best(correlate(ffts, sample(chips_of(prn)))) for prn in PRNS}
    found = {prn: hit for prn, hit in found.items() if hit[2] > threshold}
    unused = [(best(correlate(ffts, sample(chips))), chips) for chips in unused_chips()]
    control = max(unused, key=lambda u: u[0][2])
    print(f"Acquisition: threshold {threshold:.2f}, found {len(found)}: {list(found)}; "
          f"best unused code {control[0][2]:.2f}")
    if len(found) < 4 or control[0][2] > threshold:
        raise SystemExit("Acquisition looks wrong, so not tracking.")
    return found, control


def plot_tracking(prn, r, out):
    blue, orange, green = "#257de0", "#f47230", "#2f9e6e"
    t = r["time"]
    size = np.hypot(r["I"], r["Q"])
    size = size / size[SETTLE:, P].mean()
    fig, axes = plt.subplots(5, 1, figsize=(9, 12), layout="constrained")
    for ax, part in zip(axes, (slice(None), slice(1000, 1400))):
        style = dict(ls="", marker=".", ms=1.5) if part == slice(None) else dict(lw=1.2)
        ax.plot(t[part], r["I"][part, P], color=blue, label="I", **style)
        ax.plot(t[part], r["Q"][part, P], color=orange, label="Q", **style)
        ax.set_ylabel("Prompt")
        ax.legend(frameon=False, loc="lower right", bbox_to_anchor=(1, 0.97), ncols=2,
                  markerscale=8 if part == slice(None) else 1)
    axes[0].set_title(f"PRN {prn}: Prompt I (bits) and Q (should be only noise)", loc="left")
    axes[1].set_title("Zoom on 0.4 s: I flips sign with the navigation bits", loc="left")
    m = len(t) // 20 * 20  # 20 ms averages, to see past the noise
    for tap, color in ((E, green), (P, blue), (L, orange)):
        axes[2].plot(t[:m:20], size[:m, tap].reshape(-1, 20).mean(1), color=color,
                     lw=1, label=TAP_NAMES[tap])
    axes[2].set_title("Early / Prompt / Late size, 20 ms averages", loc="left")
    axes[2].set_ylabel("Size (Prompt = 1)")
    axes[2].set_ylim(bottom=0)
    axes[2].legend(frameon=False, loc="lower right", ncols=3)
    axes[3].plot(t, r["doppler"], color=blue, lw=0.6)
    axes[3].set_title("Doppler", loc="left")
    axes[3].set_ylabel("Hz")
    axes[4].plot(t, r["code_shift"], color=blue, lw=1.2)
    axes[4].set_title("Code phase (code shift)", loc="left")
    axes[4].set_ylabel("Chips")
    for ax in axes:
        ax.set_xlabel("Time (s)")
        ax.ticklabel_format(useOffset=False)
        ax.grid(color="#e4e4e0", lw=0.6)
        ax.spines[["top", "right"]].set_visible(False)
    fig.savefig(out, dpi=130)
    plt.close(fig)


def track_file(job):
    """Track one satellite through a whole recording (runs on its own core)."""
    path, chips, shift, doppler = job
    tracker = Tracker(chips, shift, doppler)
    for chunk in read_chunks(path):
        tracker.process(chunk)
    return tracker.results()


def main(name, wanted):
    path = RECORDINGS[name]
    x = np.memmap(path, dtype=np.complex64, mode="r")[:round(ACQUIRE_SECONDS * FS)]
    found, (control_hit, control_chips) = find_satellites(x)
    if missing := set(wanted) - set(found):
        raise SystemExit(f"Not found by acquisition: {sorted(missing)}")

    starts = {prn: (chips_of(prn), hit) for prn, hit in found.items()
              if not wanted or prn in wanted}
    starts["none"] = control_chips, control_hit  # a code nobody sends: must not lock
    first_doppler = {prn: refine_doppler(x, chips, shift, coarse)
                     for prn, (chips, (coarse, shift, _)) in starts.items()}
    began = clock.time()
    with Pool() as pool:
        tracks = pool.map(track_file, [(path, chips, shift, first_doppler[prn])
                                       for prn, (chips, (_, shift, _)) in starts.items()],
                          chunksize=1)
    tracks = dict(zip(starts, tracks))
    print(f"{name}: tracked {tracks['none']['time'][-1]:.0f} s of signal "
          f"in {clock.time() - began:.0f} s")

    print("\n      |        Doppler (Hz)          | code shift | C/N0  | phase | flips on | ")
    print("  PRN | coarse   refined    tracked  |   (chips)  | dB-Hz | lock  | one ms   | result")
    for prn, r in tracks.items():
        checks = lock_checks(r)
        print(f" {prn:>4} | {starts[prn][1][0]:+5d}  {first_doppler[prn]:+8.1f}  "
              f"{r['doppler'][SETTLE:].mean():+8.1f}   |  {r['code_shift'][-1]:8.2f}  "
              f"| {checks['cn0']:5.1f} | {checks['phase']:5.2f} |   {checks['bits']:4.0%}   "
              f"| {'LOCKED' if checks['locked'] else 'no lock'}")
        if prn != "none":
            np.savez(f"data/tracking_{name}_prn{prn:02d}.npz", prn=prn,
                     start_doppler=first_doppler[prn], **r)
            plot_tracking(prn, r, f"plots/tracking_{name}_prn{prn:02d}.png")
    print(f"saved data/tracking_{name}_prnNN.npz and plots/tracking_{name}_prnNN.png")


if __name__ == "__main__":
    main(sys.argv[1], [int(arg) for arg in sys.argv[2:]])
