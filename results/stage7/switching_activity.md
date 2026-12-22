# Correlator switching activity, 3 vs 7 taps (SIMULATED RTL transitions, not power)

Committed RTL (generated on c8a0621; blob ids in the JSON), Icarus zero-delay, 20544 real samples (10 code periods, clean300 PRN 13 from 60 s), fixed 3-tap and fixed 7-tap runs. Bit transitions of registers and named nets; no glitches, routing, clock tree or detector.

| Quantity | What it is | Where |
|---|---|---|
| active tap operations | enabled taps x samples (3 or 7 per sample), chosen by the controller | modes.md (model simulation) |
| simulated transitions | bit toggles in this RTL simulation | the first table below |
| estimated adaptive switching activity | simulated toggles weighted by the model's 7-tap share | the second table below |
| power consumption | not measured or estimated | - |

## Simulated transitions (fixed modes)

| block | 3-tap transitions | 7-tap transitions | 3 / 7 |
|---|---|---|---|
| NCOs + C/A code | 2,306,274 | 2,306,274 | 1.00 |
| acc: dumped sums | 331 | 757 | 0.44 |
| acc: other | 626,417 | 626,421 | 1.00 |
| acc: running sums (14 x 16 bit) | 355,640 | 832,655 | 0.43 |
| carrier mixer | 417,041 | 417,041 | 1.00 |
| channel top / sample regs | 571,356 | 571,786 | 1.00 |
| tap select | 56,542 | 56,542 | 1.00 |
| **total** | **4,333,601** | **4,811,476** | **0.90** |

## Estimated adaptive switching activity (not simulated as such)

Simulated fixed-mode transitions weighted by the adaptive mode's simulated 7-tap share (modes.json, shape + power); 3->7 switch transients ignored.

| data | 7-tap share | correlator transitions vs always-7 | accumulator transitions vs always-7 |
|---|---|---|---|
| clean held-out | 19% | 0.92 | 0.53 |
| ds2 (whole run) | 77% | 0.98 | 0.87 |
| ds3 (whole run) | 73% | 0.97 | 0.85 |
