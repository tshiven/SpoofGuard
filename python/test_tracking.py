"""Track a made-up satellite whose delay, Doppler and bits we know exactly."""
import numpy as np
import pytest

from resample import FS
from tracking import (CHIP_RATE, L1, P, SETTLE, TAP_OFFSETS, Tracker, chips_of,
                      lock_checks, refine_doppler)

PRN, DELAY, DOPPLER = 7, 300.3, 1730.0  # chips, Hz
COARSE = 1500                           # nearest 500 Hz bin
BITS = np.random.default_rng(5).choice([-1, 1], size=200)


def recording(seconds=2.0, cn0=45, doppler=DOPPLER, delay=DELAY, signal=True, seed=0):
    """Signal plus noise of power 1. The first bit starts at the code delay."""
    n = np.arange(round(seconds * FS))
    phase = n / FS * CHIP_RATE * (1 + doppler / L1) - delay  # chips since first bit
    x = np.zeros(len(n), dtype=complex)
    if signal:
        bit = BITS[np.floor(phase / 1023 / 20).astype(int)]
        code = chips_of(PRN)[np.floor(phase).astype(int) % 1023]
        x += np.sqrt(10 ** (cn0 / 10) / FS) * bit * code * np.exp(
            2j * np.pi * (doppler * n / FS + 0.2))
    if cn0 < 90:
        rng = np.random.default_rng(seed)
        x += (rng.normal(size=len(n)) + 1j * rng.normal(size=len(n))) / np.sqrt(2)
    return x.astype(np.complex64)


def track(x, shift=DELAY, doppler=DOPPLER, chunk=100_000):
    tracker = Tracker(chips_of(PRN), shift, doppler)
    for start in range(0, len(x), chunk):
        tracker.process(x[start:start + chunk])
    return tracker.results()


@pytest.fixture(scope="module")
def tracked():
    # start like acquisition would: wrong by 0.3 chips, Doppler to 500 Hz
    x, shift = recording(), DELAY + 0.3
    return track(x, shift, refine_doppler(x, chips_of(PRN), shift, COARSE))


@pytest.mark.parametrize("doppler", [1260, 1500, 1740, -3210])
def test_refined_doppler(doppler):
    coarse = 500 * round(doppler / 500)
    x = recording(0.2, cn0=38, doppler=doppler)  # as weak as our weakest satellite
    assert refine_doppler(x, chips_of(PRN), DELAY, coarse) == pytest.approx(doppler, abs=2)


def test_doppler_and_delay_are_followed(tracked):
    t = tracked["time"][SETTLE:]
    true_shift = DELAY - t * CHIP_RATE * DOPPLER / L1
    assert tracked["doppler"][SETTLE:].mean() == pytest.approx(DOPPLER, abs=0.3)
    error = tracked["code_shift"][SETTLE:] - true_shift
    assert abs(error.mean()) < 0.03 and error.std() < 0.05


def test_bits_are_recovered(tracked):
    # 2 s hold 99 whole bits. A Costas loop can't tell the sign: all or none flip.
    i = tracked["I"][:99 * 20, P].reshape(-1, 20).sum(axis=1)
    sign = np.sign(i[50]) * BITS[50]
    assert np.array_equal(np.sign(i[25:]) * sign, BITS[25:99])


def test_lock_checks_accept_signal(tracked):
    checks = lock_checks(tracked)
    assert checks["locked"] and checks["bits"] == 1
    assert checks["cn0"] == pytest.approx(45, abs=1)


def test_lock_checks_reject_noise():
    checks = lock_checks(track(recording(signal=False)))
    assert not checks["locked"]
    assert abs(checks["phase"]) < 0.2 and checks["bits"] < 0.2


def test_taps_trace_the_correlation_triangle():
    r = track(recording(1.0, cn0=100))
    size = np.abs(r["I"][SETTLE:] + 1j * r["Q"][SETTLE:]).mean(axis=0)
    # A triangle from 1 down to the code's own match at 1 chip (0.06 for PRN 7).
    code = chips_of(PRN)
    foot = code @ np.roll(code, 1) / 1023
    expected = 1 - np.abs(TAP_OFFSETS) * (1 - foot)
    assert size / size[P] == pytest.approx(expected, abs=0.03)


def test_early_taps_peak_when_signal_is_early():
    # our copy starts 0.3 chips behind: early taps win, and the DLL speeds up
    r = track(recording(0.1, cn0=100), shift=DELAY + 0.3)
    size = np.hypot(r["I"], r["Q"])[0]
    assert np.argmax(size) == 2 and r["dll_error"][0] > 0.2


def test_chunk_size_does_not_matter():
    x = recording(0.2)
    a, b = track(x, chunk=777), track(x, chunk=len(x))
    assert all(np.array_equal(a[key], b[key]) for key in a)
