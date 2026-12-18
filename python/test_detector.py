"""Detector and adaptive controller on synthetic dumps with a known answer."""
import numpy as np
import pytest

from adaptive import DWELL, SCAN, run
from detector import (LEARN, METRICS, START, WINDOW, Satellite, alarms, cusum, window_metrics,
                      window_sums)
from tracking import P

SHAPE = np.array([0.06, 0.56, 0.87, 1.0, 0.87, 0.56, 0.06])   # measured clean peak


def dumps(seconds, amp=60.0, noise=20.0, distort=None, seed=0):
    """1 ms dumps: bits * amp * SHAPE (+ distortion after its start) + noise."""
    rng = np.random.default_rng(seed)
    n = int(seconds * 1000)
    time = np.arange(n) * 1e-3
    bits = np.repeat(rng.choice([-1, 1], n // 20 + 1), 20)[:n]
    shape = np.tile(SHAPE, (n, 1))
    if distort is not None:
        start, extra = distort
        shape[time >= start] += extra
    I = bits[:, None] * amp * shape + rng.normal(0, noise, (n, 7))
    Q = rng.normal(0, noise, (n, 7))
    return dict(I=np.round(I), Q=np.round(Q), time=time)


def test_window_sums_remove_bits_exactly():
    expected = np.round(60 * SHAPE) * WINDOW
    assert len(window_sums(*(lambda r: (r["I"], r["time"]))(dumps(START - 1)))[0]) == 0
    r = dumps(START + 2, noise=0)
    t, S = window_sums(r["I"], r["time"])
    assert np.array_equal(S, np.tile(expected, (2, 1)))
    assert t[0] == pytest.approx(START + 1)


def test_metrics_of_symmetric_triangle():
    m = window_metrics(np.array([np.round(60 * SHAPE) * WINDOW]))
    assert m["dEL"][0] == 0 and m["dEM"][0] == 0 and m["dVE"][0] == 0
    assert m["rEL"][0] == pytest.approx(np.round(60 * 0.56) / np.round(60 * 1.0))


def test_alarm_needs_consecutive_windows():
    stat = np.array([5, 1, 5, 5, 1, 5, 5, 5], float)
    assert alarms(stat, 4).tolist() == [0, 0, 0, 1, 0, 0, 1, 1]


def test_no_alarms_on_clean_noise_at_a_high_threshold():
    s = Satellite(dumps(START + LEARN + 60, seed=1), METRICS["7tap"])
    assert not alarms(s.stat(6.0), 6.0).any()


def test_slow_lopsided_drift_accumulates_in_cusum_but_not_fast_path():
    """E stronger than L by a small amount that grows slowly: the shape of a drag-off."""
    t0 = START + LEARN + 10
    r = dumps(t0 + 80, distort=(t0, np.array([0, 0.004, 0, 0, 0, -0.004, 0])), seed=2)
    s = Satellite(r, METRICS["3tap"])
    after = s.t > t0 + 40
    assert s.stat(4.0)[after].max() < 4.0           # too small per window...
    assert s.slow[after].max() > 3 * s.slow[s.t < t0].max()   # ...but CUSUM sees it


def test_references_freeze_during_alarm():
    """A large step must stay alarmed, not be learned as the new normal."""
    t0 = START + LEARN + 5
    r = dumps(t0 + 100, distort=(t0, np.array([0, 0.1, 0, 0, 0, 0, 0])), seed=3)
    s = Satellite(r, METRICS["3tap"])
    state = alarms(s.stat(4.0), 4.0)
    assert state[s.t > t0 + 3].all()


@pytest.mark.parametrize("mode,names", [("always3", "3tap"), ("always7", "7tap")])
def test_fixed_modes_match_detector(mode, names):
    """adaptive.run in a fixed mode is the same detector as detector.Satellite."""
    r = dumps(START + LEARN + 60, distort=(START + LEARN + 30, np.array([0, 0, 0, 0, 0, 0.05, 0.05])),
              seed=4)
    h, limit = 4.0, 8.0
    out = run(r, mode, h, h, limit)
    s = Satellite(r, METRICS[names])
    expected = alarms(s.stat(h), h) | (s.slow > limit)
    expected[:LEARN] = False
    assert np.array_equal(out["alarm"], expected)
    assert np.allclose(out["slow"][LEARN:], cusum(s.m, METRICS[names])[LEARN:])


def test_adaptive_scans_on_schedule_when_quiet():
    out = run(dumps(START + LEARN + 100, seed=5), "adaptive", 50, 50, 1e9, suspect=np.inf)
    steady = out["taps"][LEARN:]
    assert (out["taps"][:LEARN] == 7).all()
    assert np.flatnonzero(steady == 7).tolist() == list(range(0, len(steady), SCAN))


def test_adaptive_switches_next_window_and_dwells():
    """A VE-VL-only distortion is invisible to 3 taps; a scan finds it and keeps 7 taps on."""
    t0 = START + LEARN + 3.5
    r = dumps(t0 + 40, distort=(t0, np.array([0, 0, 0, 0, 0, 0, 0.3])), seed=6)
    out = run(r, "adaptive", 4.0, 4.0, 1e9, suspect=np.inf)
    three = run(r, "always3", 4.0, 4.0, 1e9)
    assert not three["alarm"].any()                 # 3 taps cannot see it
    first = np.flatnonzero(out["alarm"])[0]
    scan = LEARN + SCAN                             # first scan after the distortion
    assert out["taps"][scan] == 7 and first == scan + 1   # seen at the scan, declared next
    assert (out["taps"][scan:] == 7).all()          # stays in 7-tap while alarmed
    assert DWELL >= 1
