import numpy as np
import pytest
from scipy.signal import resample_poly

from resample import CHUNK, DOWN, FS, UP, design_filter, quantize_2bit, resample_chunks
from spectrum import RAW_FS

TAPS = design_filter()


def run(x):
    raw = np.empty(2 * len(x), dtype=np.float32)
    raw[0::2], raw[1::2] = x.real, x.imag
    return np.concatenate(list(resample_chunks(raw, TAPS)))


def tone(freq, n=40 * DOWN):
    return 1000 * np.exp(2j * np.pi * freq * np.arange(n) / RAW_FS)


def test_rate_is_exact():
    assert FS == 2.048e6


@pytest.mark.parametrize("freq", [-0.8e6, 3e3, 0.5e6])
def test_wanted_tone_is_unchanged(freq):
    y = run(tone(freq))
    expected = 1000 * np.exp(2j * np.pi * freq * np.arange(len(y)) / FS)
    middle = slice(UP, -UP)  # the file's ends have no neighbours to filter with
    assert np.max(np.abs(y - expected)[middle]) < 5  # 0.5 %


@pytest.mark.parametrize("freq", [1.1e6, -1.5e6, 2.048e6, 8.6e6, -10.2e6])
def test_unwanted_tone_is_removed(freq):
    y = run(tone(freq))[UP:-UP]
    assert 20 * np.log10(np.max(np.abs(y)) / 1000) < -55


def test_chunks_join_without_seams():
    rng = np.random.default_rng(0)
    n = 2 * CHUNK + 5 * DOWN
    x = (rng.normal(size=n) + 1j * rng.normal(size=n)).astype(np.complex64)
    whole = resample_poly(x, UP, DOWN, window=TAPS)
    assert np.allclose(run(x), whole, atol=1e-4)


def test_quantizer():
    v = np.array([-250, -50, 50, 250])
    assert quantize_2bit(v, sigma=100).tolist() == [-3, -1, 1, 3]
