"""Does the FPGA's integer datapath see the same signals as the float research code?

Each satellite in each recording is tracked several ways, all starting from the same
acquisition, so every difference is caused by the datapath alone:
    float      tracking.Tracker on the float recording (the research reference)
    float2bit  tracking.Tracker on the 2-bit recording (input quantization only)
    hw         hw_tracker.HwTracker on the 2-bit recording: the FPGA datapath, FCWs
               one period late, start phase preloaded
    hw_d0      as hw, FCWs applied with no delay (isolates the loop delay)
    hw_nopre   as hw, start phase not preloaded (what the RTL does today)
compare_hw.py turns the results into the validation report.

    python python/validate_hw.py clean300 float float2bit hw hw_d0 hw_nopre
    python python/validate_hw.py ds2 float float2bit hw

Output: data/val_<recording>_<mode>_prnNN.npz (same fields as tracking.py's).
"""
import sys
import time as clock
from multiprocessing import Pool

import numpy as np

from hw_tracker import HwTracker, read_2bit_chunks
from resample import FS
from tracking import (ACQUIRE_SECONDS, Tracker, chips_of, find_satellites, read_chunks,
                      refine_doppler)

FILES = {name: (f"data/{name}_2048k_float32.bin", f"data/{name}_2048k_2bit.bin")
         for name in ("clean300", "ds2", "ds3")}
HW_MODES = {"hw": dict(delay=1, preload=True), "hw_d0": dict(delay=0, preload=True),
            "hw_nopre": dict(delay=1, preload=False)}


def run(job):
    name, mode, prn, shift, doppler = job
    float_file, quant_file = FILES[name]
    began = clock.time()
    if mode in HW_MODES:
        tracker = HwTracker(prn, shift, doppler, **HW_MODES[mode])
        for i, q in read_2bit_chunks(quant_file):
            tracker.process(i, q)
    else:
        tracker = Tracker(chips_of(prn), shift, doppler)
        if mode == "float":
            chunks = read_chunks(float_file)
        else:  # the 2-bit values as complex floats
            chunks = (i + 1j * q for i, q in read_2bit_chunks(quant_file))
        for chunk in chunks:
            tracker.process(chunk.astype(np.complex64))
    r = tracker.results()
    np.savez(f"data/val_{name}_{mode}_prn{prn:02d}.npz", prn=prn, start_doppler=doppler,
             start_shift=shift, **r)
    return name, mode, prn, clock.time() - began


def main(name, modes):
    x = np.memmap(FILES[name][0], dtype=np.complex64, mode="r")[:round(ACQUIRE_SECONDS * FS)]
    found, _ = find_satellites(x)
    starts = {prn: (shift, refine_doppler(x, chips_of(prn), shift, coarse))
              for prn, (coarse, shift, _) in found.items()}
    jobs = [(name, mode, prn, *starts[prn]) for mode in modes for prn in starts]
    with Pool() as pool:
        for name_, mode, prn, seconds in pool.imap_unordered(run, jobs):
            print(f"{name_} {mode:9s} PRN {prn:2d}: {seconds:.0f} s", flush=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
