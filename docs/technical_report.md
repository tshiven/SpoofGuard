# SpoofGuard: An Adaptive FPGA Architecture for GPS Spoofing Detection

**Design, Implementation and Physical Hardware Validation**

Shiven Tiwari · Electrical Engineering, UCLA · December 2026

Full implementation details: [technical handoff](technical_handoff.md) · [FPGA README](../fpga/README.md)

---

## Overview

GPS receivers trust any signal that has the right format, and the civil GPS format is public. SpoofGuard is an FPGA
design that looks for a side effect of a spoofing attack: a distortion in the shape of each satellite's correlation
peak. A host PC acquires and tracks satellites in recorded signals, while a Gowin FPGA performs the per-sample
correlation and runs a fixed-point detector. The central design question is whether the extra correlator taps that
peak-shape monitoring requires can be switched on only when they are likely to help.

The main results:

1. **A correlator and detector that run on a physical FPGA.** A Sipeed Tang Primer 25K replayed TEXBAT spoofing
   recordings, and every output was checked against bit-exact Python models: 676,308 of 676,308 enabled correlator
   outputs and 54 of 54 detector windows matched in a 54-second adaptive run.
2. **Hardware that chooses its own taps.** In the same run, all 54,022 per-period tap decisions made by the FPGA matched
   a prediction committed before the run, and the board raised alarms 2 to 3 s after the estimated attack onset.
3. **Fewer tap operations without losing the wider view.** In simulation, adaptive 3/7-tap correlation detected every
   attack that always-on seven taps detected, including one that three taps miss, with 46 % fewer tap operations on
   clean data.
4. **A compact implementation.** The design uses an estimated 27 % of the FPGA's logic and no DSP multipliers.

Throughout, results are labelled `BOARD` (measured on the FPGA), `SIM` (fixed-point model or RTL simulation) or `EST`
(open-source place-and-route estimate).

<p align="center">
  <img src="figures/board.jpg" width="49%" alt="Tang Primer 25K Dock">
  <img src="figures/setup.jpg" width="40%" alt="Test setup with laptop">
</p>

*Figure 1. Left: the Tang Primer 25K Dock used for every board measurement. The GW5A-LV25 FPGA sits on the central
module; the USB-C port connects to an on-board BL616 debugger that provides JTAG programming and the UART link. Right:
the test setup during the adaptive board run.*

### Contents

