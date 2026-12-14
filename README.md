# SpoofGuard

GPS spoofing detection, tested on the TEXBAT recordings. Run everything from the repo root.

| Step | Command | What it does |
|---|---|---|
| 1 | `python python/resample.py` | Shrinks the recording to 2.048 MS/s |
| 2 | `python python/acquisition.py` | Finds the satellites, with rough Doppler and code shift |
| 3 | `python python/tracking.py` | Follows every satellite found, 1 ms at a time |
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
