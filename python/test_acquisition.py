import numpy as np
import pytest

from acquisition import (BLOCKS, CHIPS_PER_SAMPLE, FS, N, NOISE_ONLY_THRESHOLD,
                         best, repeats, sampled_code, search, unused_codes)
from ca_code import TAPS


def noise(seed):
    rng = np.random.default_rng(seed)
    return rng.normal(size=BLOCKS * N) + 1j * rng.normal(size=BLOCKS * N)


def satellite(prn, doppler, delay, amplitude):
    code = np.tile(np.roll(sampled_code(prn), delay), BLOCKS)
    return amplitude * code * np.exp(2j * np.pi * doppler * np.arange(BLOCKS * N) / FS)


@pytest.mark.parametrize("prn, doppler, delay", [(7, 2500, 300), (19, -4000, 1777)])
def test_finds_a_known_satellite(prn, doppler, delay):
    # amplitude 0.2 in noise of power 2: the signal is 17 dB below the noise
    x = satellite(prn, doppler, delay, 0.2) + noise(1)
    got_doppler, got_shift, peak = best(search(x, sampled_code(prn)))
    assert peak > NOISE_ONLY_THRESHOLD
    assert got_doppler == doppler
    assert got_shift == pytest.approx(delay * CHIPS_PER_SAMPLE)


def test_other_prns_do_not_match():
    x = satellite(7, 2500, 300, 0.2) + noise(2)
    assert all(best(search(x, sampled_code(p)))[2] < NOISE_ONLY_THRESHOLD for p in TAPS if p != 7)


def test_noise_has_mean_one():
    assert search(noise(3), sampled_code(1)).mean() == pytest.approx(1, abs=0.02)


def test_unused_codes_are_new_and_leave_taps_alone():
    used = {tuple(sampled_code(p)) for p in TAPS}
    unused = {tuple(c) for c in unused_codes()}
    assert len(unused) == 13 and not used & unused
    assert sorted(TAPS) == list(range(1, 33))


def test_repeat_check_follows_doppler():
    # +1540 Hz shortens the delay by 1 chip per second, wrapping at 1023
    assert repeats((1540, 2.0, 50), (1500, 1020.0, 50), 5)
    assert not repeats((1540, 2.0, 50), (1500, 7.0, 50), 5)
    assert not repeats((1540, 2.0, 50), (-1500, 1020.0, 50), 5)
