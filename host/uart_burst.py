"""Find the largest single write the board's debugger passes through intact (against the
bringup_top echo). Each size is sent as ONE write call, several times, with a fresh seed.

    python host/uart_burst.py --port COM4 --baud 2000000 [--reps 5] [--log fpga/hw_results/burst.jsonl]
"""
import argparse
import json
import random
import time

SIZES = (32, 48, 64, 96, 128, 192, 256, 384, 512, 1024, 2048, 4096)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", required=True)
    ap.add_argument("--baud", type=int, required=True)
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--log")
    a = ap.parse_args()
    import serial
    p = serial.Serial(a.port, a.baud, timeout=0.05)
    for n in SIZES:
        good = 0
        for r in range(a.reps):
            d = random.Random(n * 100 + r).randbytes(n)
            p.reset_input_buffer()
            p.write(d)
            p.flush()
            got, t0 = bytearray(), time.time()
            while time.time() - t0 < n / (a.baud / 10) * 2 + 0.3:
                got += p.read(65536)
            good += bytes(got) == d
            if a.log:
                with open(a.log, "a") as f:
                    f.write(json.dumps(dict(baud=a.baud, size=n, rep=r, ok=bytes(got) == d,
                                            received=len(got))) + "\n")
        print(f"burst {n:5d} B: {good}/{a.reps} intact", flush=True)


if __name__ == "__main__":
    main()
