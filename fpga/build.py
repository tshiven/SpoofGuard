"""Synthesize, place-and-route and pack spoofguard_top for the Tang Primer 25K with the
OSS CAD Suite (yosys -> nextpnr-himbaechel -> gowin_pack). Run from the repo root:

    python fpga/build.py [--top spoofguard_top] [--freq 50] [--cpb 434] [--buf-aw 15] [--det-win 1000 ...]

Outputs go to build/ (not committed): <top>.json (netlist), <top>_pnr.json, <top>.fs
(bitstream), and the logs yosys.log / nextpnr.log with resource use and timing.
Nothing is programmed; see fpga/README.md for that.
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUITE = Path(os.environ.get("OSS_CAD_SUITE", Path.home() / "oss-cad-suite"))
ENV = dict(os.environ, PATH=os.pathsep.join([str(SUITE / "bin"), str(SUITE / "lib"), os.environ["PATH"]]))
DEVICE = "GW5A-LV25MG121NC1/I0"
FAMILY = "GW5A-25A"


def run(cmd, log):
    cmd = [str(SUITE / "bin" / (cmd[0] + ".exe")), *cmd[1:]]   # Windows searches the parent PATH
    with open(log, "w") as f:
        r = subprocess.run(cmd, cwd=ROOT, env=ENV, stdout=f, stderr=subprocess.STDOUT, text=True)
    if r.returncode:
        print(Path(log).read_text()[-3000:])
        sys.exit(f"failed: {cmd[0]} (log: {log})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", default="spoofguard_top")
    ap.add_argument("--freq", type=float, default=50.0, help="target clock, MHz")
    ap.add_argument("--cpb", type=int, default=434, help="UART clocks per bit (434 = 115200 baud at 50 MHz)")
    ap.add_argument("--buf-aw", type=int, default=15, help="sample buffer = 2^N bytes")
    for name, default in (("win", 1000), ("settle", 5), ("scan", 10), ("dwell", 5), ("persist", 2)):
        ap.add_argument(f"--det-{name}", type=int, default=default,
                        help="detector parameter DET_%s (the host must use the same value)" % name.upper())
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()

    out = ROOT / "build"
    out.mkdir(exist_ok=True)
    srcs = sorted((ROOT / "rtl").glob("*.v"))
    extra = ""
    if a.top == "spoofguard_top":
        extra = (f"-set BUF_AW {a.buf_aw} -set DET_WIN {a.det_win} -set DET_SETTLE {a.det_settle} "
                 f"-set DET_SCAN {a.det_scan} -set DET_DWELL {a.det_dwell} -set DET_PERSIST {a.det_persist} ")
    script = "; ".join(
        [f"read_verilog -sv {' '.join(s.as_posix() for s in srcs)}",
         f"chparam -set CLKS_PER_BIT {a.cpb} {extra}{a.top}",
         f"synth_gowin -top {a.top} -family gw5a -json {(out / (a.top + '.json')).as_posix()}",
         "stat"])
    print("yosys ...")
    run(["yosys", "-p", script], out / "yosys.log")
    print("nextpnr ...")
    run(["nextpnr-himbaechel", "--json", str(out / f"{a.top}.json"),
         "--write", str(out / f"{a.top}_pnr.json"), "--device", DEVICE,
         "--vopt", f"family={FAMILY}", "--vopt", f"cst={ROOT / 'constraints' / 'tangprimer25k.cst'}",
         "--freq", str(a.freq), "--seed", str(a.seed),
         "--report", str(out / "timing.json")], out / "nextpnr.log")
    print("pack ...")
    run(["gowin_pack", "-d", FAMILY, "-o", str(out / f"{a.top}.fs"),
         str(out / f"{a.top}_pnr.json")], out / "pack.log")
    print(f"done: {out / (a.top + '.fs')}")


if __name__ == "__main__":
    main()
