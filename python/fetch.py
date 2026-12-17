"""
SpoofGuard - TEXBAT Data Download and Preprocessing

Downloads large TEXBAT GPS recordings in manageable 10-second
chunks (1 GB each) to minimize local storage requirements.

Processing pipeline:
1. Download raw 16-bit I/Q samples using HTTP range requests.
2. Resample from 25 MS/s to 2.048 MS/s using a streaming filter.
3. Generate two versions of the processed signal:
   - Float32: software analysis, acquisition and tracking.
   - 2-bit quantized: resource-efficient FPGA processing.
4. Save processing progress and filter state to support
   recovery from interruptions.
5. Delete raw chunks after successful processing.

The streaming resampler preserves filter continuity across
chunks, avoiding discontinuities at chunk boundaries.

Usage:
    python python/fetch.py ds2 300

Output:
    data/ds2_2048k_float32.bin
    data/ds2_2048k_2bit.bin
"""
import os
import subprocess
import sys
import time

import numpy as np

from resample import Resampler, design_filter, quantize_2bit

URL = "https://rnl-data.ae.utexas.edu/datastore/texbat/{}.bin"
# Windows doesn't know the root certificate this server uses. Git's list does.
CA_FILE = "C:/Program Files/Git/ucrt64/etc/ssl/certs/ca-bundle.crt"
CURL = "C:/Windows/System32/curl.exe"
PIECE_SECONDS = 10
PIECE_BYTES = PIECE_SECONDS * 25_000_000 * 4


def download(url, start, path, size=PIECE_BYTES):
    """Fetch bytes start..start+size into path, adding to what is already there."""
    failures = 0
    while (have := os.path.getsize(path) if os.path.exists(path) else 0) < size:
        with open(path, "ab") as f:
            # give up on a stalled connection after 60 s; the loop then resumes it
            run = subprocess.run(
                [CURL, "-sS", "--fail", "--cacert", CA_FILE, "--connect-timeout", "30",
                 "--speed-limit", "10000", "--speed-time", "60",
                 "-r", f"{start + have}-{start + size - 1}", url], stdout=f)
        got = os.path.getsize(path) - have
        failures = 0 if got else failures + 1
        if failures >= 20:
            raise SystemExit(f"curl keeps failing (code {run.returncode}); run again to resume")
        if run.returncode:
            time.sleep(min(60, 5 * (failures + 1)))
    if os.path.getsize(path) != size:
        os.remove(path)
        raise SystemExit("got more data than asked for; piece removed, run again")


def save_state(path, **state):
    np.savez(path + ".tmp.npz", **state)
    os.replace(path + ".tmp.npz", path)  # all or nothing


def main(name, seconds):
    pieces = round(seconds / PIECE_SECONDS)
    outputs = [f"data/{name}_2048k_float32.bin", f"data/{name}_2048k_2bit.bin"]
    state_file = f"data/{name}_progress.npz"
    done, written, sigma, tail = 0, 0, None, None
    if os.path.exists(state_file):
        with np.load(state_file) as s:
            done, written = int(s["done"]), int(s["written"])
            sigma, tail = float(s["sigma"]), s["tail"]
            if s["finished"]:
                print(f"{name}: already finished, {done * PIECE_SECONDS} s")
                return
    stream = Resampler(design_filter(), tail)
    files = [open(path, "r+b" if os.path.exists(path) else "w+b") for path in outputs]

    def write(y):
        nonlocal written, sigma
        iq = y.view(np.float32)
        if sigma is None:
            sigma = float(iq[:409_600].std())  # first 0.1 s, as in resample.py
        iq.tofile(files[0])
        quantize_2bit(iq, sigma).tofile(files[1])
        written += len(y)

    # drop anything written after the last saved state
    for f, bytes_per_sample in zip(files, (8, 2)):
        f.truncate(written * bytes_per_sample)
        f.seek(0, os.SEEK_END)
    for index in range(pieces):
        raw_file = f"data/{name}_raw_{index:03d}.part"
        if index >= done:
            began = time.time()
            download(URL.format(name), index * PIECE_BYTES, raw_file)
            write(stream.feed(np.fromfile(raw_file, dtype="<i2")))
            if index == pieces - 1:
                write(stream.finish())
            for f in files:
                f.flush()
                os.fsync(f.fileno())
            save_state(state_file, done=index + 1, written=written, sigma=sigma,
                       tail=stream.tail, finished=index == pieces - 1)
            print(f"{time.strftime('%H:%M:%S')} {name}: {(index + 1) * PIECE_SECONDS} of "
                  f"{seconds:.0f} s, {time.time() - began:.0f} s for this piece", flush=True)
        if os.path.exists(raw_file):
            os.remove(raw_file)
    for f in files:
        f.close()


if __name__ == "__main__":
    main(sys.argv[1], float(sys.argv[2]))
