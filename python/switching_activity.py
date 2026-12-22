"""Stage 7: how much less does the correlator switch with 3 taps than with 7? (RTL simulation)

Runs the committed correlator_channel RTL (git HEAD, extracted to a temporary folder;
the working tree is not used) in Icarus Verilog on the same real TEXBAT samples twice,
once with tap_en = 0x2A (E, P, L) and once with 0x7F (all seven), dumps a VCD and counts
bit toggles of every register and named net, grouped by block.

Four different quantities, never to be mixed up:
  active tap operations     taps enabled x samples (3 or 7 per sample): what the
                            controller chooses; counted by benchmark_modes.py.
  simulated transitions     bit toggles in this zero-delay RTL simulation, per block
                            (e.g. the 14 accumulator registers): THIS FILE, measured
                            in simulation for fixed 3-tap and fixed 7-tap operation.
  estimated adaptive        the two simulated totals weighted by the model's simulated
  switching activity        7-tap share. An estimate built on two simulations; the
                            adaptive mode itself is not simulated here, and the 3->7
                            switch transients are ignored.
  power consumption         NOT measured or estimated anywhere in this project. Toggles
                            ignore glitches, capacitance, routing, LUT mapping, clock
                            tree, static power and the detector (window_accum also adds
                            only the needed taps and is not included).

Stimulus: clean300 PRN 13 from 60 s (a Stage 5/6 segment), started at a code period
boundary like play.build_reference, with the model's code and carrier words held
constant (open loop is fine for a few ms: activity, not tracking, is measured).

    python python/switching_activity.py [--periods 10]
        -> results/stage7/switching_activity.json, switching_activity.md
"""
import argparse
import json
import os
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path

import numpy as np

from hw_tracker import HwTracker, carrier_word, code_word
from resample import FS
from tracking import CHIP_RATE

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "stage7"
SUITE = Path(os.environ.get("OSS_CAD_SUITE", Path.home() / "oss-cad-suite"))
RTL = ["correlator_channel", "nco_channel", "phase_acc", "ca_code_gen", "carrier_lut",
       "carrier_mixer", "tap_select", "accum_dump"]
REC, PRN, START_MS = "clean300", 13, 60_000
MODES = {"3-tap (0x2A)": 0x2A, "7-tap (0x7F)": 0x7F}

TB = """`timescale 1ns/1ps
module tb;
  reg clk = 0, rst = 1, sample_en = 0, load = 0;
  reg [1:0] si = 0, sq = 0;
  reg [3:0] mem [0:NS-1];
  wire [111:0] i_sum, q_sum; wire [6:0] sum_en; wire period_next, dump_valid;
  integer k, dumps = 0;
  correlator_channel dut (.clk(clk), .rst(rst), .sample_en(sample_en), .sample_i(si),
    .sample_q(sq), .load(load), .prn(6'dPRN), .code_fcw(32'dCODE), .carr_fcw(32'dCARR),
    .tap_en(7'dTAPS), .i_sum(i_sum), .q_sum(q_sum), .period_next(period_next),
    .sum_en(sum_en), .dump_valid(dump_valid));
  always #10 clk = ~clk;
  always @(posedge clk) if (dump_valid) dumps = dumps + 1;
  initial begin
    $readmemh("samples.hex", mem);
    repeat (4) @(posedge clk); rst <= 0;
    @(posedge clk); load <= 1; @(posedge clk); load <= 0; @(posedge clk);
    $dumpfile("act.vcd"); $dumpvars(0, dut);
    for (k = 0; k < NS; k = k + 1) begin
      sample_en <= 1; si <= mem[k][3:2]; sq <= mem[k][1:0]; @(posedge clk);
    end
    sample_en <= 0; repeat (4) @(posedge clk);
    $display("DUMPS %0d", dumps); $finish;
  end
endmodule
"""


def stimulus(periods):
    with np.load(ROOT / "data" / f"val_{REC}_hw_nopre_prn{PRN:02d}.npz") as v:
        t = float(v["time"][START_MS])
        phase = t * CHIP_RATE - 1023 * START_MS - float(v["code_shift"][START_MS])
        dop = float(v["doppler"][START_MS])
    tr = HwTracker(PRN, -phase, dop, preload=False)
    first = int(round(t * FS)) + tr.skip                  # host loads at a period start
    n = periods * 2048 + 64
    iq = np.fromfile(ROOT / "data" / f"{REC}_2048k_2bit.bin", dtype=np.int8, count=2 * n,
                     offset=2 * first).astype(np.int64)
    def code(x):
        return ((x < 0).astype(int) << 1) | (np.abs(x) == 3).astype(int)
    nib = (code(iq[0::2]) << 2) | code(iq[1::2])
    return nib, code_word(tr.code_rate), carrier_word(dop)


