"""Host-side driver for the SpoofGuard FPGA: owns the serial port, turns bytes into
ACK/RESULT objects, and sends commands with simple flow control.

The FPGA never talks first; it answers each command frame with one ACK (which carries
the free buffer space, error flags and status) and sends one RESULT per code period.
`link` can be any object with write(bytes), read(n) and in_waiting (pyserial's Serial,
or host/fake_fpga.py's FakeFpga), so the same code runs on hardware and in software.
"""
import time

import protocol as P


class FpgaError(RuntimeError):
    pass


class FpgaLink:
    def __init__(self, link):
        self.link = link
        self.parser = P.Parser()
        self.acks, self.results, self.detects = [], [], []
        self.bytes_out = self.bytes_in = 0

    @classmethod
    def open(cls, port, baud=115200):
        import serial                                   # pyserial
        return cls(serial.Serial(port, baud, timeout=0, write_timeout=5))

    def poll(self):
        """Read whatever has arrived and sort it into acks and results."""
        data = self.link.read(self.link.in_waiting or 0)
        self.bytes_in += len(data)
        for obj in self.parser.feed(data):
            {P.Ack: self.acks, P.Result: self.results, P.Detect: self.detects}[type(obj)].append(obj)

    def write(self, data):
        self.link.write(data)
        self.bytes_out += len(data)

    def command(self, data, timeout=2.0):
        """Send one frame and wait for the ACK it triggers. Raises if the FPGA reports
        an error or does not answer."""
        n = len(self.acks)
        self.write(data)
        end = time.time() + timeout
        while len(self.acks) <= n:
            self.poll()
            if time.time() > end:
                raise FpgaError("no ACK (is the FPGA programmed, baud rate right?)")
            time.sleep(0)
        ack = self.acks[-1]
        if ack.err:
            raise FpgaError(f"FPGA reports errors: {ack.errors}")
        return ack

    def ping(self):
        return self.command(P.ping())

    def stream(self, payload, ack):
        """Send as much of `payload` (packed sample bytes) as the buffer has room for,
        one DATA frame at a time (each ACK says how much room is left). Returns
        (bytes sent, latest ack)."""
        sent = 0
        while sent < len(payload):
            chunk = payload[sent:sent + P.MAX_DATA]
            if ack.free < len(chunk):
                break
            ack = self.command(P.frame(P.DATA, chunk))
            sent += len(chunk)
        return sent, ack
