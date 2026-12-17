"""Shared helper: build and run a cocotb test with the OSS CAD Suite simulators.

The suite is found through the OSS_CAD_SUITE environment variable, or at
C:/Users/<you>/oss-cad-suite. Nothing is added to the system PATH.
"""
import os
from pathlib import Path

from cocotb_tools.runner import get_results, get_runner

ROOT = Path(__file__).resolve().parents[1]
SUITE = Path(os.environ.get("OSS_CAD_SUITE", Path.home() / "oss-cad-suite"))
os.environ["PATH"] = os.pathsep.join(
    [str(SUITE / "bin"), str(SUITE / "lib"), os.environ["PATH"]])


def run(top, sources, test_module, simulator="icarus", parameters=None):
    """Compile `sources`, then run the cocotb tests in `test_module` against `top`.

    Each parameter set gets its own build folder, and the parameters are passed
    to the tests as environment variables PARAM_<NAME> (e.g. PARAM_W=8).
    """
    parameters = parameters or {}
    tag = "".join(f"_{k}{v}" for k, v in sorted(parameters.items()))
    build = ROOT / "tb" / "sim_build" / f"{top}_{simulator}{tag}"
    runner = get_runner(simulator)
    runner.build(sources=[ROOT / s for s in sources], hdl_toplevel=top,
                 build_dir=build, parameters=parameters, always=True,
                 timescale=("1ns", "1ps"), waves=True)
    results = runner.test(hdl_toplevel=top, test_module=test_module,
                          test_dir=Path(__file__).parent, build_dir=build, waves=True,
                          results_xml=build / "results.xml",
                          extra_env={f"PARAM_{k}": str(v) for k, v in parameters.items()})
    # cocotb only raises on failures under pytest; check here so it always does
    count, failed = get_results(results)
    if failed or not count:
        raise AssertionError(f"{failed} of {count} cocotb tests failed in {test_module}")
    return results
