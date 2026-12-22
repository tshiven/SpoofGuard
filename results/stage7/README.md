# Stage 7: adaptive 3/7-tap benchmark (analysis, prediction and board result)

Four kinds of evidence are kept apart everywhere in this folder and in `plots/stage7/`:

| Label | Meaning |
|---|---|
| **SIMULATION** | Fixed-point detector model (`python/hw_detector.py`, bit-exact with the RTL) on hardware-model tracking results. |
| **PREDICTED** | The same model on a board-equivalent re-track of a segment: what the board must reproduce. Not yet run on hardware. |
| **SIMULATED RTL ACTIVITY** | VCD toggle counts from Icarus simulation of the committed RTL. Not power, not a board measurement. |
| **BOARD** | Physical measurements: the Stage 7 board run (section "Board result"; `fpga/HW_LOG.md`, `fpga/hw_results/stage7_adaptive*.json*`) and Stage 6 results quoted from `fpga/hw_results/stage6_detect.jsonl`. Everything else here was written before the board run. |

Four quantities about cost are also kept apart; only the first three exist in this project:

| Quantity | What it is | Kind | Where |
|---|---|---|---|
| **Active tap operations** | Taps enabled x samples: 3 or 7 per sample, as chosen by the controller per window | SIMULATION (model's decisions) | `modes.md`, `taps_vs_detection.png`, `tap_utilization.png` |
| **Simulated accumulator transitions** | Bit toggles of the 14 tap-accumulator registers in a zero-delay RTL simulation, fixed 3-tap and fixed 7-tap runs | SIMULATED RTL ACTIVITY | `switching_activity.md` (first table), `switching_activity.png` |
| **Estimated adaptive correlator switching activity** | The simulated fixed-mode transitions of the whole correlator, weighted by the adaptive mode's simulated 7-tap share. Adaptive mode itself was not simulated in RTL; switch transients ignored | ESTIMATE built on two simulations | `switching_activity.md` (second table) |
| **Actual power consumption** | Not measured, not estimated. Transitions ignore glitches, capacitance, routing, LUT mapping, clock tree, static power and the detector | - | - |

## Reproduce (about 3 minutes in total, single process)

```
python python/benchmark_modes.py      # modes.json, modes.md                 (~25 s)
python python/compare_detector.py     # unchanged script; output kept in compare_detector.txt
python python/hw_segments.py          # hw_cases.json, hw_cases.md            (~1-2 min)
python python/switching_activity.py   # switching_activity.json, .md         (~15 s; needs OSS CAD Suite)
python python/plot_benchmark.py       # plots/stage7/*.png
python -m pytest python/test_benchmark.py   # z statistic vs the RTL test, session padding, VCD counting
```

Run them in this order (`hw_segments.py` and `switching_activity.py` read `modes.json`). Two consecutive full runs gave
byte-identical JSON, markdown and PNG files. Each JSON records the SHA-256 of its input files and of the source files the
numbers depend on, plus the commit it was generated on (context only; the RTL is identified by git blob ids).
Thresholds are not tuned anywhere in Stage 7: they are recomputed by the unchanged protocol from clean300
0-150 s and come out as h3 4.157, h7 4.364, suspicion 3.203, CUSUM 14.275, hp = h3 (identical to the earlier runs).

## Main results (SIMULATION)

* **False alarms** (clean300 150-300 s, 11 satellites, about 1650 windows): 2 declared alarm events in every mode
  (both on PRN 32); raw exceedances 5 (always-3), 5 (always-7), 6 (adaptive). All five in the fixed modes, and five of
  adaptive's six, are the PRN 32 CUSUM; none is a z-test exceedance. Adaptive's sixth is a single z-test exceedance on PRN 3
  (its references are staler). The z-statistic figure therefore shows no fixed-mode window above its threshold.
  95 % interval for the raw rate 0.1-0.7 % treating windows as independent, 0.03-1.0 % with the effective count from the
  z statistic's lag-1 correlation (0.31-0.35, about 800-870 effective windows); see the limitations.
* **Detection**: every mode detects every ds2 and ds3 satellite. With the power flag, median latency is 2 s (ds2) and 5 s (ds3)
  in all three modes. On the shape metrics alone, latencies spread from 2 to 71 s and the medians move with single satellites.
* **The one systematic gap is the injected 1.5-chip spoofer**, which sits outside the E-L span: always-3 detects 2 of 4 (one at
  56 s), always-7 detects 4/4 (median 2 s), adaptive detects 4/4 (median 6.5 s; its scans and triggers have to reach the outer taps first).
* **Active tap operations**: the adaptive mode runs 7 taps in 19 % of held-out clean windows (scheduled scans alone would be
  10 %; suspicion triggers add the rest): 3.75 active tap operations per sample on average, against 7 (46 % fewer). After an
  attack begins it runs 7 taps in 75-97 % of windows. This counts enabled taps; it is not switching activity or power.
* Single-satellite differences between adaptive and always-7 are **not** evidence that adaptive is more sensitive. Two mechanisms
  cause them, both checked: (1) every 3->7 switch skips one dump, so adaptive windows drift a few ms against the others and a CUSUM
  sitting at its limit can cross a window earlier (ds2 PRN 10: 22 s vs 66 s); (2) the outer-tap references update only in 7-tap
  windows, so less of a slow pre-alarm drift is learned (ds3 PRN 30: 6 s vs 65 s). The same staleness gives adaptive its extra
  clean exceedance.

## Switching activity

* **Simulated accumulator transitions** (fixed modes, 10 code periods of clean300 PRN 13, committed RTL, zero-delay): 3 taps
  give **57 % fewer transitions in the tap accumulators** (3/7 = 0.43), close to the 4/7 fewer active tap operations.
* **Simulated correlator transitions** (fixed modes): the NCOs, code generator, mixer and sample registers switch identically in
  both modes and dominate, so the **whole correlator has only 10 % fewer transitions** (3/7 = 0.90).
* **Estimated adaptive correlator switching activity**: weighting the two simulated totals by the adaptive mode's simulated 7-tap
  share gives about 0.92 of always-7 on held-out clean data (accumulators alone 0.53) and 0.97-0.98 during attacks. This is an
  estimate, not a simulation of adaptive mode.
* **Power**: not measured or estimated. The 46 % fewer active tap operations do not mean 46 % less power; on this evidence the
  correlator-level switching saving is about 8 % on clean data, before any static power, clock tree or routing.

## Board test (PREDICTED; reuses Stage 6)

**This is an implementation-validation case, not a detection test.** The segment was selected *using the model's own
predictions*: a segment qualifies only if the model predicts a scheduled scan, mode switches, a power alarm and a shape alarm
inside it. A board run therefore checks that the hardware reproduces the bit-exact model, window by window, on a sequence that
exercises every adaptive feature. Because it was chosen for its predicted outcome, it says nothing independent about detection
rate, latency or how the detector generalizes to other recordings; those numbers are the SIMULATION results above, with their
limitations.

What Stage 6 already shows on the board (100 ms-window bitstream, always-7 watch mode): every DETECT frame equal to the model fed
the FPGA's own dumps (settle, learning, run phases, all flags, CUSUM U and D), DETECT timing, tracking bit-exact, and a declared power
alarm (ds2 PRN 7, 110.3 s), 0 retries, 60.9 s of replay per 1000 periods. Those checks are not repeated.

Not yet shown on the board, and therefore the content of the Stage 7 test: the detector driving `tap_en` (adaptive mode), the skipped
dump after each 3->7 switch, scheduled scans, trigger + dwell, a declared **shape** alarm, and the production 1000 ms-window build.

**One case covers all of it: ds3 PRN 6, from 71 s for 54 windows (54,022 periods, about 55 min at the Stage 6 rate).**
Predicted, from a re-track identical to the board's (code phase 0, no preload, one-period FCW delay):

| windows | what happens |
|---|---|
| 0-36 (71-108 s) | settle + learning, 7 taps, all before 110 s (5 s before the earliest ds3 onset estimate) |
| 37 (109 s) | first run window: scheduled scan, 7 taps |
| 38-46 | 3 taps |
| 47 (119 s) | scheduled scan, 7 taps (no trigger), then 3 taps again at window 48 |
| 48 (120 s) | suspicion + power exceedance -> trigger |
| 49- (121 s on) | 7 taps (dwell); power alarm at 121 s (2.6 x its limit) |
| 50 (122 s) | shape alarm, z-test above threshold 2 windows in a row (1.9 x h7); both alarms held to the end |

The segment ends 3 windows after the shape alarm, so the predicted alarms have room; the CUSUM reaches its own limit only in the
last window (1.06 x), which the board must also reproduce through U and D. Alternate (power alarm only, no shape alarm): ds2 PRN 13
from 51 s, 53 windows. Running both is redundant for the adaptive checks.

Requirements for the run (tool changes belong to the hardware session, not made here):
1. DETCFG run=1, **adaptive=1**, power-trigger on, p_min 1000, and the frozen thresholds above (the `Registers()` defaults, hp 4.0
   and rounded values, give identical decisions on both cases, checked, but the frozen values are the protocol).
2. Replay `periods` from `hw_cases.json`, not windows x 1000: each 3->7 switch skips one dump.
3. Compare, per window, every DETECT field against `HwDetector` fed the FPGA's own dumps, and per period that `sum_en` is
   0x2A or 0x7F as the predicted mode string says, with disabled taps reading 0. Also compare with the pre-registered
   prediction in `hw_cases.json` (tap mode string and alarm windows).
4. Keep the laptop awake for about an hour (Stage 6 sleep fix).

Not needed: always-3 / always-7 runs at 1000 ms (covered by Stage 5 + 6 plus the bit-exact model), a clean false-alarm run (tens of
windows say nothing about a rate near 0.5 %), and a second satellite.

## Board result (BOARD, 2026-12-22)

The recommended case was run on the Tang Primer 25K with the production bitstream (1000 ms windows), DETCFG adaptive=1 and
the frozen thresholds (`host/hw_detect.py --stage7`, 54,022 periods, 4,024 s of replay, 1 retransmission resolved exactly once).
The hardware reproduced the pre-registered prediction completely:

* every enabled I/Q output was bit-exact with the 7-tap tracking model, and disabled taps read 0: 676,308 outputs
* every per-period tap mask (54,022) equals the prediction, including the dump skipped after each 3->7 switch (2 skipped)
* every DETECT window (54) equals the prediction in `hw_cases.json` and `HwDetector` fed the FPGA's own dumps; timing OK
* tap modes `777777777777777777777777777777777777773333333337377777`: scans at windows 37 and 47, trigger at 48 -> 7 taps from
  49, power alarm at 121.0 s, shape (z-test) alarm at 122.0 s, both held to the end
* measured active tap share: 0.664 of always-7 in the run phase (34 % fewer tap operations), 0.894 over the whole segment
  (learning is all 7 taps). That is enabled taps, not power.

Not exercised on the board: dwell expiry, because the triggers continue to the end of the segment (covered in RTL simulation).
Timeline plot: `plots/stage7/hw_vs_model_timeline.png`. The case was model-selected (see above), so this is implementation
validation only.

## Limitations

* **Correlated clean windows.** Within a satellite, consecutive 1 s windows are strongly correlated for the width and amplitude
  metrics (lag-1 r about 0.84 for rEL and 0.97 for amp); between satellites over the same seconds the mean correlation is small
  (0.01-0.05) but reaches 0.44-0.68 for some pairs (one receiver, one antenna). The 1650 held-out windows are therefore far fewer
  independent observations, and both declared false-alarm events and 15 of the 16 raw exceedances come from one satellite
  (PRN 32, all from its slow CUSUM), so the held-out false-alarm rate is effectively one satellite's slow drift. The z statistic is less correlated (lag-1
  0.31-0.35) because the references follow slow drift; the effective-count interval uses that and ignores both cross-satellite
  dependence and longer-range correlation, so it is still optimistic.
