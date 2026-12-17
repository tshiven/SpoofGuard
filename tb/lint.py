"""Lint Verilog with Verilator (stricter than Icarus). Usage: python tb/lint.py rtl/x.v"""
import os
import subprocess
import sys

from sim import SUITE

os.environ["VERILATOR_ROOT"] = str(SUITE / "share" / "verilator")

if __name__ == "__main__":
    run = subprocess.run([str(SUITE / "bin" / "verilator_bin.exe"), "--lint-only", "-Wall",
                          *sys.argv[1:]])
    print("lint clean" if run.returncode == 0 else "lint found problems")
    sys.exit(run.returncode)
