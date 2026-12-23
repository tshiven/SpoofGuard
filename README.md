# SpoofGuard: Adaptive FPGA-Based GPS Spoofing Detection

A GPS receiver trusts any signal with the right format, and the civil GPS format is public, so a counterfeit
transmitter can take over a receiver without being noticed. SpoofGuard detects such attacks on an FPGA by watching the
shape of each satellite's correlation peak, which a counterfeit signal distorts. Its correlator switches between three
and seven correlation taps, using the wider view only when the detector has a reason to look. Every hardware output was
verified bit for bit against Python models, in simulation and on a physical Tang Primer 25K board replaying recorded
spoofing attacks.

**[Article](https://tshiven.github.io/SpoofGuard/)** · [Demo video](https://youtu.be/rvJYRA-mBtk) · [Technical report](docs/technical_report.md)

<p align="center">
  <img src="docs/figures/board.jpg" width="49%" alt="Sipeed Tang Primer 25K Dock running SpoofGuard">
  <img src="docs/figures/setup.jpg" width="40%" alt="Test setup: laptop host connected to the FPGA board">
</p>
<p align="center"><em>The Sipeed Tang Primer 25K (Gowin GW5A-LV25 FPGA) used for every board measurement, and the
test setup with the host laptop.</em></p>

## Demo video

<p align="center">
  <a href="https://youtu.be/rvJYRA-mBtk">
    <img src="https://img.youtube.com/vi/rvJYRA-mBtk/maxresdefault.jpg" width="70%" alt="SpoofGuard demo video (YouTube)">
  </a>
</p>

The video explains the detection idea and walks through results recorded on the FPGA during a TEXBAT spoofing attack:
the taps the hardware chose in each second, the moment it raised its alarms, and the comparison with the bit-exact
model. It presents recorded hardware results, not live GPS reception: the underlying board run replayed 54 seconds of signal
over 67 minutes of link time.

## How SpoofGuard works

**The signal.** Each GPS satellite transmits a repeating 1,023-chip code. A receiver correlates the incoming signal
with a local copy of the code, which produces a triangular peak, and samples it at a few points called taps: Prompt at
the peak, and Early and Late on either side.

**The attack.** An authentic and a counterfeit signal each produce a symmetric triangle. During a takeover the receiver
sees their sum, offset in delay and phase, so the peak leans, widens or develops a notch (panel a). The receiver's
tracking loop rebalances the Early and Late taps, which can hide the distortion from a conventional three-tap
detector; extra taps further out still see it (panel b, measured).

<p align="center">
  <img src="docs/figures/correlation_peak.png" width="85%" alt="Ideal and measured correlation peak distortion">
</p>
<p align="center"><em>(a) An authentic peak, a delayed counterfeit and their sum. (b) Measured tap profiles during the
TEXBAT ds3 attack: at 206 s the Early and Late taps are still balanced, while the very-early tap has turned negative.</em></p>

**The adaptive idea.** Seven taps see more, but cost more than twice the correlator work. SpoofGuard runs three taps by
default and switches to seven for a scheduled scan every tenth second or when the detector becomes suspicious, then
holds seven taps for five seconds.

**The split between host and FPGA.** Work that runs once per millisecond and benefits from floating point stays on the
host; per-sample work that must be bit-exact runs on the FPGA.

```mermaid
flowchart TB
  subgraph HOST["Host PC (Python)"]
    R["TEXBAT recording"] --> TR["Acquisition and<br/>tracking loops"]
  end
  subgraph FPGA["FPGA (Verilog, 50 MHz)"]
    BUF["Sample buffer<br/>32 KiB"] --> COR["7-tap correlator<br/>NCOs · C/A code · mixer"]
    COR --> DET["Peak-shape detector<br/>z-test · CUSUM"]
    DET -. "3 or 7 taps" .-> COR
  end
  TR -- "samples and frequency words (UART)" --> BUF
  COR -- "correlations every 1 ms" --> TR
  DET -- "alarms" --> TR
```

## Engineering highlights

- **32-bit code and carrier NCOs** set the code rate and carrier frequency to about 0.5 mHz resolution.
- **LFSR-based C/A code generation** implements the GPS-specified shift registers instead of storing 32 codes, and
  steps the register state forward or backward to produce the early and late chips.
- **Multiplier-free carrier mixing** restricts the carrier table to {±1, ±2}, so each product is a shift and a sign
  change: 12 LUTs instead of about 184 for general multipliers.
- **Pipelined seven-tap correlator** processes one sample per clock, with quarter-chip tap selection by multiplexers
  and 16-bit accumulators sized so they cannot overflow within a period.
- **Fixed-point signal quality monitoring** computes peak-shape metrics, a z-test and a CUSUM in integer arithmetic,
  using one shared sequential multiplier, divider and square-root unit and no DSP blocks.
- **Adaptive tap controller** implements scans, suspicion triggers and a dwell counter; the decision is one line of RTL.
- **Reliable UART link and buffered replay** recover from lost bytes and lost acknowledgments without ever duplicating
  or dropping a sample, by asking the FPGA what it received before resending.
- **Bit-exact verification** compares every RTL output with Python models in cocotb simulation and on the board.

Details and code excerpts are in the [technical report](docs/technical_report.md#5-hardware-implementation).

## Experimental results

| Result | Value | Evidence |
|---|---|---|
| Correlator outputs, adaptive run on the board | 676,308 enabled I/Q outputs, 0 mismatches | Board |
| Tap decisions, same run | 54,022 of 54,022 per-period tap masks equal the model's prediction | Board |
| Regression suite | 185/185 cocotb, host and model tests pass | Simulation |
| Active tap operations after learning, selected board run | 34 % fewer than always-seven | Board |
| Active tap operations on held-out clean data | 46 % fewer than always-seven | Simulation |
| Logic and DSP use | 6,254 LUT4 (27 %), 0 DSP blocks | Synthesis estimate |
| Estimated Fmax | 67.6 MHz against a 50 MHz target | Synthesis estimate |

The board results show that the hardware computes exactly what the model computes; they are not a measure of
detection accuracy. Fewer tap operations is not the same as lower power: simulated switching activity suggests a
correlator-level reduction of about 8 %, and no electrical power was measured.

<p align="center">
  <img src="plots/stage7/hw_vs_model_timeline.png" width="85%" alt="Adaptive run on the FPGA compared with the model">
</p>

**The FPGA choosing its own taps.** This run replayed a TEXBAT attack through the board. The top panel shows the taps
the FPGA used each second (bars) against the model's prediction made before the run (dots): seven taps while learning,
three afterwards with two scheduled scans, then seven again once the detector became suspicious. The bottom panel shows
the alarms the FPGA raised 2 to 3 s after the estimated attack onset at 119 s.

<p align="center">
  <img src="plots/stage7/taps_vs_detection.png" width="85%" alt="Tap cost against detection for the three policies">
</p>

**Why adaptive taps are worth testing.** In simulation over 41 satellite-attacks, always-three misses an attack whose
counterfeit peak lies 1.5 chips away, outside the Early-Late span. Adaptive correlation detects at least as many attacks
as always-seven while running 3.75 instead of 7 tap operations per sample on clean data.

## Limitations

- **Recorded data only.** The board replays TEXBAT recordings; it does not receive live GPS signals.
- **UART bottleneck.** Replay runs at 1.3 to 1.65 % of real time because of the board's USB-UART bridge. The
  correlator accepts one sample per clock, about 24 times real time, but real-time end-to-end operation was not
  demonstrated.
- **Limited evaluation data.** One clean recording and two attack scenarios; the false-alarm rate is poorly constrained,
  and the board cases were chosen with the model's predictions.
- **Multipath.** Reflections also distort the peak, so peak monitoring can flag a signal as suspicious but cannot
  authenticate it.
- **No power measurement.** Tap savings are counts of enabled taps, not measured electrical power.

The [article](https://tshiven.github.io/SpoofGuard/#limits) and the [technical report](docs/technical_report.md#9-limitations-and-conclusions) discuss these in full.

## Documentation

| Document | Contents |
|---|---|
| [Article](https://tshiven.github.io/SpoofGuard/) | The main technical write-up: the project explained from the signal up, with interactive figures and a replay of the recorded board run (source in [`docs/`](docs/index.html)) |
| [Demo video](https://youtu.be/rvJYRA-mBtk) | A walk through the recorded adaptive board run |
| [Technical report](docs/technical_report.md) | Static companion to the article: detection principle, architecture, implementation, results and trade-offs |
| Source code | [`rtl/`](rtl/) Verilog · [`tb/`](tb/) cocotb tests · [`host/`](host/) board link and replay · [`python/`](python/) models and signal processing |

### Secondary documentation

| Document | Contents |
|---|---|
| [Technical handoff](docs/technical_handoff.md) | Module hierarchy, design rationale, integer equations, thresholds, verification details, and where every measured result is recorded |
| [FPGA README](fpga/README.md) | Protocol, build and programming, board commands, throughput analysis |
| [Hardware log](fpga/HW_LOG.md) and [raw records](fpga/hw_results/) | What was observed on the board at each bring-up stage, with the raw records behind the board results |
| [Benchmark results](results/stage7/README.md) | Three-mode comparison, switching activity, board case selection |

## Setup and reproduction

Requirements: Python 3.12 with `pip install -r requirements.txt`, and the
[OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) (tested with build 20261216: iverilog, yosys,
nextpnr-himbaechel, gowin_pack, openFPGALoader, verilator). Run everything from the repository root.

```
python -m pytest tb host python          # 185 tests, about 21 minutes with data/ present
python fpga/build.py --cpb 25            # bitstream at 2 Mbaud, about 3 minutes
openFPGALoader -b tangprimer25k build/spoofguard_top.fs   # volatile SRAM load
```

The TEXBAT recordings and derived files in `data/` are not in git. The signal-processing pipeline that produces them:

| Step | Command | What it does |
|---|---|---|
| 1 | `python python/resample.py` | Resamples the clean recording to 2.048 MS/s, 2-bit I/Q |
| 2 | `python python/acquisition.py` | Finds the satellites, with coarse Doppler and code phase |
| 3 | `python python/tracking.py clean` | Tracks every satellite found, 1 ms at a time |
| 4 | `python python/fetch.py ds2 300` | Downloads and resamples 300 s of a spoofing recording (also `ds3`) |
| 5 | `python python/tracking.py ds2` | Tracking on a downloaded recording |
| 6 | `python python/sqm.py` | Peak-shape metrics and Prompt power for everything tracked |

Two tests need `data/` and are reported as skipped without it. Board runs (Stages 1 to 7) are listed in the
[FPGA README](fpga/README.md#build-and-program), and the simulation benchmark in
[`results/stage7/README.md`](results/stage7/README.md).

## References

TEXBAT: T. E. Humphreys et al., "The Texas Spoofing Test Battery," *Proc. ION GNSS 2012*;
dataset at <https://radionavlab.ae.utexas.edu/texbat>. Full references are in the
[technical report](docs/technical_report.md#references).
