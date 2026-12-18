"""hw_detector: integer arithmetic, window boundaries, missing data and invalid windows."""
import copy
from math import sqrt

import numpy as np
import pytest

from hw_detector import (AMP, F, SEVEN, THREE, XMAX, HwDetector, Registers, metric,
                         run_recording)

SHAPE = np.array([0.06, 0.56, 0.87, 1.0, 0.87, 0.56, 0.06])


def dumps(n, amp=60.0, noise=20.0, seed=0, distort=None):
    rng = np.random.default_rng(seed)
    bits = np.repeat(rng.choice([-1, 1], n // 20 + 1), 20)[:n]
    shape = np.tile(SHAPE, (n, 1))
    if distort is not None:
        shape[distort[0]:] += distort[1]
    return np.round(bits[:, None] * amp * shape + rng.normal(0, noise, (n, 7))).astype(int)


def test_metric_truncates_toward_zero_and_saturates():
    S = [0, 300, 0, 1000, 0, 100, 0]
    assert metric(S, 0) == (200 << F) // 2000          # delta E-L = 0.1
    S2 = [0, 100, 0, 1000, 0, 300, 0]
    assert metric(S2, 0) == -((200 << F) // 2000)      # symmetric, not floor
    assert metric([0, 7, 0, 3, 0, 1, 0], 0) == -metric([0, 1, 0, 3, 0, 7, 0], 0)
    big = [0, 10**7, 0, 1, 0, 0, 0]                     # weak P: saturate, never wrap
    assert metric(big, 0) == XMAX and metric(big, 1) == XMAX
    assert metric([0, 0, 0, (1 << 25) - 1, 0, 0, 0], AMP) == ((1 << 25) - 1) >> 6
    for n, d in [(8 * 77 - 1, 77), (8 * 77, 77)]:       # the saturation edge
        S = [0, n, 0, d // 2, 0, 0, 0] if d % 2 == 0 else None
    S = [0, 8 * 50, 0, 25, 0, 0, 0]                     # |n| = 8 * (2 S_P): saturates
    assert metric(S, 0) == XMAX
    S = [0, 8 * 50 - 1, 0, 25, 0, 0, 0]
    assert metric(S, 0) == ((8 * 50 - 1) << F) // 50 < XMAX + 1


def emulate(det, I, lock=None):
    """Feed dumps one at a time with accum_dump's timing: tap_en chosen after dump j
    is captured at dump j+1, so it first appears in dump j+2's sum_en. Disabled taps
    carry junk, which must never be read."""
    rng = np.random.default_rng(1)
    en_active, out, ends = (SEVEN if det.mode7 else THREE), [], []
    for j, row in enumerate(I):
        sum_en = en_active
        junk = np.where([sum_en >> k & 1 for k in range(7)], row, rng.integers(-999, 999, 7))
        en_active = SEVEN if det.mode7 else THREE      # captured at this dump's edge
        r = det.feed([int(v) for v in junk], sum_en, True if lock is None else lock[j])
        if r is not None:
            out.append(r)
            ends.append(j)
    return out, ends


@pytest.mark.parametrize("mode", ["always3", "always7", "adaptive"])
def test_per_dump_and_vectorized_models_agree(mode):
    n = 20 * 120
    I = dumps(n, seed=2, distort=(20 * 60, np.array([0, 0.3, 0, 0, 0, 0, 0.4])))
    regs = Registers(mode=mode, suspect=1.5)          # low suspicion: many switches
    a = HwDetector(regs, win=20, settle=2, scan=4, dwell=2)
    b = HwDetector(regs, win=20, settle=2, scan=4, dwell=2)
    ra, ea = emulate(a, I)
    rb, eb = run_recording(I, b)
    assert ea == eb[:len(ea)] and ra == rb[:len(ra)]
    if mode == "adaptive":
        modes = [r["mode7"] for r in ra]
        assert True in modes and False in modes        # really switched


def test_three_to_seven_switch_skips_exactly_one_dump():
    regs = Registers(mode="adaptive")
    det = HwDetector(regs, win=10, settle=1, scan=3, dwell=1)
    I = dumps(10 * 60, seed=3)
    results, ends = run_recording(I, det)
    for prev, (r, end), last in zip(results, zip(results[1:], ends[1:]), ends):
        gap = end - last
        assert gap == (11 if (r["mode7"] and not prev["mode7"]) else 10)


def test_invalid_windows_change_nothing():
    regs = Registers(mode="adaptive", p_min=10**9)    # every window too weak
    det = HwDetector(regs, win=10, settle=1)
    run_recording(dumps(10 * 3, seed=4), det)         # through settle
    before = copy.deepcopy(det.__dict__)
    results, _ = run_recording(dumps(10 * 50, seed=5), det)
    assert all(not r["valid"] and r["X"] == [None] * 7 for r in results)
    after = det.__dict__
    skip = ("count", "r")                       # r: the same settings object
    assert {k: v for k, v in after.items() if k not in skip} == \
           {k: v for k, v in before.items() if k not in skip}


def test_lock_loss_invalidates_only_its_window():
    det = HwDetector(Registers(mode="always7"), win=10, settle=0 + 1)
    lock = np.ones(10 * 40, bool)
    lock[10 * 5 + 3] = False
    results, _ = run_recording(dumps(10 * 40, seed=6), det, lock=lock)
    assert [r["valid"] for r in results[4:7]] == [True, False, True]


def test_learning_gives_mean_and_variance_with_fraction_bits():
    det = HwDetector(Registers(mode="always7"), win=50, settle=1)
    I = dumps(50 * (1 + 32), seed=7)              # settle + learning, nothing after
    results, _ = run_recording(I, det)
    X = np.array([r["X"] for r in results if r["phase"] == "learn"], dtype=float)
    assert len(X) == 32
    for k in range(7):
        assert det.M[k] == int(X[:, k].sum())                       # mean * 2^5
        assert abs(det.V[k] - X[:, k].var() * 64) <= 1              # var * 2^6
    assert det.K == int(sqrt(det.V[0])) >> 1


def test_squared_threshold_test_is_exact():
    rng = np.random.default_rng(8)
    for _ in range(2000):
        d = int(rng.integers(-(1 << 20), 1 << 20))
        V = int(rng.integers(1, 1 << 46))
        h2 = int(rng.integers(1, 1 << 16))
        fixed = (d * d << 14) > h2 * V
        exact = d * d * 64 * 256 > h2 * V                # |d| / sqrt(V/64) > sqrt(h2/256)
        assert fixed == exact


def test_three_tap_windows_never_use_outer_taps():
    """Disabled-tap junk cannot reach any 3-tap result (emulate() injects junk)."""
    regs = Registers(mode="always3")
    a, b = HwDetector(regs, win=20, settle=1), HwDetector(regs, win=20, settle=1)
    I = dumps(20 * 60, seed=9)
    I2 = I.copy()
    I2[:, [0, 2, 4, 6]] = 12345                     # wildly different outer taps
    assert emulate(a, I)[0] == emulate(b, I2)[0]


def test_alarm_on_distortion_and_mode_follows():
    n = 50 * 80
    I = dumps(n, seed=10, distort=(50 * 55, np.array([0, 0, 0, 0, 0, 0, 0.5])))
    det = HwDetector(Registers(mode="adaptive", suspect=10, limit=1e3), win=50, settle=1,
                     scan=10, dwell=3)
    results, _ = run_recording(I, det)
    first = next(i for i, r in enumerate(results) if r["alarm_shape"])
    assert results[first]["mode7"]                 # seen in a 7-tap window...
    assert not any(r["alarm_shape"] for r in results[:first])
    assert all(r["next_mode7"] for r in results[first:])   # ...and 7 taps stay on


@pytest.mark.parametrize("settle", [0, 1, 3])
def test_settle_length(settle):
    det = HwDetector(Registers(mode="always7"), win=10, settle=settle)
    results, _ = run_recording(dumps(10 * (settle + 33), seed=11), det)
    phases = [r["phase"] for r in results]
    assert phases == ["settle"] * settle + ["learn"] * 32 + ["run"]
