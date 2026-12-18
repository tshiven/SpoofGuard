"""hw_tracker's fast period model against the per-sample model the RTL is tested on."""
import numpy as np
import pytest

from hw_model import (CODES, SEVEN_TAP, THREE_TAP, CorrelatorChannel, code_fcw, carr_fcw,
                      encode_sample)
from hw_tracker import HwTracker, correlate_period, period_length
from test_tracking import COARSE, DELAY, DOPPLER, PRN, recording
from tracking import CHIP_RATE, L1, P, SETTLE, TAP_OFFSETS, chips_of, lock_checks, refine_doppler


def per_sample_dumps(prn, i_vals, q_vals, words, tap_en, aw):
    """Feed samples one at a time; switch FCWs when the code index wraps."""
    ch = CorrelatorChannel(prn, aw, tap_en)
    period, last_index, dumps = 0, -1, []
    for i, q in zip(i_vals, q_vals):
        index = ch.nco.code_total >> 32
        if index < last_index:
            period += 1
        last_index = index
        kf, cf = words[period]
        o = ch.nco_step(kf, cf)
        d = ch.accumulate(encode_sample(i), encode_sample(q), o, tap_en)
        if d is not None:
            dumps.append(d[:2])
    return dumps


@pytest.mark.parametrize("tap_en,aw", [(SEVEN_TAP, 16), (THREE_TAP, 16), (SEVEN_TAP, 8)])
def test_period_model_matches_per_sample_model(tap_en, aw):
    rng = np.random.default_rng(aw + tap_en)
    prn, periods = 17, 6
    # rates far from nominal too, so period lengths and quarters vary a lot
    words = [(code_fcw(rng.uniform(-9e5, 9e5)), carr_fcw(rng.uniform(-6e3, 6e3)))
             for _ in range(periods + 1)]
    n = 2200 * periods
    i_vals = rng.choice([-3, -1, 1, 3], n)
    q_vals = rng.choice([-3, -1, 1, 3], n)
    want = per_sample_dumps(prn, i_vals, q_vals, words, tap_en, aw)

    signs = 1 - 2 * np.array(CODES[prn], dtype=np.int64)
    total, carr, at, got = 0, 0, 0, []
    for k in range(len(want)):
        m = period_length(total, words[k][0])
        ti, tq, total, carr = correlate_period(i_vals[at:at + m], q_vals[at:at + m], signs,
                                               total, carr, *words[k], tap_en, aw)
        got.append((ti, tq))
        at += m
    assert len(want) >= periods - 1
    assert got == [(list(i), list(q)) for i, q in want]


def quantize(x):
    """Same 2-bit rule as resample.quantize_2bit, sigma from the data."""
    v = np.stack([x.real, x.imag], axis=1).ravel()
    s = v.std()
    v = np.where(v < 0, -1, 1) * np.where(np.abs(v) > s, 3, 1)
    return v[0::2].astype(np.int64), v[1::2].astype(np.int64)


@pytest.mark.parametrize("delay", [0, 1])
def test_locks_on_synthetic_signal(delay):
    x = recording(seconds=2.0)
    shift = DELAY + 0.3
    doppler = refine_doppler(x, chips_of(PRN), shift, COARSE)
    t = HwTracker(PRN, shift, doppler, delay=delay)
    i, q = quantize(x)
    for start in range(0, len(i), 100_000):
        t.process(i[start:start + 100_000], q[start:start + 100_000])
    r = t.results()
    checks = lock_checks(r)
    assert checks["locked"], checks
    assert abs(r["doppler"][SETTLE:].mean() - DOPPLER) < 1
    # same check as test_tracking: the replica follows the true, Doppler-drifting delay
    t = r["time"][SETTLE:]
    error = r["code_shift"][SETTLE:] - (DELAY - t * CHIP_RATE * DOPPLER / L1)
    assert abs(error.mean()) < 0.03 and error.std() < 0.05
    assert r["peak_sum"] < 2**15


def test_peak_shape_matches_float_tracker_on_strong_signal():
    """8-phase carrier and 2-bit input must not bend the correlation triangle."""
    x = recording(1.0, cn0=100)
    t = HwTracker(PRN, DELAY, DOPPLER, delay=1, preload=True)
    i, q = quantize(x)
    t.process(i, q)
    r = t.results()
    size = np.abs(r["I"][SETTLE:] + 1j * r["Q"][SETTLE:]).mean(axis=0)
    code = chips_of(PRN)
    foot = code @ np.roll(code, 1) / 1023
    expected = 1 - np.abs(TAP_OFFSETS) * (1 - foot)
    assert size / size[P] == pytest.approx(expected, abs=0.03)


def test_start_without_preload_is_pulled_in():
    """RTL loads code phase 0: replica starts up to 0.5 chip late, DLL removes it."""
    x = recording(2.5, cn0=100)
    t = HwTracker(PRN, DELAY, DOPPLER, delay=1)
    i, q = quantize(x)
    t.process(i, q)
    r = t.results()
    error = r["code_shift"] - (DELAY - r["time"] * CHIP_RATE * DOPPLER / L1)
    assert error[0] > 0.3 and abs(error[-100:]).max() < 0.005
