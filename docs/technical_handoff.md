# SpoofGuard: consolidated technical handoff (final, 2026-12-22)

Source material for the technical report, not the report itself. Repo state: `main` = `b099f4cec252f60c2f91214ef01156301eff35fd`
(GitHub). Regression: 185/185 passed, 0 skipped, 21 min 20 s (`python -m pytest tb host python`, with `data/` present).
Development is frozen. All file paths are relative to the repo root.

Evidence labels used throughout: **BOARD** = measured on the Tang Primer 25K; **SIM** = simulation (cocotb RTL or Python
model); **EST** = open-source synthesis/place-and-route estimate.

## 1. What it is

A GPS L1 C/A spoofing-detection accelerator.
- **Host PC:** acquisition, PLL/DLL tracking loops, and sample replay.
- **FPGA** (Sipeed Tang Primer 25K, GW5A-LV25MG121): one 7-tap correlator channel and a correlation-peak-shape detector.
- **Adaptive taps:** the detector can switch the correlator between 3 taps (E, P, L) and 7 taps (VE, E, EM, P, LM, L, VL)
  to cut correlator activity.
- **Data:** TEXBAT `clean` (clean300), `ds2`, `ds3`, resampled to 2.048 MS/s with 2-bit I/Q (`python/resample.py`,
  `python/fetch.py`).

## 2. Architecture and module hierarchy

```
spoofguard_top            rtl/spoofguard_top.v      pins, reset button (active-high), UART
├─ uart_rx / uart_tx       rtl/uart_rx.v, uart_tx.v  8N1, 2-flop synchronizer, mid-bit sampling
└─ spoofguard_core         rtl/spoofguard_core.v
   ├─ proto_rx             rtl/proto_rx.v            frame parser: XOR checksum, length, 2^22-clock timeout
   ├─ sample_buf           rtl/sample_buf.v          32 KiB BSRAM ring, tentative write + commit/abort
   ├─ replay_ctrl          rtl/replay_ctrl.v         sample release, 2-deep FCW queue, stalls
   ├─ correlator_channel   rtl/correlator_channel.v
   │  ├─ nco_channel       rtl/nco_channel.v         2x phase_acc (32-bit code/carrier NCO), ca_code_gen, carrier_lut
   │  ├─ carrier_mixer     rtl/carrier_mixer.v
   │  ├─ tap_select        rtl/tap_select.v          quarter-chip tap delays
   │  └─ accum_dump        rtl/accum_dump.v          7 I + 7 Q 16-bit accumulate-and-dump, sum_en
   ├─ detector_regs        rtl/detector_regs.v       DETCFG / LOCK registers
   ├─ detector_channel     rtl/detector_channel.v
   │  ├─ window_accum      rtl/window_accum.v        26-bit window sums, skips dumps missing taps
   │  ├─ sqm_engine        rtl/sqm_engine.v          metrics, z-test, CUSUM; seq_mul / seq_div / seq_sqrt (rtl/seq_*.v)
   │  └─ tap_controller    rtl/tap_controller.v      scan / dwell / 3-7 choice
   └─ proto_tx             rtl/proto_tx.v            ACK / RESULT / DETECT frames
```

- **Bring-up design:** `rtl/bringup_top.v`, a UART echo plus a button that sends 0x55.
- **Pins:** `constraints/tangprimer25k.cst` lines 5-8. Clock E2, button H11, UART RX B3, UART TX C3.
- **Build:** `fpga/build.py` (yosys, then nextpnr-himbaechel, then gowin_pack).
- **Host scripts** (in `host/`):
  - Protocol and link: `protocol.py` (frame codec and parser), `fpga_link.py` (paced writes, exactly-once retransmit),
    `play.py` (replay session).
  - Software stand-in board: `fake_fpga.py`.
  - Board tests: `hw_suite.py` (Stage 5), `hw_detect.py` (Stages 6-7), `uart_stress.py` and `uart_burst.py` (Stage 3).
  - Plot: `plot_stage7_hw.py`.
- **Bit-exact models** (in `python/`): `hw_model.py` (correlator), `hw_tracker.py` (tracking as the FPGA plus host would
  do it), `hw_detector.py` (detector).
