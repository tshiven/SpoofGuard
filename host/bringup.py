"""Board bring-up test for rtl/bringup_top.v: echo every byte value back and, optionally,
wait for a press of button S1 (the FPGA sends 0x55 by itself).

    python host/bringup.py --port COM5 [--baud 115200] [--button]

Flash the bring-up bitstream first (fpga/README.md). A pass means: the debugger's UART
reaches the FPGA, the FPGA's clock matches the baud divider (434 clocks per bit at 50 MHz
for 115200), and both directions are clean.
"""
import argparse
import sys
import time


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", required=True)
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--button", action="store_true", help="also wait for an S1 press")
    a = ap.parse_args()
    import serial
    port = serial.Serial(a.port, a.baud, timeout=0.2)
    port.reset_input_buffer()

    bad = 0
    t0 = time.time()
    for value in list(range(256)) * 4:                  # every byte value, four times
        port.write(bytes([value]))
        got = port.read(1)
        if got != bytes([value]):
            bad += 1
            if bad <= 5:
                print(f"sent {value:#04x}, got {got.hex() or 'nothing'}")
    secs = time.time() - t0
    print(f"echo: {1024 - bad}/1024 bytes correct ({1024 / secs:.0f} B/s round trip incl. host latency)")

    if a.button:
        port.reset_input_buffer()
        print("press S1 on the board (10 s)...")
        port.timeout = 10
        got = port.read(1)
        print("button:", "0x55 received" if got == b"\x55" else f"got {got.hex() or 'nothing'}")
        bad += got != b"\x55"
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
