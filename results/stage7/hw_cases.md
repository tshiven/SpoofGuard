# Stage 7 board cases (SIMULATION: predicted, not yet run)

**Implementation-validation cases, not a detection test.** They were selected using the model's own predictions (a segment qualifies only if the model predicts scans, mode switches and alarms inside it), so a board run checks that the hardware reproduces the bit-exact model on a sequence that exercises every adaptive feature. It is not an independent measure of detection rate or of how the detector generalizes.

Adaptive mode, production 1000 ms windows, frozen thresholds, shape + power, p_min 1000. Replay time at the measured 17 kB/s (Stage 4); the Stage 6 rate, 60.9 s per 1000 periods, is given per selected case.

## Candidates (latest qualifying start per satellite, from val-file slices)

| rec | PRN | start s | learning ends s | onset s | first alarm s | cause | margin | windows | replay min | robust shape alarm s (margin, windows) |
|---|---|---|---|---|---|---|---|---|---|---|
| ds2 | 13 | 51 | 88 | 100 | 101 | power | 4.08 | 53 | 53 | 134 (1.38, 86) |
| ds3 | 3 | 71 | 108 | 119 | 121 | power | 9.16 | 53 | 53 | 175 (1.28, 107) |
| ds3 | 6 | 71 | 108 | 119 | 121 | power | 2.62 | 53 | 53 | 122 (1.94, 54) |
| ds3 | 7 | 67 | 104 | 116 | 117 | power | 1.03 | 53 | 53 | 121 (5.54, 57) |
| ds3 | 10 | 67 | 104 | 115 | 117 | power | 1.71 | 53 | 53 | 129 (1.95, 65) |
| ds3 | 16 | 67 | 104 | 115 | 117 | power | 1.74 | 53 | 53 | 150 (1.32, 86) |
| ds3 | 19 | 67 | 104 | 115 | 117 | power | 1.54 | 53 | 53 | 159 (1.34, 95) |
| ds3 | 20 | 72 | 109 | 117 | 122 | cusum | 1.76 | 53 | 53 | 123 (1.47, 54) |
| ds3 | 23 | 67 | 104 | 119 | 121 | power | 6.28 | 57 | 57 | 181 (1.43, 117) |
| ds3 | 30 | 67 | 104 | 115 | 121 | shape | 1.12 | 57 | 57 | 177 (1.25, 113) |
| ds2 | 7 | 57 | 94 | 100 | 112 | power | 3.68 | 58 | 58 | - |
| ds2 | 16 | 57 | 94 | 110 | 112 | power | 7.44 | 58 | 58 | 161 (1.29, 107) |
| ds2 | 23 | 57 | 94 | 110 | 112 | power | 8.15 | 58 | 58 | 183 (1.31, 129) |
| ds2 | 30 | 57 | 94 | 100 | 112 | power | 2.51 | 58 | 58 | 171 (1.31, 117) |
| ds2 | 10 | 55 | 92 | 110 | 111 | cusum | 1.02 | 59 | 59 | 117 (1.36, 65) |
| ds2 | 3 | 55 | 92 | 110 | 112 | power | 7.86 | 60 | 60 | 152 (1.32, 100) |
| ds2 | 19 | 52 | 89 | 110 | 112 | power | 7.3 | 63 | 63 | 172 (1.36, 123) |
| ds2 | 32 | 50 | 87 | 110 | 112 | power | 1.59 | 65 | 65 | 158 (1.27, 111) |
| ds2 | 6 | 36 | 73 | 110 | 112 | power | 4.92 | 79 | 79 | 169 (1.43, 136) |
| ds2 | 20 | 57 | 94 | 110 | 177 | cusum | 1.03 | 123 | 123 | 178 (1.33, 124) |

## Selected cases, exact re-track (what the board must reproduce)

### recommended: ds3 PRN 6, 71 s for 54 s (54 windows, about 55 min of replay at the Stage 6 rate)

- robust shape-path alarm (z-test, 2 windows in a row) in window 50 ending 122.0 s, 1.94 x its limit; shape alarm held to the end: True
- 54022 periods = 54 windows + 2 dumps skipped at 3->7 switches + 20 spare; alarm margin 2.62 x its limit (first alarm: power path)
- learning ends 108.0 s; satellite onset 119 s; first alarm window ends 121.0 s (power); 4 windows after it inside the segment, alarm held in all of them
- screening predicted the alarm at 121.0 s
- taps per window: `777777777777777777777777777777777777773333333337377777`