- **Float research code** (in `python/`): `tracking.py`, `detector.py`, `adaptive.py`, `evaluate_detector.py`,
  `evaluate_adaptive.py`.
- **Protocol:** frames are `A5 | TYPE | LEN | PAYLOAD | CHK`.
  - Host to FPGA: LOAD 1, FCW 2, CTRL 3, DATA 4, PING 5, TAPS 6, DETCFG 7, LOCK 8.
  - FPGA to host: ACK 0x80, RESULT 0x82, DETECT 0x84.
  - Details: `fpga/README.md` and `host/protocol.py`.

## 3. Design decisions and rationale

1. **Tracking loops run on the host; the FPGA correlates.** The FPGA sends one RESULT per 1 ms code period. The host
   answers with the FCWs for period k+2.
   - A 2-deep FCW queue plus a lockstep stall makes replay deterministic at any host speed, which equals the model's
     DELAY=1.
   - Sources: `rtl/replay_ctrl.v` header lines 8-17 and stall logic lines 110-112; `python/hw_tracker.py` lines 9-13.
2. **`period_next`.** It is high in the clock before the first sample of a new period, so a new FCW applies from step 0
   of that period.
   - This was the only change to shared RTL. Rationale and tests are in `fpga/README.md` ("The period-boundary signal");
     the tests are in `tb/test_core.py`.
   - Deleting the signal's held flag fails all three end-to-end tests.
3. **Buffered replay, not live streaming.** The UART is far below real time. DATA goes to a tentative write pointer and
   is committed only when the checksum is good (`rtl/sample_buf.v` lines 4-8), so a bad frame never plays.
4. **Exactly-once retransmission, host-only.** After a failure the host PINGs.
   - A DATA frame counts as taken if `free` fell by its length, and as not taken if `free` is unchanged.
   - An FCW counts as taken if `(qn + results_sent) mod 256` rose by exactly 1.
   - Both tests are valid only when the FPGA is "quiet": not playing, or stalled with an empty FCW queue.
   - Sources: `host/fpga_link.py` line 18 (docstring) and line 113.
   - A frame that stalls part-way is dropped after the timeout without an ACK (`rtl/proto_rx.v` header).
5. **Detector isolation.** The detector only reads the dumps and never touches samples or FCWs. It is off after reset.
   - Detector reset is `rst | cmd_load | load | det_restart | ~det_en` (`rtl/spoofguard_core.v` line 97). Including the
     early `cmd_load` was found by a mutation test (`tb/test_core_detector.py`, `detector_reload_uses_fresh_initial_taps`).
   - The tap mux is at `rtl/spoofguard_core.v` line 112.
6. **Tap switching only at period boundaries.** The correlator latches `tap_en` at a period start, so a new tap set
   reaches the dumps two dumps after the window that chose it.
   - The single dump after a 3->7 switch lacks taps, so it is skipped, never read as zeros.
   - Sources: `rtl/accum_dump.v` line 6; `rtl/window_accum.v` lines 9-13; `python/hw_detector.py` `run_recording`
     (lines 192-217).
7. **Sequential arithmetic.** One shared multiplier, divider and square-root unit per window
   (`rtl/sqm_engine.v` lines 110-114). No DSP multipliers are used.
   - The engine needs about 919 clocks; the next dump is at least 2047 clocks away (`host/hw_detect.py` docstring).
8. **Separate shape and power alarm paths, with separate references,** so shape-only performance can be read off alone
   (`python/hw_detector.py` header).
9. **Link settings, chosen from BOARD measurements:** 2 Mbaud, 32-byte writes paced to 40 kB/s. The BL616 debugger
   holds about 64 B and has no flow control (`fpga/HW_LOG.md` Stage 3).
10. **Volatile programming only.** SRAM loads via `openFPGALoader -b tangprimer25k`; flash was never written.

## 4. Equations

**Correlator and NCOs** (`python/hw_tracker.py`, `python/hw_model.py`):
- Code FCW = round(f_code / f_s * 2^32).
- Carrier FCW = round(f_D / f_s * 2^32), two's complement.
- Carrier: an 8-phase LUT with values {-2, -1, +1, +2}, 0.25 dB loss (`rtl/carrier_lut.v` lines 1-6).
- Tap offsets in chips: +1, +0.5, +0.25, 0, -0.25, -0.5, -1 (`python/tracking.py` line 54).

