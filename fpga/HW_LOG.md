# Hardware validation log (Tang Primer 25K Dock)

Only things observed on the physical board go here. Simulation and synthesis numbers are in
`fpga/README.md`.

## 2026-12-21: Stage 1, board recognition

* Board powered over USB: POWER LED green, READY LED off. Sipeed's wiki does not say what READY
  means for the 25K.
* **Windows does not enumerate the board.** No new USB device, no COM port, and no device with a
  driver error. `openFPGALoader --scan-usb` lists nothing. `openFPGALoader -b tangprimer25k --detect`
  fails with "unable to open ftdi device: device not found".
* Expected when working, per Sipeed's debugger page: two devices, "USB Converter A" (JTAG) and
  "USB Converter B" (UART), from the BL616 debugger. Their absence (even as an unknown device) points
  to the USB data link (cable, port or connector), not a missing driver.
* Tools present: openFPGALoader 1.2.0 (knows board `tangprimer25k`), yosys 0.72, nextpnr-himbaechel
  0.11.1, gowin_pack (OSS CAD Suite 20261216). No Gowin IDE or Sipeed programmer installed. No
  drivers installed or changed.
* Status: **blocked** on USB enumeration.
* Retry after reseating the cable: still no device, no COM port, and no openFPGALoader probe. The
  Windows PnP and System event logs show no USB arrival or failed-enumeration event for the board in the
  last 10 minutes (only the mouse and keyboard at 18:24). The host never saw a data connection.
* The same cable and laptop port enumerate an iPad (AutoPlay shown), and photos confirm the cable is in
  the Dock's debugger USB-C port. So cable, port and host are ruled out; the suspect is the BL616 debugger
  (firmware or hardware).
* Next diagnostic (proposed, not done): enter the BL616's ROM download (DFU) mode per Sipeed's
  update_debugger page (short the 3V3 and TDO test points on the bottom of the Dock before power-on). It
  should appear as a new CDC-ACM COM port. This reads nothing from and writes nothing to the debugger's flash.
  Not needed: see the next entry.
* After a laptop restart and a different USB-C to USB-C cable, **the debugger enumerates**. Which change
  fixed it is unknown. The DFU test was not done and no firmware was touched.
  * USB `VID_0403&PID_6010` (FT2232-compatible), product "USB Debugger", serial `2025030317`. That serial
    equals Sipeed's latest 25K debugger firmware version, so no update is needed.
  * Interface A ("USB Serial Converter A", MI_00) = JTAG channel, shown as COM3.
    Interface B ("USB Serial Converter B", MI_01) = UART to the FPGA, shown as COM4.
  * Drivers: FTDI's VCP driver 2.12.36.20 (`FTDIBUS` + `FTSER2K`) is already bound to both interfaces. It was
    installed automatically by Windows, not by us.
  * openFPGALoader (libusb) can see the device but cannot open it ("usb_open() failed", and `--scan-usb`
    crashes), because the FTDI driver owns it. Programming needs either WinUSB on interface A (Zadig) or a
    programmer that uses FTDI's own driver (Gowin/Sipeed Programmer). **Awaiting approval.**
* Approved: Zadig 2.9 from zadig.akeo.ie (Authenticode signature valid, signer Akeo Consulting). WinUSB was
  installed on interface 0 only. Result: MI_00 = WinUSB (libwdi), MI_01 = FTDIBUS, COM4 = FTSER2K (unchanged),
  COM3 gone. Undo: uninstall the MI_00 device in Device Manager and replug.
* `openFPGALoader -b tangprimer25k --detect` (JTAG 6 MHz): idcode 0x1281b, Gowin GW5A-25, irlength 8.
  **Stage 1 passed.**

## 2026-12-21: Stage 2, bring-up

* Rebuilt `bringup_top`: 13 s; estimated Fmax 185 MHz (estimate); one known warning (button net routing).
  Bitstream `build/bringup_top.fs`, sha256 starts `fa81577d2a0e0c58`.
