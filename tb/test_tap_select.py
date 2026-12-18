"""rtl/tap_select.v against hw_model.tap_chips: all 2^3 chip triples x 4 quarters."""
import itertools
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import Timer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from hw_model import tap_chips  # noqa: E402


@cocotb.test()
async def every_input(dut):
    for prev, cur, nxt, quarter in itertools.product((0, 1), (0, 1), (0, 1), range(4)):
        dut.chip_prev.value, dut.chip.value, dut.chip_next.value = prev, cur, nxt
        dut.quarter.value = quarter
        await Timer(1, unit="ns")
        got = [(int(dut.tap_chip.value) >> n) & 1 for n in range(7)]
        want = tap_chips(prev, cur, nxt, quarter)
        assert got == want, f"prev={prev} cur={cur} next={nxt} q={quarter}: {got} != {want}"


def test_tap_select():
    from sim import run
    run("tap_select", ["rtl/tap_select.v"], "test_tap_select")
