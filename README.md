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

## FPGA accelerator (simulation-verified, not yet on hardware)

Verilog for one tracking channel plus the spoofing detector, a UART link and a host replay tool for the
Tang Primer 25K. See [fpga/README.md](fpga/README.md) for the architecture, protocol, build, the
hardware bring-up order and the known limitations.

| Step | Command |
|---|---|
| Setup | `pip install -r requirements.txt`, plus the [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) (iverilog, yosys, nextpnr, verilator) |
| All tests | `python -m pytest tb host python` (RTL cocotb tests, host tests, Python model tests) |
| Lint | `cd tb && python lint.py --top-module spoofguard_top ../rtl/*.v` |
| Bitstream | `python fpga/build.py` |
