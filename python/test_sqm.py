"""Metrics on made-up signals: one satellite, and one satellite plus a copy."""
import numpy as np
import pytest
from scipy.optimize import brentq

from sqm import PAIRS, bit_signs, metrics
from test_tracking import DELAY, DOPPLER, PRN, recording, track
from tracking import SETTLE, TAP_NAMES, TAP_OFFSETS, chips_of

OFFSET = np.array([0.25, 0.5, 1.0])  # chips, same order as PAIRS


def peak(x):
    """Size of the correlation x chips from the top: straight lines between chips."""
    code = chips_of(PRN)
    whole = np.arange(-3, 4)
    return np.interp(x, whole, [code @ np.roll(code, k) / 1023 for k in whole])


def expected(strength, late_by):
    """Work out the metrics on paper for a signal plus an in-phase copy."""
    def total(x):
        # x > 0 is an early tap. The copy arrives later, so it lives on the late side.
        return peak(x) + strength * peak(x + late_by)
    # the DLL settles where Early = Late
    at = brentq(lambda t: total(t + 0.5) - total(t - 0.5), -late_by - 0.4, 0.4)
    e, l, p = total(at + OFFSET), total(at - OFFSET), total(at)
    return (e - l) / (2 * p), (e + l) / (2 * p)


def settled(m):
    late = m["time"] > 2
    return m["delta"][late].mean(axis=0), m["ratio"][late].mean(axis=0)


def two_signals(strength, late_by, cn0=100):
    x = recording(4.0, cn0=cn0)
    copy = recording(4.0, cn0=100, delay=DELAY + late_by)  # no noise of its own
    level = strength * 10 ** ((min(cn0, 100) - 100) / 20)
    # same Doppler and phase, so the copy simply adds to the real signal
    return x + (level * copy).astype(np.complex64)


def test_one_signal_is_symmetric():
    delta, ratio = settled(metrics(track(recording(4.0, cn0=100))))
    assert delta == pytest.approx(np.zeros(3), abs=0.01)
    assert ratio == pytest.approx(peak(OFFSET), abs=0.03)


@pytest.mark.parametrize("strength, late_by", [(0.5, 0.6), (0.8, 0.4), (0.5, 1.0)])
def test_two_signals_match_the_paper_answer(strength, late_by):
    delta, ratio = settled(metrics(track(two_signals(strength, late_by))))
    want_delta, want_ratio = expected(strength, late_by)
    assert delta == pytest.approx(want_delta, abs=0.03)
    assert ratio == pytest.approx(want_ratio, abs=0.03)
    assert abs(delta[1]) < 0.01  # the DLL always hides it from E-L


def test_close_copy_hides_from_delta():
    """An in-phase copy 0.3 chip late moves no delta. Only the ratios see it."""
    delta, ratio = settled(metrics(track(two_signals(0.5, 0.3))))
    assert delta == pytest.approx(np.zeros(3), abs=0.01)
    assert np.all(ratio - peak(OFFSET) > 0.05)


def test_distant_copy_shows_in_delta():
    delta, _ = settled(metrics(track(two_signals(0.5, 1.0))))
    assert delta[2] < -0.1  # more energy on the late side


def test_two_signals_stand_out_from_noise():
    one = metrics(track(recording(4.0, cn0=45)))
    two = metrics(track(two_signals(0.5, 0.6, cn0=45)))
    change = settled(two)[1] - settled(one)[1]
    spread = one["ratio"][1:].std(axis=0)
    assert np.all(change > 0.1) and np.all(change > 5 * spread)


def test_bit_flips_do_not_matter():
    taps = np.tile(1 - np.abs(TAP_OFFSETS), (4000, 1)) + [0, 0, 0, 0, 0, 0, 0.1]
    bits = np.repeat(np.random.default_rng(0).choice([-1, 1], 201), 20)[13:4013, None]
    quiet = dict(time=np.arange(4000) / 1000, Q=np.zeros_like(taps))
    m = metrics(dict(I=taps * bits, **quiet))
    assert m["delta"][:, 2] == pytest.approx(-0.05)
    assert m["ratio"][:, :2] == pytest.approx(np.tile([0.75, 0.5], (len(m["ratio"]), 1)))


def test_bit_signs_survive_noise():
    rng = np.random.default_rng(1)
    bits = rng.choice([-1, 1], 300)
    clean = np.repeat(bits, 20)[7:]           # bits start at ms 13
    noisy = clean + rng.normal(0, 0.8, len(clean))  # 1 in 10 single ms has the wrong sign
    first, sign = bit_signs(noisy)
    assert first == 13
    assert np.array_equal(sign, clean[13:13 + len(sign)])
