# FPGA infrastructure (Tang Primer 25K Dock)

Laptop <-> FPGA link, sample buffer, playback engine and board top level around
`correlator_channel.v`. One tracking channel. Status: **verified in simulation and through
synthesis/place-and-route; not yet run on the physical board** (it was not connected).

```
laptop (host/play.py) --UART--> uart_rx -> proto_rx -> sample_buf (BSRAM) -> replay_ctrl -> correlator_channel
                      <--UART-- uart_tx <- proto_tx <------------- one RESULT per code period ----+
```

## Files

| Path | Role |
|---|---|
| `rtl/uart_rx.v`, `uart_tx.v` | 8N1 serial, 2-flop synchronizer, mid-bit sampling, framing-error flag |
| `rtl/proto_rx.v`, `proto_tx.v` | frame parser / framer (checksum, length checks, timeout, sticky errors) |
| `rtl/sample_buf.v` | 32 KiB byte ring buffer in block RAM; commit/abort so bad frames never play |
| `rtl/replay_ctrl.v` | releases samples, 2-deep FCW queue applied at period boundaries, stalls |
| `rtl/spoofguard_core.v` / `spoofguard_top.v` | byte-level core / board top (pins, reset) |
| `rtl/bringup_top.v` | UART echo + button -> 0x55, no correlator (board check) |
| `host/protocol.py`, `fpga_link.py`, `play.py`, `bringup.py`, `fake_fpga.py` | host side |
| `constraints/tangprimer25k.cst`, `fpga/build.py` | pins, build script |

Protocol (frame = `A5 | TYPE | LEN | PAYLOAD | CHK`, CHK = XOR of TYPE..PAYLOAD):
host->FPGA `1 LOAD[prn,taps]`, `2 FCW[code32,carr32]`, `3 CTRL[flags,rate16]` (flags: play, lockstep,
flush, clear-errors), `4 DATA[<=255 B = 510 samples]`, `5 PING`, `6 TAPS[mask]`;
FPGA->host `0x80 ACK` (last type, status, error flags, free buffer bytes, results sent) after every
frame, and `0x82 RESULT` (seq, tap mask, 7 I and 7 Q sums, 16-bit signed) per period. A sample is
`{I[1:0],Q[1:0]}`, two per byte, first in the high nibble. Details are in the file headers.

## The period-boundary signal (`period_next`)

Added to `nco_channel.v` / `correlator_channel.v` (the only shared-RTL change; additive output).

* **Which clock:** `period_next` is high during the clock *before* a rising edge. If `sample_en` is high
  at that edge, that sample is the first sample of a new code period (its chip index wrapped
  1022 -> 0), or the first sample after `load`/reset.
* **Which sample / step:** the NCO step at that edge is the one that must use the new FCW; the
  hw_tracker model integrates a period as `code_total + s*fcw` from its first sample, so step 0 already
  uses the new word. `replay_ctrl` muxes the queue head onto `code_fcw/carr_fcw` while `period_next`
  is high, pops it when `sample_en` fires, and holds it in `act_*` for the rest of the period.
* **Gaps:** it is `carry & epoch` (the code counter is about to wrap) plus a held flag, so it stays
  high through any number of idle clocks until the sample arrives, and a `sample_en` on the very edge
  of the wrap is handled (consecutive samples).
* **One-period feedback delay:** the queue holds two FCWs. The host answers result k with the FCW for
  period k+2; playback stalls at a boundary until its FCW is queued (lockstep). That is
  `delay=1` in `hw_tracker.py`, and it holds however slow the host is.

Tested in `tb/test_core.py`: at every `sample_en` edge the RTL's `period_next` and the FCW seen by the
NCO are compared with an independent `NcoChannel` model (consecutive samples, `rate=3` plus a slow data
feed for irregular gaps, and a host slower than a period), and every result is compared bit for bit
with `HwTracker`. Deleting the held flag from `period_next` makes all three end-to-end tests fail.

## Build and program