* **Estimated onsets.** ds2/ds3 onsets come from a 1 dB prompt-power change against clean300 (median 110 s and 116 s;
  per satellite 100-110 s and 115-119 s). TEXBAT does not give onset times in this pipeline. Latencies are relative to these
  estimates; the learning spans of the board cases end before the earliest per-satellite estimate minus 5 s.
* **Few independent recordings.** One clean recording (clean300) supplies calibration and held-out false alarms; ds2 and ds3
  are the same sky plus a spoofer; the injected attacks are synthetic and built on clean300 itself, on 4 satellites. There is no
  independent test set, so detection rates have no meaningful interval and medians move with single satellites.
* **Shape+power false alarms** rest on an unstable power-path calibration (raw rate jumps from 2.3 % to 0 between hp 3.96 and
  3.97; `compare_detector.txt`).
* **Detection definition** has no deadline (any alarm after onset counts); the 60 s-deadline counts are given alongside.
* **The board case is model-selected** (see above): its outcome is not evidence of detection performance.
* **Board predictions** assume the board's tracking equals `HwTracker` from the segment start (shown bit-exact in Stage 5 for
  segments up to 300 periods, in Stage 6 up to 42,000, and in the Stage 7 board run 54,022) and the detector equals `HwDetector` (Stage 6, 100 ms windows).