**Host tracking loops** (`python/tracking.py` lines 57-62 and 146-164):
- e_PLL = atan(Q_P / I_P) / 2pi.
- e_DLL = 0.5 (|E| - |L|) / (|E| + |L|).
- Frequency update: f_D += K_I e_PLL + K_P (e_PLL - e_PLL,prev).
  - B_PLL = 15 Hz and w_n = B / 0.53, so K_P = 1.414 w_n and K_I = w_n^2 T.
- Code rate: f_code = 1.023 MHz (1 + f_D / L1) + 4 B_DLL e_DLL, with B_DLL = 1 Hz.

**Detector**, all integer (`python/hw_detector.py` lines 1-36 and 120-191; RTL `rtl/sqm_engine.v`,
`rtl/window_accum.v`, `rtl/tap_controller.v`):
- **Window sums:** S_k = sum over WIN = 1000 dumps of sign(I_P) I_k, 26-bit.
- **Shape metrics:** X = trunc(N 2^16 / (2 S_P)) in Q3.16, saturated at +-(2^19 - 1).
  - N = S_e - S_l ("delta") or S_e + S_l ("ratio"), for the tap pairs EL, EM, VE.
  - 3-tap mode has only dEL and rEL.
- **Power metric:** amp = S_P >> 6.
- **Validity:** lock held for the whole window and S_P >= p_min. Invalid windows change nothing.
- **Learning** (32 valid windows): M = sum X and V = (32 sum X^2 - (sum X)^2) >> 4.
- **z-test:** d = X - (M >> 5). |z| > h is computed exactly as d^2 2^14 > h^2 V, with h^2 in Q8.8.
- **Reference update,** only if that path did not exceed: M += ((X << 5) - M) >> 5 and V += ((d^2 << 6) - V) >> 6.
- **CUSUM on dEL:**
  - sigma8 = isqrt(V), c = M >> 2, e = (X << 3) - c, K = sigma8 >> 1.
  - U = sat(max(0, U + e - K)) and D = sat(max(0, D - e - K)).
  - "slow" alarm when U or D > LAM = (LIM sigma8) >> 8.
- **Alarms:** shape alarm = shape exceedance PERSIST = 2 windows in a row, or slow. Power alarm = power exceedance
  2 windows in a row.
- **Tap control:**
  - trigger = suspect | shape exceed | half (U or D > LAM / 2) | shape alarm
    | (power_trigger & (power exceed | power alarm)).
  - dwell <- DWELL = 5 on a trigger, otherwise it counts down.
  - mode7 = dwell > 0 | scan index wraps to 0 (SCAN = 10).
  - Learning uses 7 taps, and the first run window is a scan.

**Threshold calibration** (SIM; frozen before any board run):
- Bisection on the threshold for a target raw clean exceedance rate (`python/detector.py` lines 142-159).
- Target alpha = 1 %: alpha/2 for the z-test and alpha/2 for CUSUM (`python/evaluate_detector.py` lines 24 and 63-69).
- Calibration uses clean300 0-150 s; 150-300 s is held out.
- Suspicion threshold at a 2 % clean rate (`python/adaptive.py` line 33; `python/evaluate_adaptive.py` lines 32-44).
- Frozen values: h3 4.157, h7 4.364, suspicion 3.203, LIM 14.275, power threshold = h3
  (`python/benchmark_modes.py` lines 80-83; `results/stage7/modes.json`).

## 5. Verification methodology

- **SIM, RTL vs models:** every RTL output is compared bit for bit with HwTracker or HwDetector.
  - `tb/test_core.py`: period results, `period_next` and FCW timing.
  - `tb/test_core_detector.py`: DETECT frames vs the model fed the RTL's own dumps; the adaptive switch; `tap_en` never
    changes within 200 clocks of a dump; alarms reach the host; reload.
  - `tb/test_tap_controller.py`: random triggers vs a reference model, which covers dwell expiry.
  - `tb/test_detector_spoofed.py` and the `real_recording` test: real TEXBAT dumps through the RTL detector.
  - 185 tests in total.
