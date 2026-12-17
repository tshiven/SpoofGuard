"""Check rtl/carrier_lut.v against cos/sin computed in Python.

Each 3-bit index covers 45 degrees; the value is cos/sin at the slice middle,
quantized to +-1 or +-2 (|x| > 0.6 -> 2).
"""
import math

import cocotb
from cocotb.triggers import Timer


def expected(idx):
    angle = (idx + 0.5) * math.pi / 4
    q = lambda x: int(math.copysign(2 if abs(x) > 0.6 else 1, x))
    return q(math.cos(angle)), q(math.sin(angle))


@cocotb.test()
async def all_entries(dut):
    for idx in range(8):
        dut.idx.value = idx
        await Timer(1, unit="ns")
        got = (dut.cos_out.value.to_signed(), dut.sin_out.value.to_signed())
        assert got == expected(idx), f"idx {idx}: got {got}, want {expected(idx)}"


def test_carrier_lut():
    from sim import run
    run("carrier_lut", ["rtl/carrier_lut.v"], "test_carrier_lut")