def toggles(vcd_path):
    """Bit toggles per hierarchical signal name, ignoring x/z and the initial dump."""
    names, width, last = {}, {}, {}
    count = defaultdict(int)
    scope = []
    with open(vcd_path) as f:
        for line in f:
            if line.startswith("$scope"):
                scope.append(line.split()[2])
            elif line.startswith("$upscope"):
                scope.pop()
            elif line.startswith("$var"):
                p = line.split()
                width[p[3]] = int(p[2])
                names.setdefault(p[3], ".".join(scope + [p[4]]))
            elif line.startswith("$enddefinitions"):
                break
        for line in f:                      # a signal's first value (the $dumpvars block) never counts
            c = line[0]
            if c in "#$":
                continue
            if c in "01xzXZ":
                val, ident = c, line[1:].strip()
            elif c in "bB":
                val, ident = line[1:].split()
            else:
                continue
            if any(ch in val for ch in "xzXZ"):
                last.pop(ident, None)
                continue
            v = int(val, 2)
            if ident in last:
                count[ident] += bin(v ^ last[ident]).count("1")
            last[ident] = v
    return {names[i]: n for i, n in count.items()}, {names[i]: w for i, w in width.items()}


def group(name):
    parts = name.split(".")
    parts = parts[parts.index("dut") + 1:] if "dut" in parts else parts
    block = parts[0] if len(parts) > 1 else "top"
    if block == "acc":
        leaf = parts[-1]
        if leaf in ("i_acc", "q_acc"):
            return "acc: running sums (14 x 16 bit)"
        if leaf in ("i_sum", "q_sum"):
            return "acc: dumped sums"
        return "acc: other"
    return {"nco": "NCOs + C/A code", "mixer": "carrier mixer", "taps": "tap select"}.get(
        block, "channel top / sample regs")