```
python fpga/build.py                      # build/spoofguard_top.fs  (yosys -> nextpnr-himbaechel -> gowin_pack)
python fpga/build.py --top bringup_top    # build/bringup_top.fs
openFPGALoader -b tangprimer25k build/bringup_top.fs      # SRAM load (lost at power-off)
```

`tangprimer25k` is a board known to the installed openFPGALoader 1.2.0, but programming has **not**
been tried. Windows may need the WinUSB driver on the debugger's JTAG interface (Zadig); Sipeed's docs
say the debugger's UART function disables JTAG, so program first, then open the COM port. Expect two
COM ports from the BL616 debugger (use the one that is the UART).

Bring-up order: (1) `bringup_top` + `python host/bringup.py --port COMx --button`;
(2) `spoofguard_top` + `python host/play.py --port COMx --file data/clean300_2048k_2bit.bin --prn 23 --from-val data/val_clean300_hw_nopre_prn23.npz`.
Pins are from Sipeed's UART example (clock E2, S1 H11, UART RX B3, TX C3). The **50 MHz** clock is that
example's assumption, not stated by the wiki; if echo garbles, the clock or the divider is the first
suspect (`CLKS_PER_BIT`).

## Results

Simulation (Icarus + cocotb, `python -m pytest tb host`, 34 tests): UART loopback, framing error, glitch,
+-4 % baud, reset; every protocol error and recovery; bit-exact period results against `HwTracker`;
button/echo bring-up; pin-level top with real UART timing. Host: codec, parser resync, closed-loop replay
against `host/fake_fpga.py`. The existing 12 RTL tests still pass.

Synthesis and place-and-route (nextpnr 0.11.1, GW5A-LV25MG121, target 50 MHz, **estimates, no sign-off**):

| | `spoofguard_top` | `bringup_top` |
|---|---|---|
| LUT4 | 2080 / 23040 (9 %) | 187 (<1 %) |
| Flip-flops | 1446 / 23040 (6 %) | 105 |
| ALU (adders) | 530 / 17280 (3 %) | - |
| Block RAM | 16 / 56 (28 %) = the 32 KiB sample buffer | 0 |
| Estimated Fmax | 87.7-94.9 MHz (varies by run); passes 50 MHz | 185 MHz |

The critical path is in `proto_tx` (frame byte mux), not the correlator. One benign nextpnr warning:
a dedicated-routing fallback on the button net.

## Throughput (clearly two different things)

* **Compute capability:** the correlator accepts one sample per clock: 50 MS/s at 50 MHz, about 24x the
  2.048 MS/s of the recordings (`rate=1`). Nothing in simulation or synthesis limits this; it is a
  property of the datapath, not a measurement on the board.
* **Actual UART replay:** a sample is 4 bits, so 8N1 gives `baud/10 * 2` samples/s before the 4 B/259 B
  frame overhead (1.5 %): 115200 baud = 23 kS/s = 1.1 % of real time (one 1 ms period takes about 90 ms
  to send); 2 Mbaud = 400 kS/s = 19.5 % (about 19 % with overhead), as long as the BL616 supports that
  baud (unverified). Real-time input would need about 10 Mbaud. Results are 34 B per ms of signal, which
  the return path carries easily. `host/play.py` prints the achieved rate; the fake board is not a speed
  measurement.

## Limitations / next

* Not run on hardware; board clock, pin directions and programming are from documentation only.
* Fractional code-phase preload is **not** implemented (load starts at phase 0, `preload=False`), so the
  first ~1.5 s of a real track converges more slowly. Deferred by agreement; the model flag is
  `preload=True`.
* Host streaming is stop-and-wait per 255 B frame (simple, correct); fine at 115200, costs efficiency at
  2 Mbaud. ACKs may merge if two commands arrive within one ACK time.
* XOR checksum (1 byte) is weak against burst errors; fine for a point-to-point USB UART.
* `tap_en` is set by LOAD/TAPS; the detector session's `detector_channel` will drive it later.
