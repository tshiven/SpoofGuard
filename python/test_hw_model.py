"""The hardware models agree with tracking.py's definitions (not with the RTL; the
cocotb tests check the RTL against these models)."""
import math
import random
from fractions import Fraction

from hw_model import (CODE_LEN, CODES, AccumDump, NcoChannel, TAP_NAMES, TAP_QUARTERS,
                      tap_chips, wrap)
from tracking import TAP_NAMES as TRACK_NAMES, TAP_OFFSETS


def test_tap_order_matches_tracker():
    assert TAP_NAMES == TRACK_NAMES
    assert [q / 4 for q in TAP_QUARTERS] == list(TAP_OFFSETS)


def tracker_chip(code, position, offset):
    """tracking.py: the tap reads chip floor(position + offset) (cyclic code)."""
    return code[math.floor(position + Fraction(offset)) % CODE_LEN]


def test_taps_match_tracker_formula():
    """Random code phases plus every exact quarter-chip boundary and its neighbours."""
    rng = random.Random(0)
    code = CODES[17]
    totals = [rng.randrange(CODE_LEN << 32) for _ in range(20000)]
    for chip in (0, 1, 500, CODE_LEN - 1):
        for q in range(4):
            edge = (chip << 32) + (q << 30)
            totals += [edge - 1, edge, edge + 1]
    for total in totals:
        total %= CODE_LEN << 32
        index, phase = total >> 32, total & ((1 << 32) - 1)
        got = tap_chips(code[(index - 1) % CODE_LEN], code[index],
                        code[(index + 1) % CODE_LEN], phase >> 30)
        position = Fraction(total, 1 << 32)
        want = [tracker_chip(code, position, o) for o in TAP_OFFSETS]
        assert got == want, f"code phase {position}: {got} vs {want}"


def test_nco_neighbours_wrap():
    """chip_prev at chip 0 is chip 1022; chip_next at chip 1022 is chip 0."""
    nco = NcoChannel(5)
    first = nco.sample(1 << 32, 0)   # one chip per sample
    assert first["chip_prev"] == CODES[5][CODE_LEN - 1]
    for _ in range(CODE_LEN - 2):
        nco.sample(1 << 32, 0)
    last = nco.sample(1 << 32, 0)
    assert last["epoch"] and last["chip_next"] == CODES[5][0]


def test_accum_dump_period():
    """Sum of +-x over a period, dumped by the next period's first sample."""
    acc = AccumDump(n=2, aw=16, tap_en=0b11)
    for _ in range(10):
        assert acc.clock(3, -2, [0, 1], 0b11, False) is None
    i, q, en = acc.clock(1, 1, [0, 0], 0b01, True)
    assert (i, q, en) == ([30, -30], [-20, 20], 0b11)
    assert acc.i == [1, -30] and acc.en == 0b01   # tap 1 disabled: holds, not cleared


def test_wrap():
    assert wrap(127, 8) == 127 and wrap(128, 8) == -128 and wrap(-129, 8) == 127