def run(nib, code, carr, taps, work):
    (work / "samples.hex").write_text("\n".join(f"{x:x}" for x in nib) + "\n")
    tb = (TB.replace("NS", str(len(nib))).replace("PRN", str(PRN))
          .replace("CODE", str(code)).replace("CARR", str(carr)).replace("TAPS", str(taps)))
    (work / "tb.v").write_text(tb)
    env = dict(os.environ, PATH=os.pathsep.join([str(SUITE / "bin"), str(SUITE / "lib"),
                                                 os.environ["PATH"]]))
    srcs = [str(work / f"{m}.v") for m in RTL] + [str(work / "tb.v")]
    subprocess.run([str(SUITE / "bin" / "iverilog"), "-g2012", "-o", str(work / "sim"), "-s", "tb", *srcs],
                   check=True, env=env, cwd=work)
    out = subprocess.run([str(SUITE / "bin" / "vvp"), "-n", str(work / "sim")], check=True, env=env, cwd=work,
                         capture_output=True, text=True).stdout
    dumps = int(out.split("DUMPS")[1].split()[0])
    count, width = toggles(work / "act.vcd")
    (work / "act.vcd").unlink()
    by = defaultdict(int)
    for name, n in count.items():
        by[group(name)] += n
    return dict(by_block=dict(by), total=sum(count.values()), dumps=dumps)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--periods", type=int, default=10)
    a = ap.parse_args()
    nib, code, carr = stimulus(a.periods)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                          text=True).stdout.strip()
    # blob ids identify the exact RTL text simulated, independent of later commits
    blobs = {m: subprocess.run(["git", "rev-parse", f"HEAD:rtl/{m}.v"], cwd=ROOT, check=True,
                               capture_output=True, text=True).stdout.strip() for m in RTL}
    res = {}
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for m in RTL:
            src = subprocess.run(["git", "show", f"HEAD:rtl/{m}.v"], cwd=ROOT, check=True,
                                 capture_output=True, text=True).stdout
            (work / f"{m}.v").write_text(src)
        for label, taps in MODES.items():
            res[label] = run(nib, code, carr, taps, work)
            print(label, res[label], flush=True)

    modes = json.loads((OUT / "modes.json").read_text())["results"]["shape+power"]
    shares = {"clean held-out": modes["clean_held"]["adaptive"]["summary"]["seven_share"],
              "ds2 (whole run)": modes["ds2"]["adaptive"]["summary"]["seven_share"],
              "ds3 (whole run)": modes["ds3"]["adaptive"]["summary"]["seven_share"]}
    a3, a7 = res["3-tap (0x2A)"]["total"], res["7-tap (0x7F)"]["total"]
    acc3 = res["3-tap (0x2A)"]["by_block"].get("acc: running sums (14 x 16 bit)", 0)
    acc7 = res["7-tap (0x7F)"]["by_block"].get("acc: running sums (14 x 16 bit)", 0)
    adaptive = {k: dict(seven_share=f, channel_vs_always7=(f * a7 + (1 - f) * a3) / a7,
                        acc_vs_always7=(f * acc7 + (1 - f) * acc3) / acc7)
                for k, f in shares.items()}
    doc = dict(kind="SIMULATED RTL switching activity (Icarus, zero-delay VCD toggle count); "
                    "not power, not a board measurement",
               rtl_blobs=blobs, generated_on_commit=head, stimulus=dict(rec=REC, prn=PRN, start_ms=START_MS,
                                                periods=a.periods, samples=len(nib),
                                                code_fcw=code, carr_fcw=carr),
               results=res, ratio_3_over_7=a3 / a7,
               adaptive_estimate=adaptive,
               note="ESTIMATED adaptive activity = 7-tap share x simulated 7-tap toggles + "
                    "(1 - share) x simulated 3-tap toggles; the shares come from modes.json "
                    "(model simulation). Not a simulation of adaptive mode, not power.")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "switching_activity.json").write_text(json.dumps(doc, indent=1))
    blocks = sorted(set(res["3-tap (0x2A)"]["by_block"]) | set(res["7-tap (0x7F)"]["by_block"]))
    L = ["# Correlator switching activity, 3 vs 7 taps (SIMULATED RTL transitions, not power)", "",
         f"Committed RTL (generated on {head[:7]}; blob ids in the JSON), Icarus zero-delay, "
         f"{len(nib)} real samples ({a.periods} code periods, {REC} PRN {PRN} from "
         f"{START_MS / 1000:.0f} s), fixed 3-tap and fixed 7-tap runs. Bit transitions of "
         "registers and named nets; no glitches, routing, clock tree or detector.", "",
         "| Quantity | What it is | Where |", "|---|---|---|",
         "| active tap operations | enabled taps x samples (3 or 7 per sample), chosen by the "
         "controller | modes.md (model simulation) |",
         "| simulated transitions | bit toggles in this RTL simulation | the first table below |",
         "| estimated adaptive switching activity | simulated toggles weighted by the model's "
         "7-tap share | the second table below |",
         "| power consumption | not measured or estimated | - |", "",
         "## Simulated transitions (fixed modes)", "",
         "| block | 3-tap transitions | 7-tap transitions | 3 / 7 |", "|---|---|---|---|"]
    for b in blocks:
        t3 = res["3-tap (0x2A)"]["by_block"].get(b, 0)
        t7 = res["7-tap (0x7F)"]["by_block"].get(b, 0)
        L.append(f"| {b} | {t3:,} | {t7:,} | {t3 / t7:.2f} |" if t7 else f"| {b} | {t3:,} | 0 | - |")
    L += [f"| **total** | **{a3:,}** | **{a7:,}** | **{a3 / a7:.2f}** |", "",
          "## Estimated adaptive switching activity (not simulated as such)", "",
          "Simulated fixed-mode transitions weighted by the adaptive mode's simulated 7-tap "
          "share (modes.json, shape + power); 3->7 switch transients ignored.", "",
          "| data | 7-tap share | correlator transitions vs always-7 | accumulator transitions vs always-7 |",
          "|---|---|---|---|"]
    for k, v in adaptive.items():
        L.append(f"| {k} | {v['seven_share']:.0%} | {v['channel_vs_always7']:.2f} | "
                 f"{v['acc_vs_always7']:.2f} |")
    (OUT / "switching_activity.md").write_text("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