1. [The problem: GPS spoofing](#1-the-problem-gps-spoofing)
2. [Detection principle](#2-detection-principle)
3. [Proposed solution: adaptive 3/7-tap correlation](#3-proposed-solution-adaptive-37-tap-correlation)
4. [System architecture](#4-system-architecture)
5. [Hardware implementation](#5-hardware-implementation)
6. [Bringing the design up on the board](#6-bringing-the-design-up-on-the-board)
7. [Experimental results](#7-experimental-results)
8. [Engineering trade-offs](#8-engineering-trade-offs)
9. [Limitations and conclusions](#9-limitations-and-conclusions)

---

## 1. The problem: GPS spoofing

The civil GPS L1 C/A signal is weaker than the thermal noise at the antenna, and its format is published [1], so a
software-defined radio can generate a convincing copy. A spoofer first aligns its counterfeit signals with the authentic
ones and then slowly drags the receiver's timing or position away. Nothing in the civil signal is authenticated, so a
standard receiver follows the counterfeit without noticing [3].

During the takeover, however, both signals are present inside the receiver at once. Their sum can distort the
correlation peak that every receiver already computes. Monitoring that shape, called signal quality monitoring (SQM),
was developed to detect faulty satellites [5] and has been evaluated as a spoofing defense [4]. Its cost is extra
correlation hardware in every receiver channel, and that cost is what this project tries to reduce.

## 2. Detection principle

### 2.1 Correlation and tracking

Each satellite repeats a 1,023-chip pseudorandom code every millisecond [1]. A receiver multiplies the incoming samples
by a local copy of the code, the replica, and sums over one period. Plotted against the replica's offset, this sum
forms a triangle two chips wide. A receiver evaluates only a few points on the triangle, called taps: Prompt (P) at the
estimated peak, and Early (E) and Late (L) half a chip on either side. SpoofGuard can add four more, at ±0.25 chip
(EM, LM) and ±1 chip (VE, VL).

Two tracking loops keep the replica aligned [7]. A phase-locked loop (15 Hz bandwidth) follows the carrier, and a
delay-locked loop (DLL, 1 Hz) moves the replica until the early and late magnitudes balance, using the error
$\tfrac12(|E|-|L|)/(|E|+|L|)$.

### 2.2 Why a counterfeit distorts the peak

On its own, an authentic signal and a counterfeit signal each produce a clean, symmetric triangle. The distortion comes
from their superposition: two triangles at different code delays, with different amplitudes and carrier phases. When
the carriers are in phase the second triangle adds, and the peak widens or leans; when they are out of phase it
subtracts, and the peak narrows or develops a notch. As the attacker drags its delay away, the composite shape changes
from second to second (Figure 2).

![Correlation peak: ideal and measured](figures/correlation_peak.png)

*Figure 2. (a) An ideal correlation triangle, a delayed counterfeit copy and the sum the receiver sees, with the seven
tap positions. (b) Measured tap profiles for TEXBAT scenario ds3, satellite PRN 6 (1 s averages normalized by Prompt).
At 206 s, E and L are still equal, while VE has turned strongly negative.*

This also explains the method's fundamental limit. Multipath, a reflection from the ground or a building, is a
delayed, weaker, phase-shifted copy of the authentic signal, which is exactly the structure of a counterfeit. A
distorted peak shows that more than one copy of the code is arriving, not who sent it. Correlation-based detection can
therefore flag a signal as suspicious but cannot conclusively authenticate it, and an attacker who aligns carefully
enough can keep the distortion small.

### 2.3 How the tracking loop hides distortion from three taps

The DLL is designed to remove early-late imbalance. When a counterfeit skews the composite peak, the loop shifts the
replica until $|E| = |L|$ again, within about a second. Prompt then sits off the authentic peak, but a detector that
watches only the E−L asymmetry sees a balanced pair. In effect, the tracking loop absorbs the symptom that a three-tap
detector is looking for, and only changes faster than the loop can follow survive as brief spikes.

The DLL can balance only one pair of taps. After it rebalances E and L, the composite peak is generally still
asymmetric at ±0.25 and ±1 chip, and its width is still abnormal. Figure 2b shows this at 206 s, and Figure 3 shows it
over time: the E−L asymmetry produces short spikes, while the VE−VL asymmetry swings for tens of seconds. A counterfeit
peak more than half a chip away can also escape E and L entirely. These are the reasons to add taps.

### 2.4 Metrics and detection rule

The detector works on one-second windows. For each tap $k$ it sums $S_k = \sum \mathrm{sign}(I_P)\, I_k$ over 1,000
one-millisecond correlation results, which removes the navigation data bits. Each tap pair then gives an asymmetry and
a width metric, and the Prompt amplitude gives a measure of received signal power:

$$
\Delta = \frac{S_\mathrm{early} - S_\mathrm{late}}{2\,S_P}, \qquad
\rho = \frac{S_\mathrm{early} + S_\mathrm{late}}{2\,S_P}
$$

Three taps provide only the E/L pair; seven taps provide six shape metrics.

![Peak-shape metrics for PRN 6](../plots/sqm_prn06.png)

*Figure 3. Change in each shape metric and in received signal power for PRN 6, relative to the clean recording. In ds2
the stronger counterfeit raises received power by about 10 dB while the peak stays symmetric; in ds3, where the powers
are matched, the shape metrics swing strongly. The detector therefore keeps separate shape and signal-power paths.*

After five settling windows the detector learns each metric's mean and variance over 32 windows and then scores every
new window as $|z| = |X - \text{mean}|/\sigma$. An exceedance in two consecutive windows raises an alarm, and a
two-sided CUSUM test [6] on the E−L asymmetry catches slow drifts. All thresholds were calibrated once, on the first
150 s of the clean recording, for a 1 % exceedance rate, and were then frozen; the values are listed in the
[handoff](technical_handoff.md#4-equations).

## 3. Proposed solution: adaptive 3/7-tap correlation

Seven taps give the detector three times as many shape metrics, but they also run more than twice as many
accumulators, all the time. The adaptive controller keeps the correlator at three taps by default and enables all seven
only when the wider view is likely to matter (Figure 4).

![Adaptive tap sets, switch timing and controller](figures/adaptive_taps.png)

*Figure 4. (a) The two tap sets. (b) Switch timing: the first one-millisecond result after a switch to seven taps was
computed with the old tap set, so the detector skips it. (c) The per-window decision made by the tap controller.*

- During settling and learning, all seven taps are used, because the outer-tap references must be learned.
- Afterwards, three taps are the default, and seven are used for:
  - a scheduled scan every tenth window, which keeps the outer-tap references current and limits how long a distortion
    visible only to the outer taps can go unnoticed;
  - a trigger, which holds seven taps for a five-window dwell. A trigger is a z-score above a suspicion level (set
    below the alarm threshold), any threshold exceedance, a CUSUM past half its limit, an alarm, or optionally a
    signal-power exceedance.

Because suspicion is reached before an alarm and the dwell spans several windows, a single borderline window cannot
make the mode flicker. In the RTL the whole policy reduces to one line:

```verilog
mode7 <= dwell_next != 0 || index_next == 0;   // 7 taps while dwelling, or on a scheduled scan
```

The cost of adapting is that outer-tap references update only in seven-tap windows, so they are slightly staler than in
an always-seven design, and an outer-tap-only attack is seen only after a scan or trigger brings those taps in.

## 4. System architecture

The work is split by rate. Tasks that run once per millisecond and benefit from floating point, acquisition and the
tracking loops, stay on the host. Per-sample work, which must be bit-exact with a fixed-point model, runs on the FPGA:
at 2.048 MS/s, seven taps with I and Q outputs need 28,672 accumulations per millisecond for a single satellite.

```mermaid
flowchart TB
  subgraph HOST["Host PC · Python"]
    T["TEXBAT recording<br/>2.048 MS/s, 2-bit I/Q"] --> A["Acquisition<br/>PRN, Doppler, code phase"]
    A --> L["Tracking loops, every 1 ms<br/>PLL 15 Hz · DLL 1 Hz"]
    L <--> K["Link layer<br/>paced writes · exactly-once retry"]
    K --> M["Bit-exact reference models<br/>check every returned frame"]
  end

  K -->|"DATA, FCW, control<br/>USB-UART bridge, 2 Mbaud"| RX

  subgraph FPGA["FPGA · GW5A-LV25 at 50 MHz · Verilog"]
    RX["uart_rx · proto_rx<br/>checksum, length, timeout"] --> SB["sample_buf<br/>32 KiB, commit or abort"]
    RX --> RC["replay_ctrl<br/>2-deep FCW queue, stalls"]
    SB --> RC
    RC --> CC["correlator_channel<br/>2 NCOs · C/A generator · mixer · 7 taps"]
    CC -->|"14 sums per ms"| WA
    subgraph DET["detector_channel"]
      WA["window_accum<br/>26-bit sums"] --> SQ["sqm_engine<br/>metrics · z-test · CUSUM"] --> TC["tap_controller<br/>scan · dwell"]
    end
    TC -.->|"tap_en"| CC
    CC --> TX["proto_tx · uart_tx<br/>ACK · RESULT · DETECT"]
    SQ --> TX
  end

  TX -->|"RESULT, DETECT, ACK"| K
```

*Figure 5. System architecture. The tap enable signal (dotted) is the only path by which the detector affects the
correlator; the detector never touches samples or frequency words.*

The two halves run in lockstep. After each one-millisecond code period the FPGA returns 14 correlator sums, and the
host answers with frequency control words (FCWs) for the period after next. The FPGA queues two FCWs and stalls until
the next one arrives, so replay is deterministic however slowly the host responds. Samples are sent ahead into a
32 KiB on-chip buffer rather than streamed, because the link is far slower than real time (Section 8.2).

## 5. Hardware implementation

The correlator processes one sample per clock through a short pipeline (Figure 6). The design choices below all serve
two goals: keep the logic small, and keep every result bit-exact with the Python model.

![Correlator datapath](figures/datapath.png)

*Figure 6. Correlator datapath, one sample per clock; shaded blocks are registered. A side-band register carries each
sample's code chips and period flag beside the mixer, so everything belonging to one sample reaches the accumulators on
the same clock.*

**Code generation.** Instead of storing a 1,023-bit code for each of 32 satellites, the design implements the two
10-bit linear-feedback shift registers defined in the GPS specification, $G_1 = 1 + x^3 + x^{10}$ and
$G_2 = 1 + x^2 + x^3 + x^6 + x^8 + x^9 + x^{10}$. The early and late taps need the previous and next chip, which the
design obtains by stepping the register state forward or backward combinationally rather than adding a delay line.

**Numerically controlled oscillators.** Code and carrier timing come from two 32-bit phase accumulators with a
frequency resolution of $f_s/2^{32} \approx 0.48$ mHz. Because every tap offset is a whole number of quarter chips, the
code accumulator's top bits are enough to select each tap's chip with a 2-input multiplexer.

**Multiplier-free carrier mixing.** The carrier is stored as an 8-entry table restricted to {−2, −1, +1, +2}, at a
computed loss of 0.25 dB. With 2-bit samples in {±1, ±3}, every product is a sample that is possibly doubled and
possibly negated, so no multiplier is needed:

```verilog
// carrier_mixer.v: multiply by a LUT level in {-2,-1,+1,+2}; c[0] = 1 for |c| = 1, c[2] = sign
function signed [3:0] scale(input signed [2:0] v, input signed [2:0] c);
    reg signed [3:0] m;
    begin
        m     = c[0] ? {v[2], v} : {v, 1'b0};   // x1 (sign-extend) or x2 (shift)
        scale = c[2] ? -m : m;                   // negate for negative levels
    end
endfunction
```

Written with the `*` operator, the synthesis tool built general multipliers costing about 184 LUTs plus 131 wide
multiplexers; this form costs 12 LUTs.

**Accumulator sizing.** The mixed values never exceed ±9, so a 16-bit accumulator can absorb 3,640 samples, well over
the 2,048 in one period, and needs no saturation logic. Fourteen accumulators (7 taps × I, Q) dump once per period. A
disabled tap's accumulator holds still and reports 0, and the tap set changes only at a period boundary.

**Pipeline timing.** A new FCW must take effect on exactly the clock edge that starts a code period, or the hardware
no longer matches the model. The oscillator provides a look-ahead signal, `period_next`, one clock before that
edge, so the replay controller can present the queued FCW in time. This was the only change to the shared correlator
logic during integration.

**Fixed-point detector.** The detector is integer-only and bit-exact with its Python model. Its z-test compares squares,
which avoids a square root and a division for every test:

$$
|z| > h \iff d^2 \cdot 2^{14} > H_2 \cdot V, \qquad d = X - \text{mean},\quad H_2 = h^2 \text{ in Q8.8}
$$

Because a window completes only once per second, one shared sequential multiplier, divider and square-root unit is
sufficient. Against the floating-point research code, the worst metric difference was 1.5 × 10⁻⁵, about one
least-significant bit.

**Resources** `EST`. Estimates from nextpnr-himbaechel 0.11.1 for the bitstream used on the board (one placement seed,
not a sign-off timing analysis):

| Resource | Used | Available | Share |
|---|---:|---:|---:|
| LUT4 | 6,254 | 23,040 | 27 % |
| Flip-flops | 3,525 | 23,040 | 15 % |
| Block RAM (sample buffer) | 16 | 56 | 28 % |
| DSP multipliers | 0 | 56 | 0 % |
| Estimated Fmax | 67.6 MHz | target 50 MHz | |

*Source files for this section: [`rtl/`](../rtl/) (`ca_code_gen.v`, `phase_acc.v`, `carrier_mixer.v`, `accum_dump.v`,
`sqm_engine.v`, `tap_controller.v`) and the models in [`python/`](../python/) (`hw_model.py`, `hw_detector.py`).
Bit widths and the integer equations are in the [handoff](technical_handoff.md#4-equations).*

## 6. Bringing the design up on the board

The board is a Sipeed Tang Primer 25K [8], with a Gowin GW5A-LV25 FPGA (23,040 LUT4s). Bitstreams were built with the
open-source Yosys, nextpnr-himbaechel and gowin_pack flow and loaded over JTAG into configuration memory. The on-board
BL616 microcontroller serves both as the JTAG programmer and as the USB-UART bridge to the host.

Stress tests of that bridge produced the most consequential finding of the bring-up. Writes of up to 64 bytes always
arrived intact at 115,200 baud, 1 Mbaud and 2 Mbaud, but writes of 96 bytes or more always lost their middle. This
points to a buffer of about 64 bytes in the bridge firmware with no flow control. Bytes were lost but never corrupted,
so the host sends paced 32-byte writes, and the protocol was designed to recover from losses without ever duplicating
or dropping a sample.

Each data frame carries 510 samples and an XOR checksum, and the FPGA commits it to the sample buffer only after the
checksum passes. The difficult case is a good frame whose acknowledgment is lost, because resending it would duplicate
samples. The host never resends blindly; it asks the FPGA what happened (Figure 7).

```mermaid
sequenceDiagram
  participant H as Host link layer
  participant F as FPGA (proto_rx, sample_buf)
  H->>F: DATA frame
  F->>F: tentative write, verify checksum, commit
  F--xH: ACK lost
  Note over H: No ACK. Do not resend yet.
  H->>H: wait until the FPGA is not consuming data
  H->>F: PING
  F->>H: status: free space, queued FCWs, results sent
  alt free space fell by the frame length
    Note over H: Frame was taken. Continue.
  else free space unchanged
    H->>F: resend the same DATA frame
  end
```

*Figure 7. Exactly-once recovery after a lost acknowledgment. Frequency-word frames are recovered the same way, using
the FPGA's count of queued words and returned results.*

In runs with injected corruption, dropped frames and lost acknowledgments, every lost acknowledgment was resolved
without a duplicate (21/21, 27/27 and 32/32 in three runs), and the correlator output stayed bit-exact `BOARD`.

*Source files for this section: [`host/protocol.py`](../host/protocol.py), [`host/fpga_link.py`](../host/fpga_link.py),
[`rtl/proto_rx.v`](../rtl/proto_rx.v), [`rtl/sample_buf.v`](../rtl/sample_buf.v).*

## 7. Experimental results

### 7.1 Method and data

Verification compares every hardware output with bit-exact Python models of the correlator, the tracking loops as the
host and FPGA execute them, and the detector. In simulation, 185 cocotb, host and model tests check the RTL `SIM`. On
the board, recorded segments are replayed and every returned correlation result and detector frame is compared with the
models, the detector model being fed the FPGA's own correlation results `BOARD`.

This shows that the hardware computes exactly what the model computes. It is not, by itself, a measure of detection
accuracy; detection performance comes from running the fixed-point model over the full recordings (Section 7.4).

The data are three 300-second TEXBAT recordings [2]: a clean static recording, ds2 (a time-push attack with a stronger
counterfeit) and ds3 (a time-push attack with matched power). Attack onsets were estimated from a 1 dB change in
received signal power. Synthetic attacks, with counterfeit peaks offset by 0.25 to 1.5 chips or slowly dragged, were
also injected into the clean recording.

### 7.2 Hardware matches the model `BOARD`

| Test | Scope | Result |
|---|---|---|
| Correlator suite | 10 segments from all three recordings, 4 satellites, 3 and 7 taps; 670 periods, 1,372,161 samples | 9,380 I/Q output values, 0 mismatches |
| Fault injection | 5 runs × 100 periods with corrupted, dropped and unacknowledged frames | all bit-exact, no duplicates |
| Detector, always 7 taps | clean PRN 13, ds2 PRN 7, ds3 PRN 7 | 134/134 windows equal; no alarm on clean data; first alarms at 110.3 s (ds2) and 118.0 s (ds3) |
| Adaptive run | ds3 PRN 6, 54,022 periods, detector driving the taps | 676,308 enabled I/Q output values bit-exact, all 80,000 disabled values read 0; 54,022 tap masks and 54 windows as predicted |

### 7.3 The adaptive controller on the board `BOARD`

The adaptive case was chosen because the model predicted it would exercise most of the controller, and the expected
window-by-window trace was committed before the board run. Figure 8 shows the measured run against that prediction.

![Stage 7 hardware vs model timeline](../plots/stage7/hw_vs_model_timeline.png)

*Figure 8. Adaptive run on the board, TEXBAT ds3 PRN 6. From top: taps used in each window, measured and predicted;
shape and signal-power z-scores from the model (the board reports decisions, not z-scores); the CUSUM states reported by
the FPGA, with model values; alarm flags from the FPGA's detector frames.*

The measured tap sequence after learning (windows 37 to 53) was `7 333333333 7 3 77777`, identical to the prediction.
Windows 37 and 47 are scheduled scans, each followed by a return to three taps. In window 48 the signal-power z-score
exceeded its threshold and the shape z-score passed the suspicion level, so seven taps were used from window 49 and held
while triggers continued. The signal-power alarm followed at 121.0 s and the shape alarm at 122.0 s, against an
estimated onset of about 119 s. Dwell expiry, triggers from suspicion or the CUSUM alone, and the always-three-tap mode
were exercised only in simulation.

Over the windows after learning, the FPGA used 0.664 of the tap operations of an always-seven design, or 34 % fewer,
even though an attack kept seven taps on for the last five windows.

### 7.4 Detection performance `SIM`

Figure 9 and the table below compare the three policies over all attacks, using the fixed-point model.

![Tap cost vs detection](../plots/stage7/taps_vs_detection.png)

*Figure 9. Tap cost against detection, pooled over 41 satellite-attacks (fixed-point model). Tap operations are counted
on held-out clean data.*

| | Always 3 taps | Always 7 taps | Adaptive 3/7 |
|---|---|---|---|
| TEXBAT ds2 and ds3 satellites detected | 21/21 | 21/21 | 21/21 |
| Injected 1.5-chip attack detected; median latency | 2/4; 30 s | 4/4; 2 s | 4/4; 6.5 s |
| False-alarm events, about 1,650 held-out clean windows | 2 | 2 | 2 |
| Clean windows using seven taps | 0 % | 100 % | 19 % |
| Tap operations per sample, clean data | 3.00 | 7.00 | 3.75 |

On the TEXBAT recordings all three policies perform the same, with median latencies of 2 s (ds2) and 5 s (ds3),
largely because the signal-power path detects both attacks quickly. The difference appears with the 1.5-chip attack,
whose counterfeit peak lies outside the E–L span: always-3 misses two of four satellites, while always-7 and adaptive
find all four. Adaptive is slower on this attack because a scan or trigger must first bring in the outer taps. Both
false-alarm events in every mode come from the CUSUM on a single satellite.

*Data and scripts: [`results/stage7/`](../results/stage7/README.md). The records behind every board measurement
are listed in the [handoff's evidence map](technical_handoff.md#10-evidence-map-for-the-technical-report).*

## 8. Engineering trade-offs

### 8.1 Fewer tap operations are not proportionally less power `SIM`

![Simulated switching activity](../plots/stage7/switching_activity.png)

*Figure 10. Simulated bit transitions in the correlator with fixed three- and seven-tap masks. This is RTL switching
activity, not a measurement of FPGA electrical power.*

Simulating the RTL with fixed three- and seven-tap masks and counting every bit transition shows 57 % fewer transitions
in the tap accumulators with three taps. The oscillators, code generator, mixer and sample registers, however, toggle
identically in both modes and dominate the total, so the whole correlator has only 10 % fewer transitions. Weighted by
the adaptive policy's seven-tap share, the estimated reduction is about 8 % on clean data and 2 to 3 % during attacks.
Since most activity sits in the shared front end, sharing the oscillators and code generator across channels may save
more than switching taps does.

### 8.2 Reliability costs throughput `BOARD`

The reliable link reached 17.0 kB/s of samples, 1.65 % of real time; the adaptive run replayed 54 s of signal in
67 minutes. Real-time input would need 2.048 MS/s × 4 bits = 1,024,000 B/s of samples, plus about 16 kB/s of frame
overhead and 12 kB/s of frequency words, or about 10.5 Mbaud on an 8N1 UART with the line never idle. It would also need
a windowed protocol: with one 255-byte frame per 6.0 ms round trip, stop-and-wait cannot exceed about 43 kB/s at any
baud rate. The FPGA itself is not the limit, since the correlator accepts one sample per clock, about 24 times real
time at 50 MHz. That figure is a datapath property, not a demonstrated end-to-end rate.

## 9. Limitations and conclusions

**Limitations.**

- Replay runs at 1.3 to 1.65 % of real time; no signal has been processed in real time.
- One clean recording supplies both calibration and held-out data, and ds2 and ds3 share the same sky. Clean windows are
  strongly correlated, and both false-alarm events come from one satellite, so the false-alarm rate is poorly
  constrained. Latencies are measured from estimated onsets.
- The board cases were chosen with the model's predictions and cover one satellite per scenario. They show that the
  hardware equals the model, not independent detection rates or false-alarm rates.
- Several controller paths, including dwell expiry, were tested only in simulation.
- No FPGA power was measured. The 34 % and 46 % figures count enabled taps, and simulated switching suggests a
  correlator-level reduction nearer 8 %.
- Multipath also distorts the peak, and a carefully aligned attack can keep the distortion small, so peak monitoring is
  one layer of defense, not authentication.
- Timing and resource numbers are single-seed estimates, and the XOR checksum is weak against burst errors.

**Future work.** The most valuable next steps concern evidence rather than features: independent recordings (other
TEXBAT scenarios, multipath-rich and live-sky data) with a separate test set, an electrical power measurement on the
board, and a faster host interface for real-time operation.

**Conclusion.** SpoofGuard is a complete path from recorded GPS signals to a hardware spoofing monitor that reproduced
its bit-exact models exactly on a physical FPGA, including a run in which the hardware chose its own taps and raised
alarms during a TEXBAT attack. In simulation, adaptive switching kept the seven-tap detector's view beyond the
early-late span with 46 % fewer tap operations, although the corresponding reduction in correlator switching activity
is only a few percent. Whether adaptive monitoring is worth its complexity in a real receiver depends on evidence this
project does not yet have, chiefly power measurements and broader data.

**Development note.** SpoofGuard was developed with substantial AI assistance. The author defined the project, its research question and
the main architectural decisions (the host-FPGA split, buffered replay and the comparison of three tap policies),
directed the work stage by stage, and reviewed the design, its verification and the results. Anthropic's Claude wrote
most of the Python and Verilog, ran much of the verification and helped draft the documentation.

**Further reading.** The [technical handoff](technical_handoff.md) contains the module hierarchy, design rationale,
integer equations, frozen thresholds, verification details and a map from every number in this report to its source
file.

## References

1. U.S. Space Force, GPS Directorate. *IS-GPS-200, Navstar GPS Space Segment/Navigation User Segment Interfaces*,
   Revision N. <https://www.gps.gov/technical/icwg/>
2. T. E. Humphreys, J. A. Bhatti, D. P. Shepard and K. D. Wesson. "The Texas Spoofing Test Battery: Toward a Standard
   for Evaluating GPS Signal Authentication Techniques." *Proc. ION GNSS 2012*, Nashville, TN, 2012. Dataset:
   <https://radionavlab.ae.utexas.edu/texbat>
3. M. L. Psiaki and T. E. Humphreys. "GNSS Spoofing and Detection." *Proceedings of the IEEE*, 104(6):1258–1270, 2016.
   doi:[10.1109/JPROC.2016.2526658](https://doi.org/10.1109/JPROC.2016.2526658)
4. K. D. Wesson, D. P. Shepard, J. A. Bhatti and T. E. Humphreys. "An Evaluation of the Vestigial Signal Defense for
   Civil GPS Anti-Spoofing." *Proc. ION GNSS 2011*, Portland, OR, 2011.
5. R. E. Phelts. *Multicorrelator Techniques for Robust Mitigation of Threats to GPS Signal Quality.* Ph.D.
   dissertation, Stanford University, 2001.
6. E. S. Page. "Continuous Inspection Schemes." *Biometrika*, 41(1–2):100–115, 1954.
   doi:[10.1093/biomet/41.1-2.100](https://doi.org/10.1093/biomet/41.1-2.100)
7. E. D. Kaplan and C. J. Hegarty, eds. *Understanding GPS/GNSS: Principles and Applications*, 3rd ed. Artech House,
   2017.
8. Sipeed. *Tang Primer 25K documentation.* <https://wiki.sipeed.com/hardware/en/tang/tang-primer-25k/primer-25k.html>