* `openFPGALoader -b tangprimer25k build/bringup_top.fs`: SRAM erase, load, DONE. Volatile; flash not written.
* `python host/bringup.py --port COM4` at 115200 8N1: **echo 1024/1024 bytes correct** (every byte value 4
  times). This proves, on hardware: UART RX on B3 and TX on C3 in the right directions, COM4 = the FPGA UART, and
  that the clock on E2 matches the 434-clocks-per-bit divider. 8N1 tolerates about ±4 % mismatch, so the clock is
  50 MHz ± about 4 %. Not a precise frequency measurement.
* Button S1 (H11), three presses: six `0x55` bytes in pairs about 0.17 s apart (1.13/1.30 s, 12.97/13.15 s,
  14.37/14.55 s), and nothing while the button was idle. So **the pin is right and the button reaches the
  FPGA**. Two events per press: `bringup_top` only ignores the button for 10 ms after it triggers, so a
  second rising edge at the other end of the press (release bounce if S1 is active-high, or press bounce if
  it is active-low) sends a second byte. This is a limitation of the test design, not a correlator issue.
  The polarity is not yet proven. `spoofguard_top` treats S1 as an active-high reset, so if S1 were active-low the
  core would sit in reset whenever the button is not pressed. Decisive check at the start of Stage 4: the core
  must answer PING with S1 untouched.
* **Stage 2 passed** (clock about 50 MHz, UART pins, programming flow, button pin); S1 polarity is still open.

## 2026-12-21: Stage 3, UART reliability and throughput (bring-up echo design)

Tools: `host/uart_burst.py` (one write call of N bytes, checks the echo) and `host/uart_stress.py`
(seeded random stream; writes of `--chunk` bytes paced to a target rate; the echo is aligned with the sent stream so
gaps count as lost bytes). Raw per-run results: `fpga/hw_results/stage3_uart.jsonl`, `stage3_burst.jsonl`. All
bitstreams were loaded into SRAM only; the RTL is unchanged and only the `CLKS_PER_BIT` (cpb) build parameter varied.

* **Debugger buffer: about 64 B, with no flow control.** A single write of up to 64 B always survives at 115200, 1 M and 2 Mbaud.
  At 96 B or more it never does: the head and tail arrive and the middle is gone (a buffer overrun in the BL616, not
  FPGA behaviour). The host must write in small paced pieces.
* **Return path (FPGA to PC) about 60–70 kB/s.** At 1 Mbaud, echo at 50/55/60 kB/s was 9 of 9 runs clean (4.5 MB); at 70 kB/s and
  above there were large losses. This caps what an echo test can show; it does not affect SpoofGuard (34 B per ms of signal back).
* **Echo artifact.** `bringup_top` sends each byte in 10 x cpb + 2 clocks and holds one spare byte. If that is
  slower than the PC's rate, a long back-to-back stream drops single bytes. A cpb 1–2 % below nominal (430, 49) or short
  pieces avoid it. Not relevant to SpoofGuard, which does not echo.
* Paced 32 B pieces (cpb = nominal or the echo-safe variant):

  | Baud | cpb (FPGA baud) | Rate | Clean runs | Data | Lost / wrong |
  |---|---|---|---|---|---|
  | 115200 | 430 (116279) | 11 kB/s (95 %) | 3/3 | 0.17 MB | 0 / 0 |
  | 1 M | 49 (1.020 M) | 50–60 kB/s | 9/9 | 4.5 MB | 0 / 0 |
  | 1 M | 49 | 40 kB/s | 1/3 | 1.5 MB | 5 / 0 |
  | 2 M | 25 (exact) | 40 kB/s | 6/6 | 6.0 MB | 0 / 0 |
  | 2 M | 25 | 55 kB/s | 3/6 | 6.0 MB | 9 / 0 |
  | 3 M | 17 (2.941 M, -2.0 %) | 40 and 55 kB/s | 6/6 | 9.0 MB | 0 / 0 |
  | 3 M | 16 (3.125 M, +4.2 %) | bursts | 0/3 even at 32 B | - | fails (RX sampling too far off) |

* **No corrupted bytes** in any run within the limits above: every error was a *lost* byte or a lost run of bytes
  (overruns), never a wrong value. Rare losses (about 1 per MB) happen even below the limits, probably when Windows
  scheduling bunches writes; SpoofGuard must therefore detect and resend bad frames.