- **BOARD:** replay recorded segments and compare every returned frame with the models.
  - **Correlator:** `host/play.py` `run_session` checks every RESULT. In adaptive mode the comparison is masked: enabled
    taps must equal the 7-tap model and disabled taps must read 0.
  - **Detector:** HwDetector is fed the FPGA's own dumps and compared field by field (`host/detcheck.py`). Fields: phase,
    validity, modes, exceed/suspect/half/slow flags, both alarms, U, D, overrun.
  - **Timing:** each DETECT must arrive after its window's last RESULT and before the next one.
  - **Stage 7 independent predictions:** per-period tap masks predicted from the MODEL's dumps (`host/hw_detect.py`
    `predict_masks`, line 91), and the pre-registered window trace in `results/stage7/hw_cases.json`. An offline dry run
    reproduced that trace exactly before the board run.
- **Segments starting mid-recording** (`host/hw_suite.py` `segment`, lines 52-67):
  - sample offset = time[m] f_s;
  - code phase = time[m] 1.023e6 - 1023 m - code_shift[m];
  - the board starts at phase 0, with no preload.
- **Calibration history:** every detector case contains the full 5 settle + 32 learning windows, on pre-attack signal.
- **Case selection:** the Stage 7 case was chosen using the model's predictions (`python/hw_segments.py`,
  `results/stage7/hw_cases.md`), so it is implementation validation (see limitations).

## 6. Numerical results

**BOARD** (`fpga/HW_LOG.md`; raw data in `fpga/hw_results/`):

| Stage | Result |
|---|---|
| 1-2 | JTAG idcode 0x1281b. 1024/1024-byte echo at 115200. Clock 50 MHz +-4 %. Button active-high |
| 3 | 0 corrupted bytes ever (all errors were losses at the debugger). Clean with paced 32 B writes at 115200, 1 M, 2 M (cpb 25) and 3 M (cpb 17); cpb 16 fails. 2 Mbaud adopted (`stage3_*.jsonl`) |
| 4 | 5-300 periods bit-exact. Fault injection: 5 runs of 100 periods bit-exact; retries = corrupt + drop; lost ACKs resolved as taken 21/21, 27/27, 32/32. 17 kB/s = 1.65 % of real time. PING round trip 6.0 ms (`stage4_play.jsonl`) |
| 5 | 10 cases, 670 periods, 1,372,161 samples, 9,380 outputs (7,460 enabled), **0 mismatches**, 43.4 s. Reset button verified (`stage5_suite.jsonl`, `stage5_reset.jsonl`) |
| 6 | 0.1 s windows: clean300 PRN 13, 45/45 windows match, 0 alarms; ds2 PRN 7, 47/47 match, first alarm 110.3 s (power). 1 s windows: ds3 PRN 7, 42/42 match, first alarm 118.0 s. Timing OK, 0 retries (`stage6_detect.jsonl`) |
| 7 | ds3 PRN 6 from 71 s, 54,022 periods, adaptive mode, 1 s windows: 676,308/676,308 enabled outputs bit-exact, every disabled tap 0; 54,022/54,022 tap masks as predicted; 54/54 windows equal both the model and the pre-registered prediction; 2 skipped dumps; scans at windows 37 and 47; suspicion trigger at 48 -> 7 taps from 49; power alarm 121.0 s; shape (z-test) alarm 122.0 s; active tap share 0.664 in the run phase (34 % fewer tap operations), 0.894 overall; 4,024 s of replay; 1 retry resolved exactly once (`stage7_adaptive.jsonl`, `stage7_adaptive_raw.json.gz`) |

**EST** (nextpnr 0.11.1, for the bitstream used on the board: `--cpb 25`, WIN 1000):
- LUT4 6254 (27 %), flip-flops 3525 (15 %), ALU 1964 (11 %), block RAM 16 (28 %).
- Estimated Fmax 67.6 MHz against a 50 MHz target.
- The `--det-win 100` build: 6272 LUT4, 74.7 MHz.

**SIM** (`results/stage7/README.md`, `modes.md`, `switching_activity.md`):
- **False alarms:** 2 declared events in every mode, over about 1,650 held-out clean windows, both on PRN 32.
- **Detection:** every ds2 and ds3 satellite detected in every mode. Median latency with the power check is 2 s (ds2)
  and 5 s (ds3).
