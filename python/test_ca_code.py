"""Run from the repo root with: python -m pytest python"""
import numpy as np
import pytest

from ca_code import TAPS, ca_code

# "First 10 chips (octal)" column of the code phase table in IS-GPS-200, PRN 1-32
FIRST_10_OCTAL = """
    1440 1620 1710 1744 1133 1455 1131 1454
    1626 1504 1642 1750 1764 1772 1775 1776
    1156 1467 1633 1715 1746 1763 1063 1706
    1743 1761 1770 1774 1127 1453 1625 1712
""".split()


def test_covers_prn_1_to_32():
    assert list(TAPS) == list(range(1, 33))


@pytest.mark.parametrize("prn", range(1, 33))
def test_first_10_chips(prn):
    first10 = "".join(map(str, ca_code(prn)[:10]))
    assert int(first10, 2) == int(FIRST_10_OCTAL[prn - 1], 8)


@pytest.mark.parametrize("prn", range(1, 33))
def test_autocorrelation(prn):
    x = 1 - 2 * np.array(ca_code(prn))  # chip 0 -> +1, chip 1 -> -1
    assert len(x) == 1023
    corr = [int(np.dot(x, np.roll(x, shift))) for shift in range(1023)]
    assert corr[0] == 1023
    assert set(corr[1:]) == {-1, 63, -65}