* Stage 3 outcome: the wire works at 115200, 1 M, 2 M and 3 M (cpb 17). The usable throughput is set by the debugger,
  about 40–60 kB/s with paced small writes, not by the baud rate.

### Stage 3: measured vs inferred

* Measured: the burst limit (≤64 B passes, ≥96 B never does, at 115200, 1 M and 2 M); per-run losses and rates in the table;
  zero corrupted bytes within the limits; cpb 16 at 3 Mbaud fails; the echo artifact disappears with a faster echo divider.
* Inferred: that the 64 B limit is a BL616 firmware buffer with no USB flow control (fits the head+tail pattern, not
  confirmed from its source); the ~60–70 kB/s return-path cap (one USB packet per ms is a likely explanation, not
  confirmed); that the rare losses come from Windows bunching writes; which direction lost each byte (an echo cannot tell).

## 2026-12-21: Stage 4, full SpoofGuard design (detector off)

Bitstream: `spoofguard_top` built with `--cpb 25` (2 Mbaud), defaults otherwise. Estimated Fmax 67.6 MHz (an
estimate; the 115200 build gave 75.6 MHz, so placement varies); LUT4 6254, DFF 3525, ALU 1964, BSRAM 16. SRAM load
only. sha256 starts `adc41d32ea4a6437`. Host: `host/fpga_link.py` (paced 32 B writes at ≤40 kB/s, exactly-once
DATA/FCW, fault injection) and `host/play.py` (new session order). Results: `fpga/hw_results/stage4_play.jsonl`.

* **Reset polarity:** the core answers PING with S1 untouched, so S1 is active-high, as constrained.
* **Protocol:** PING round trip 6.0 ms (mean of 50). LOAD, CTRL (flush), TAPS 0x2A/0x7F: clean ACKs, free 32768
  (= 32 KiB buffer). Bad checksum -> err `checksum`; bad length and unknown type -> `length/type`; truncated DATA ->
  no ACK, then PING reports `timeout` with free still 32768 (rolled back). Clear-errors works.
  Note: a timed-out frame gets no ACK (as in the cocotb test `truncated_frame_times_out`). The header comment in
  `rtl/proto_rx.v` says every frame gets one; the comment is inaccurate, the behaviour is as designed. RTL not changed.
* **Correlator on hardware vs the Python model (PRN 23, clean300, no preload), all bit-exact:** 5, 20, 100 and 300
  periods (300 ms of signal). 100 and 300 exceed the 32 KiB buffer, so these exercised about 270 top-ups. 0 retries.
  Several sessions ran back-to-back on one programming, each starting with LOAD + flush.
* **Detector off:** no DETECT frames, alarm latch clear, every result had sum_en = 0x7F (manual 7 taps).
* **Retransmission (fault injection in the host):** 5 runs of 100 periods, all bit-exact.
  * Corrupted and dropped frames: retries = corrupt + drop exactly (41 = 22 + 19 three times; 53 = 24 + 29;
    47 = 23 + 23 + 1 lost ACK on an idempotent command).
  * Lost ACKs on DATA/FCW: resolved from the FPGA's state as "taken" without resending, 21/21, 27/27 and 32/32.
  A duplicate or missing sample or FCW would have broken the bit-exact comparison.
* **Throughput with the real protocol:** 300 periods: 18.2 s, payload 17.0 kB/s = 34 k samples/s = **1.65 % of real
  time** (initial 32 KiB fill 1.57 s = 20.9 kB/s). With 5 % injected faults: 0.37 % (each dropped byte costs an
  84 ms timeout plus 150 ms settling). Limit: stop-and-wait, about 6 ms of ACK round trip per 255 B frame plus one PING
  and one FCW round trip per period. Inferred, not measured separately: the round trip is mostly USB/driver latency.
* **Stage 4 passed.**

## 2026-12-21: Stage 5, physical correlator verification