| w | ends s | phase | taps | why | exceed | suspect | half | CUSUM | shape alarm | power alarm |
|---|---|---|---|---|---|---|---|---|---|---|
| 5 | 77.0 | learn | 7 | learn |  |  |  |  |  |  |
| 36 | 108.0 | learn | 7 | learn |  |  |  |  |  |  |
| 37 | 109.0 | run | 7 | scan |  |  |  |  |  |  |
| 38 | 110.0 | run | 3 | 3 |  |  |  |  |  |  |
| 39 | 111.0 | run | 3 | 3 |  |  |  |  |  |  |
| 40 | 112.0 | run | 3 | 3 |  |  |  |  |  |  |
| 41 | 113.0 | run | 3 | 3 |  |  |  |  |  |  |
| 42 | 114.0 | run | 3 | 3 |  |  |  |  |  |  |
| 43 | 115.0 | run | 3 | 3 |  |  |  |  |  |  |
| 44 | 116.0 | run | 3 | 3 |  |  |  |  |  |  |
| 45 | 117.0 | run | 3 | 3 |  |  |  |  |  |  |
| 46 | 118.0 | run | 3 | 3 |  |  |  |  |  |  |
| 47 | 119.0 | run | 7 | scan |  |  |  |  |  |  |
| 48 | 120.0 | run | 3 | 3 | P | x |  |  |  |  |
| 49 | 121.0 | run | 7 | trigger | SP | x | x |  |  | ALARM |
| 50 | 122.0 | run | 7 | trigger | SP | x | x |  | ALARM | ALARM |
| 51 | 123.0 | run | 7 | trigger | SP | x | x |  | ALARM | ALARM |
| 52 | 124.0 | run | 7 | trigger | SP | x | x |  | ALARM | ALARM |
| 53 | 125.0 | run | 7 | trigger | SP | x | x | x | ALARM | ALARM |

### alternate (power alarm only): ds2 PRN 13, 51 s for 53 s (53 windows, about 54 min of replay at the Stage 6 rate)

- 53022 periods = 53 windows + 2 dumps skipped at 3->7 switches + 20 spare; alarm margin 4.08 x its limit (first alarm: power path)
- learning ends 88.0 s; satellite onset 100 s; first alarm window ends 101.0 s (power); 3 windows after it inside the segment, alarm held in all of them
- screening predicted the alarm at 101.0 s
- taps per window: `77777777777777777777777777777777777777333333333737777`

| w | ends s | phase | taps | why | exceed | suspect | half | CUSUM | shape alarm | power alarm |
|---|---|---|---|---|---|---|---|---|---|---|
| 5 | 57.0 | learn | 7 | learn |  |  |  |  |  |  |
| 36 | 88.0 | learn | 7 | learn |  |  |  |  |  |  |
| 37 | 89.0 | run | 7 | scan |  |  |  |  |  |  |
| 38 | 90.0 | run | 3 | 3 |  |  |  |  |  |  |
| 39 | 91.0 | run | 3 | 3 |  |  |  |  |  |  |
| 40 | 92.0 | run | 3 | 3 |  |  |  |  |  |  |
| 41 | 93.0 | run | 3 | 3 |  |  |  |  |  |  |
| 42 | 94.0 | run | 3 | 3 |  |  |  |  |  |  |
| 43 | 95.0 | run | 3 | 3 |  |  |  |  |  |  |
| 44 | 96.0 | run | 3 | 3 |  |  |  |  |  |  |
| 45 | 97.0 | run | 3 | 3 |  |  |  |  |  |  |
| 46 | 98.0 | run | 3 | 3 |  |  |  |  |  |  |
| 47 | 99.0 | run | 7 | scan |  |  |  |  |  |  |
| 48 | 100.0 | run | 3 | 3 | P | x |  |  |  |  |
| 49 | 101.0 | run | 7 | trigger | P |  |  |  |  | ALARM |
| 50 | 102.0 | run | 7 | trigger | P |  |  |  |  | ALARM |
| 51 | 103.0 | run | 7 | trigger | P |  |  |  |  | ALARM |
| 52 | 104.0 | run | 7 | trigger | P |  |  |  |  | ALARM |
