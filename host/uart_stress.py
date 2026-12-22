"""UART stress test against rtl/bringup_top.v (which echoes every byte). Seeded random bytes
are written as one continuous stream while a reader thread collects the echo, so both
directions run at full speed at once. Afterwards the two streams are aligned, so a lost
byte counts as one lost byte (not as every later byte being wrong).

    python host/uart_stress.py --port COM4 --baud 2000000 --cpb 25 --runs 5 --seconds 10 \
        [--chunk 64 --pace 0.9] --log fpga/hw_results/uart.jsonl

The board's debugger (BL616) does not hold the PC back when its buffer is full: a burst
much larger than its buffer loses its middle. --chunk/--pace limit how fast the host writes.

Reported per run: bytes sent, received, mismatched (wrong value), lost (missing), extra
(received but never sent), and the sustained echo throughput (received bytes / time).
Note: bringup_top holds one byte, so if the FPGA's actual baud (50 MHz / cpb) is slower
than the host's, a back-to-back stream must eventually drop bytes. That limit belongs to
this echo test design, not to the UART receiver.
"""
import argparse
import json
import random
import sys
import threading
import time

WIN = 16          # bytes that must match to count as back in sync (random data: unique)


def align(sent, recv):
    """Walk both streams; on a mismatch, resync by finding the next WIN received bytes
    further on in what was sent (bytes lost) or vice versa (bytes extra)."""
    i = j = mism = lost = extra = 0
    n, m = len(sent), len(recv)
    while i < n and j < m:
        if sent[i] == recv[j]:
            i += 1; j += 1
            continue
        a = sent.find(recv[j:j + WIN], i + 1) if j + WIN <= m else -1
        b = recv.find(sent[i:i + WIN], j + 1) if i + WIN <= n else -1
        if a >= 0 and (b < 0 or a - i <= b - j):
            lost += a - i; i = a
        elif b >= 0:
            extra += b - j; j = b
        else:
            mism += 1; i += 1; j += 1
    return mism, lost + (n - i), extra + (m - j)


def one_run(port, nbytes, seed, chunk=4096, rate=0.0, flush_each=False):
    data = random.Random(seed).randbytes(nbytes)
    got = bytearray()
    done = threading.Event()
    t = {}

    def reader():
        idle = None
        while True:
            chunk = port.read(max(4096, port.in_waiting))
            if chunk:
                t.setdefault("first_rx", time.perf_counter())
                t["last_rx"] = time.perf_counter()
                got.extend(chunk)
                idle = None
                if len(got) >= nbytes:
                    break
            elif done.is_set():
                idle = idle or time.perf_counter()
                if time.perf_counter() - idle > 2.0:
                    break

    port.reset_input_buffer()
    th = threading.Thread(target=reader)
    th.start()
    t["start"] = time.perf_counter()
    for k in range(0, nbytes, chunk):
        port.write(data[k:k + chunk])
        if flush_each:                             # wait until the driver has handed it over
            port.flush()
        if rate:                                   # pace: never get ahead of `rate` B/s
            due = t["start"] + (k + chunk) / rate
            if due - time.perf_counter() > 0.003:  # Windows sleep is coarse: sleep, then spin
                time.sleep(due - time.perf_counter() - 0.002)
            while time.perf_counter() < due:
                time.sleep(0)                      # yield, so the reader thread keeps up
    port.flush()
    t["tx_done"] = time.perf_counter()
    done.set()
    th.join()
    mism, lost, extra = align(data, bytes(got))
    span = t.get("last_rx", t["tx_done"]) - t["start"]
    return dict(seed=seed, sent=nbytes, received=len(got), mismatched=mism, lost=lost,
                extra=extra, seconds=round(span, 3),
                tx_Bps=round(nbytes / (t["tx_done"] - t["start"])),
                echo_Bps=round(len(got) / span) if span > 0 else 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", required=True)
    ap.add_argument("--baud", type=int, required=True)
    ap.add_argument("--cpb", type=int, required=True, help="CLKS_PER_BIT the bitstream was built with")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--seconds", type=float, default=10, help="target length of each run")
    ap.add_argument("--chunk", type=int, default=4096, help="bytes per write call")
    ap.add_argument("--pace", type=float, default=0.0,
                    help="limit writes to this fraction of baud/10 B/s (0 = as fast as possible)")
    ap.add_argument("--flush-each", action="store_true", help="flush after every write")
    ap.add_argument("--log", help="append one JSON line per run")
    a = ap.parse_args()
    import serial
    port = serial.Serial(a.port, a.baud, timeout=0.05, write_timeout=30)
    try:
        port.set_buffer_size(rx_size=1 << 20, tx_size=1 << 16)
    except Exception:
        pass
    nbytes = int(a.baud / 10 * a.seconds)
    fpga_baud = 50e6 / a.cpb
    print(f"baud {a.baud}, FPGA cpb {a.cpb} -> {fpga_baud:.0f} baud ({(fpga_baud / a.baud - 1) * 100:+.2f} %), "
          f"{nbytes} B per run, ideal {a.baud / 10:.0f} B/s each way")
    bad = 0
    for r in range(a.runs):
        res = one_run(port, nbytes, seed=1000 * a.baud + r, chunk=a.chunk, rate=a.pace * a.baud / 10,
                      flush_each=a.flush_each)
        res.update(baud=a.baud, cpb=a.cpb, run=r, chunk=a.chunk, pace=a.pace, flush_each=a.flush_each,
                   time=time.strftime("%Y-%m-%d %H:%M:%S"))
        ok = res["received"] == nbytes and not (res["mismatched"] or res["lost"] or res["extra"])
        bad += not ok
        print(f"run {r}: sent {res['sent']} recv {res['received']} mism {res['mismatched']} "
              f"lost {res['lost']} extra {res['extra']} | {res['echo_Bps']} B/s echo "
              f"({res['echo_Bps'] / (a.baud / 10) * 100:.1f} % of ideal) {'OK' if ok else 'FAIL'}", flush=True)
        if a.log:
            with open(a.log, "a") as f:
                f.write(json.dumps(res) + "\n")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