Same bitstream as Stage 4 (2 Mbaud). `rtl/proto_rx.v` header comment corrected (comment only: lint clean, and the
`tb/test_core.py`, `tb/test_core_detector.py`, `tb/test_top.py` and host tests pass, 11/11). Not rebuilt for the board:
a comment does not change the netlist. Suite: `host/hw_suite.py`; results `fpga/hw_results/stage5_suite.jsonl`,
`stage5_reset.jsonl`.

* **10/10 cases bit-exact, 0 mismatches.** Recordings clean300, ds2 and ds3; PRNs 7, 13, 20 and 23; segments from the start of the
  recordings and from inside the attacks (ds2 at 120 s and 150 s, ds3 at 125 s and 130 s), started mid-recording from the
  model's per-ms code phase and Doppler (no preload, as the RTL does). 7-tap in 5 cases, 3-tap (0x2A) in 4, plus the
  abandoned 10-period session (7-tap); one case at rate 3 (idle clocks between samples).
  670 periods, 1,372,161 samples processed, 9,380 correlator outputs compared (7,460 from enabled taps, 1,920 disabled
  taps that must be 0, and were). Every result's `sum_en` equalled the requested mask. Wall time 43.4 s; 0 retries.
* **Consecutive LOADs:** a session abandoned after 10 of 40 periods (FPGA stalled, 30.7 KB still buffered, 10 results
  sent), then LOAD + flush for a different recording and PRN: bit-exact. Every case also started with LOAD on the
  previous case's state.
* **Period boundaries and FCW updates:** each period used the model's own FCW pair, applied with the one-period
  host delay; any boundary or update-timing error would have broken bit-exactness in at least one of the 670 periods.
* **Reset:** power-on reset gave a clean state after every programming (free 32768, results 0, err 0). LOAD resets the
  channel (above). **S1 hardware reset:** with the FPGA mid-session (free 2044, 10 results, status 0x4b, taps 0x2A),
  a reset was observed 35.2 s into the monitoring window: free 32768, results 0, status 0x0e, err 0. That is exactly the
  power-on state, and a PING cannot cause it. A following 20-period session was bit-exact.
* Prompt magnitude (model): 1,166–5,217 on clean300/ds2 (the ds2 attack about twice clean: spoofer power); 389–454 in the
  ds3 attack segments (matched-power attack). Bit-exactness does not depend on this.
* **Stage 5 passed.**
* Full regression after the Stage 4–5 host changes and the comment fix: `pytest tb host python` **182 passed** (8 min 5 s).

## 2026-12-21/22: Stage 6, detector on the board: PASSED

* Bitstream for fast coverage: `spoofguard_top` with `--cpb 25 --det-win 100` (0.1 s windows; settle 5, learn 32, scan
  10, dwell 5, persist 2 unchanged): estimated Fmax 74.7 MHz, LUT4 6272, DFF 3522. Production config (WIN 1000) is
  the Stage 4 bitstream.
* Smoke test (WIN 100, clean300 PRN 13 from 60 s, 8 windows = 800 periods, 50 s): 8/8 DETECT frames equal to
  HwDetector fed the FPGA's own dumps; every DETECT arrived between its window's last RESULT and the next one;
  tracking bit-exact; 0 retries.
* First attempt at the three WIN 100 cases was cut at 21:49 when the laptop went to sleep (System event 42): USB
  dropped, so COM4 writes failed ("Access is denied"). No case had finished. Fix: the test script now holds a
  per-process "system required" request while it runs (no settings changed). The lid must stay open.
* Runs (2026-12-22, measured): the detector was enabled in always-7 mode, and each case kept the full calibration history,
  5 settle windows plus 32 learning windows. Each case began on clean signal before the attack. Every DETECT frame
  matched HwDetector field by field: phase, ok, mode, shape and power flags, excess counters, suspicion, U, D and overrun.
  HwDetector was fed the FPGA's own RESULT dumps. Every DETECT arrived in its window's slot (timing_ok). The correlator
  stayed bit-exact, with 0 retries and no overrun.

  | WIN | case | windows (run) | alarm windows | first alarm | DETECT match | time |
  |---|---|---|---|---|---|---|
  | 100 | clean300 PRN 13 from 60 s | 45 (8) | 0 | none | 45/45 | 274 s |
  | 100 | ds2 PRN 7 from 106 s | 47 (10) | 5 (all power) | window 42, 110.3 s | 47/47 | 286 s |
  | 1000 | ds3 PRN 7 from 79 s | 42 (5) | 4 (4 power, 1 shape) | window 38, 118.0 s | 42/42 | 2954 s |