- **Injected 1.5-chip attack:** always-3 detects 2/4; always-7 and adaptive detect 4/4.
- **Adaptive tap use:** 7 taps in 19 % of clean windows, 46 % fewer tap operations than always-7.
- **Switching activity:** with 3 taps, 57 % fewer accumulator toggles but only about 10 % fewer for the whole
  correlator (fixed modes). Estimated adaptive saving about 8 % on clean data.

## 7. Plots

- **Stage 7 hardware vs model timeline:** `plots/stage7/hw_vs_model_timeline.png` (BOARD; the |z| panel is model only).
- **Stage 7 simulation:** the 7 PNGs in `plots/stage7/` (taps vs detection, tap utilization, switching activity, z
  statistics, and others).
- **Earlier analysis:**
  - Acquisition: `plots/acquisition_found_missing.png`.
  - Tracking: `plots/tracking_{clean,ds2,ds3}_prn23.png`.
  - Peak-shape metrics: `plots/sqm_all.png` and `plots/sqm_prnNN.png`.

## 8. Known limitations

1. **UART replay runs at 1.3-1.7 % of real time** (13.7-17 kB/s of samples). The limit is the debugger (about 64 B
   buffer, no flow control) and the stop-and-wait ACK round trip, not the FPGA; real-time input would need about
   10 Mbaud. The correlator takes 1 sample per clock, about 24x real time at 50 MHz, which is a datapath property, not
   a measurement.
2. **Dwell expiry is untested on hardware.** Covered in SIM only.
3. **Model-selected board cases.** The board runs show hardware = model. They are not an independent detection-rate,
   latency or false-alarm measurement, and they use one satellite per scenario.
4. **Tap activity is not power.** No power was measured or estimated.
5. **Limited evaluation data.**
   - One clean recording; ds2 and ds3 are the same sky plus a spoofer.
   - Onsets are estimated from a 1 dB power change.
   - Clean windows are strongly correlated (lag-1 r up to 0.97 for amp), and the false alarms come from one
     satellite's CUSUM.
   - The power-path calibration is unstable.
6. **EST numbers are at one placement seed, not sign-off.**
7. **No fractional code-phase preload:** tracking starts at phase 0, so pull-in is slower.
8. **The 1-byte XOR checksum is weak against burst errors.**
9. **One unexplained event:** a fresh SRAM load once answered no PINGs; reprogramming fixed it (`fpga/HW_LOG.md`, Stage 7).

## 9. Reproduction

- **Setup and build:** `fpga/README.md` ("Build and program", "Reproducing").
- **Board commands, Stages 1-7:** the same section, steps (1)-(5).
- **Simulation benchmark:** `results/stage7/README.md` ("Reproduce").
- **Environment:** Python 3.12 with `requirements.txt`; OSS CAD Suite build 20261216.

## 10. Evidence map for the technical report

Where each number in [`technical_report.md`](technical_report.md) comes from (paths relative to the repo root):

| Claim | Source |
|---|---|
| Board results, Stages 1-7 | `fpga/HW_LOG.md`; raw logs in `fpga/hw_results/` |
| Adaptive run counts (676,308 enabled and 80,000 disabled I/Q values, 54,022 masks, 0.664 share) | `fpga/hw_results/stage7_adaptive_raw.json.gz`, `stage7_adaptive.jsonl` |
| Pre-registered prediction | `results/stage7/hw_cases.json`, `hw_cases.md` |
| Mode comparison and frozen thresholds | `results/stage7/modes.md`, `modes.json`, `README.md` |
| Switching activity | `results/stage7/switching_activity.md` |
| Fixed-point vs float detector (1.5e-5) | `results/stage7/compare_detector.txt` |
| Resources and Fmax | `fpga/README.md` (Results), `fpga/HW_LOG.md` Stage 4 |
| Frame sizes for the real-time bandwidth estimate | `host/protocol.py` (4 overhead bytes per frame; 12-byte FCW frame) |

Derived, not measured: attack onset times and the real-time bandwidth estimate. Recomputed for the report, the
host-to-FPGA requirement is about 10.5 Mbaud (1,024,000 B/s of samples, plus DATA framing and FCW frames, at 10 line
bits per byte), slightly above the "about 10 Mbaud" given in section 8.
