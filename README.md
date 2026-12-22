# SpoofGuard

GPS spoofing detection, tested on the TEXBAT recordings. Run everything from the repo root.

| Step | Command | What it does |
|---|---|---|
| 1 | `python python/resample.py` | Shrinks the recording to 2.048 MS/s |
| 2 | `python python/acquisition.py` | Finds the satellites, with rough Doppler and code shift |
| 3 | `python python/tracking.py clean` | Follows every satellite found, 1 ms at a time |
| 4 | `python python/fetch.py ds2 300` | Downloads and shrinks 300 s of a spoofing recording (also `ds3`); run again to resume |
| 5 | `python python/tracking.py ds2` | Tracking on a downloaded recording |
| 6 | `python python/sqm.py` | Peak-shape metrics (delta, ratio) and Prompt power for everything tracked |
| Tests | `python -m pytest python` | |

## Tracking output

`data/tracking_prnNN.npz` has one row per millisecond. `I` and `Q` have 7 columns, one per
correlator tap. The tap offsets, in chips (+ = early), are:

| VE | E | EM | P | LM | L | VL |
|---|---|---|---|---|---|---|
| +1 | +0.5 | +0.25 | 0 | -0.25 | -0.5 | -1 |

The other fields are described at the top of `python/tracking.py`.

A satellite counts as locked when the signal stays in I (phase lock above 0.5 in every
second) and over 90 % of sign flips land on the same millisecond out of 20, as navigation
bits must. Each run also tracks a code that no satellite sends, which must not lock.

## Plots

- [Acquisition: one satellite found, one not](plots/acquisition_found_missing.png)
- PRN 23 tracking: [clean](plots/tracking_clean_prn23.png), [ds2](plots/tracking_ds2_prn23.png), [ds3](plots/tracking_ds3_prn23.png)
- Peak-shape metrics and Prompt power for clean, ds2 and ds3: [all satellites](plots/sqm_all.png), and one plot per satellite in `plots/sqm_prnNN.png`

## FPGA accelerator (validated on a physical Tang Primer 25K)

Verilog for one tracking channel plus the spoofing detector, a UART link and a host replay tool for the
Tang Primer 25K. See [fpga/README.md](fpga/README.md) for the architecture, protocol, build and reproduction
steps, and [fpga/HW_LOG.md](fpga/HW_LOG.md) for every board measurement.

**Status (2026-12-22): verified in simulation and on the physical board, all programming volatile (SRAM).** Every
board result was compared with the bit-exact fixed-point Python model:

| Stage | Measured on the board |
|---|---|
| Bring-up, UART | clock, pins and button confirmed; 2 Mbaud link with no corrupted bytes |
| Protocol, replay | error detection and exactly-once retransmission, including injected faults |
| Correlator | 670 periods on clean/ds2/ds3, 4 PRNs, 3- and 7-tap: 0 mismatches |
| Detector (watch mode) | clean and ds2 (0.1 s windows), ds3 (1 s production windows): every DETECT frame equal to the model; alarms at 110.3 s (ds2) and 118.0 s (ds3), none on clean |
| Adaptive taps | ds3 PRN 6, 54,022 periods at 1 s windows: every per-period tap mask, every detector window and every enabled correlator output equal to the model; scheduled scans, a suspicion trigger, and power and shape alarms; 34 % fewer active tap operations than always-7 after learning |

Known limitations (details in [fpga/README.md](fpga/README.md#known-limitations)):
* **UART throughput.** Replay runs at about 1.3-1.7 % of real time (13.7-17 kB/s of samples). The bottleneck is the
  board's USB debugger (about 64 B buffer, no flow control) and the stop-and-wait protocol, not the FPGA. The correlator
  itself accepts one sample per clock, about 24x real time at 50 MHz. That is a datapath property, not a measurement.
* **Dwell expiry is untested on hardware.** The adaptive run's segment ends while triggers keep 7 taps on, so the return
  to 3 taps after a dwell runs out is covered only by RTL simulation and the model.
* **Selected-case validation.** The board cases were chosen using the model's own predictions, so they can exercise
  every feature. They show that the hardware equals the model; they are not an independent measure of detection rate
  or false alarms. Detection performance comes from simulation on TEXBAT (`results/stage7/`), with few independent
  recordings.
* **Tap activity is not power.** "34 % fewer active tap operations" counts enabled correlator taps per sample. Power
  was not measured or estimated. Simulated switching suggests a much smaller saving at the correlator level (about 8 %
  on clean data, `results/stage7/switching_activity.md`).
* Fmax and resource use are open-source tool estimates. Fractional code-phase preload is not implemented.

| Step | Command |
|---|---|
| Setup | `pip install -r requirements.txt`, plus the [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) (iverilog, yosys, nextpnr, verilator) |
| All tests | `python -m pytest tb host python` (RTL cocotb tests, host tests, Python model tests) |
| Lint | `cd tb && python lint.py --top-module spoofguard_top ../rtl/*.v` |
| Bitstream | `python fpga/build.py --cpb 25` |
| Board runs | see [fpga/README.md](fpga/README.md#build-and-program) |