* What is measured: the hardware decisions, the timing and the match with the model. What is inferred: that the alarms
  are caused by the attack. That rests on the TEXBAT onsets (ds2 about 110 s, ds3 about 116 s) and on 0 alarms on clean
  data. It covers one PRN per scenario and short run phases, so it is not a false-alarm-rate statistic.
* The runs were shortened on purpose: fewer run windows after learning. The ds3 run at WIN 100 was dropped,
  because ds3 is covered in the production config (WIN 1000). Results are in `hw_results/stage6_detect.jsonl`.

## 2026-12-22: Stage 7, adaptive taps on the board: PASSED

* Case: the committed plan's recommended case (`results/stage7/hw_cases.json`), measured on the board: TEXBAT ds3 PRN 6
  from 71 s, 54,022 periods (54 windows of 1 s, plus 2 dumps skipped at 3->7 switches, plus 20 spare). Production
  bitstream `spoofguard_top_cpb25.fs` (WIN 1000). Frozen thresholds: h3 4.16, h7 4.36, suspicion 3.20, power 4.16,
  CUSUM limit 14.27. DETCFG adaptive=1, so the detector drives the correlator's taps. Run with
  `host/hw_detect.py --stage7`.
* Results, all measured on the board:
  * Correlator: every enabled I/Q output was bit-exact with the 7-tap tracking model, and every disabled tap read 0.
    That is 676,308 enabled outputs out of 756,308.
  * Tap masks: all 54,022 per-period masks equal the prediction made from the MODEL's own dumps (not the FPGA's),
    including the two-dump latency of a tap change.
  * DETECT frames: 54/54 match HwDetector fed the FPGA's dumps, and 54/54 match the committed `hw_cases.json`
    prediction on every decision field. Timing was OK and nothing overran.
  * Taps per window: `777777777777777777777777777777777777773333333337377777`, identical to the prediction.
  * Features exercised:
    * Scheduled scans in run windows 37 and 47. Each was a single 7-tap window, followed by a return to 3 taps.
    * A suspicion trigger: window 48 is suspicious, and the switch from 3 to 7 taps happens at window 49.
    * Dwell: 7 taps were held through window 53 while triggers continued. Dwell expiry was not reached inside the
      segment.
    * Alarms: the power alarm from window 49 (121.0 s), and the shape-path z-test alarm from window 50 (122.0 s).
      Both held to the end. The onset for this satellite is about 119 s.
  * Tap utilization, measured as the enabled taps the FPGA reported per period:
    * Whole segment: 0.894. Learning always uses 7 taps, so this is dominated by learning.
    * Run phase (windows 37-53): 0.664, that is 33.6 % fewer tap-sample operations than always-7 over the same span.
    * This counts correlator activity. It is not a power measurement.
  * Replay: 4,024 s for 54 s of signal (1.34 % of real time, 13.7 kB/s payload, 270,969 frames). There was 1
    retransmission, resolved exactly-once (the correlator outputs stayed bit-exact).
* Implementation validation only. The case was selected using the model's own predictions (see
  `results/stage7/hw_cases.md`), so it shows the hardware does what the model does on a sequence that exercises every
  adaptive feature. It is not an independent detection-rate measurement.
* Incident: the first attempt (11:24) got no ACK for 5 PINGs right after programming, and no data was sent. COM4 and
  JTAG were fine, with no sleep event. Reprogramming the same bitstream fixed it. Seen once, root cause unknown;
  Stage 6 used the same sequence without trouble.
* Raw data: `hw_results/stage7_adaptive_raw.json.gz` (every RESULT and DETECT frame, DETECT arrival points, predicted
  masks, link stats) and `hw_results/stage7_adaptive.jsonl`. Plot: `plots/stage7/hw_vs_model_timeline.png`
  (`host/plot_stage7_hw.py`).
