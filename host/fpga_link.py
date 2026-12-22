"""Host-side driver for the SpoofGuard FPGA: owns the serial port, turns bytes into
ACK/RESULT/DETECT objects, and sends commands so that a lost or corrupted byte in
either direction can never duplicate or drop samples or FCWs.

The FPGA never talks first; it answers each command frame with one ACK (free buffer
space, sticky error flags, status, results sent) and sends one RESULT per code period.
`link` can be any object with write(bytes), read(n) and in_waiting (pyserial's Serial,
or host/fake_fpga.py's FakeFpga), so the same code runs on hardware and in software.

Two board facts shape this file (fpga/HW_LOG.md, Stage 3):
* The board's USB debugger holds only ~64 bytes and never makes the PC wait, so every
  write is cut into `chunk`-byte pieces sent no faster than `rate` bytes/s.
* Bytes can still be lost now and then. A bad frame is rejected by the FPGA (DATA is
  rolled back), but a good frame whose ACK is lost looks like a failure. So nothing is
  resent on the ACK alone: after any failure the host asks for the FPGA's state (PING)
  and decides from it whether the frame took effect:
    DATA  free space dropped by exactly its length -> taken; unchanged -> resend.
          Only valid while the FPGA consumes nothing ("quiet": not playing, or stalled at
          a period boundary with no FCW queued), which the host checks first.
    FCW   queued FCWs + results sent went up by exactly one -> taken; unchanged -> resend.
  Any other state raises FpgaError: the host refuses to guess.
"""
import random
import time

import protocol as P


class FpgaError(RuntimeError):
    pass


IDEMPOTENT = {P.PING, P.LOAD, P.CTRL, P.TAPS, P.DETCFG, P.LOCK}


class FpgaLink:
    def __init__(self, link, chunk=0, rate=0.0, ack_timeout=0.25, frame_timeout=0.1,
                 retries=4, inject=None, seed=0):
        self.link, self.chunk, self.rate = link, chunk, rate
        self.ack_timeout, self.frame_timeout, self.retries = ack_timeout, frame_timeout, retries
        self.parser = P.Parser()
        self.acks, self.results, self.detects = [], [], []
        self.detect_at = []         # results received before each DETECT (stream order)
        self.bytes_out = self.bytes_in = 0
        self.ctrl_state = dict(play=False, lockstep=True, rate=1)
        self.last = None            # latest ACK, and whether the FPGA was quiet when it was sent
        self.quiet = False
        # fault injection for testing: probabilities per frame (corrupt a byte, drop a byte,
        # throw away the ACK of a frame the FPGA accepted)
        self.inject = {"corrupt": 0.0, "drop": 0.0, "lose_ack": 0.0, **(inject or {})}
        self.rng = random.Random(seed)
        self._lose_next_ack = False
        self.stats = dict(frames=0, retries=0, taken_without_ack=0, injected_corrupt=0,
                          injected_drop=0, injected_lost_ack=0, lost_acks=0)

    @classmethod
    def open(cls, port, baud=2_000_000, chunk=32, rate=40_000, **kw):
        import serial                                   # pyserial
        return cls(serial.Serial(port, baud, timeout=0, write_timeout=5), chunk=chunk, rate=rate, **kw)

    # ---- bytes
    def poll(self):
        """Read whatever has arrived and sort it into acks, results and detects."""
        data = self.link.read(self.link.in_waiting or 0)
        self.bytes_in += len(data)
        for obj in self.parser.feed(data):
            if isinstance(obj, P.Ack) and self._lose_next_ack:
                self._lose_next_ack = False             # injected: pretend it never came
                self.stats["injected_lost_ack"] += 1
                continue
            if isinstance(obj, P.Detect):
                self.detect_at.append(len(self.results))
            {P.Ack: self.acks, P.Result: self.results, P.Detect: self.detects}[type(obj)].append(obj)

    def write(self, data):
        """Send bytes in paced pieces (the debugger cannot hold more than ~64)."""
        if not self.chunk:
            self.link.write(data)
        else:
            t0 = time.perf_counter()
            for k in range(0, len(data), self.chunk):
                self.link.write(data[k:k + self.chunk])
                if self.rate:
                    due = t0 + (k + self.chunk) / self.rate
                    while time.perf_counter() < due:
                        time.sleep(0)
        self.bytes_out += len(data)

    def _send(self, frame):
        f, r, inj = bytearray(frame), self.rng.random, self.inject
        if r() < inj["corrupt"]:
            f[self.rng.randrange(1, len(f))] ^= 1 << self.rng.randrange(8)
            self.stats["injected_corrupt"] += 1
        elif r() < inj["drop"]:
            del f[self.rng.randrange(1, len(f))]
            self.stats["injected_drop"] += 1
        elif r() < inj["lose_ack"]:
            self._lose_next_ack = True
        self.stats["frames"] += 1
        self.write(bytes(f))

    def _await_ack(self, n, timeout):
        end = time.time() + timeout
        while len(self.acks) <= n:
            self.poll()
            if time.time() > end:
                return None
            time.sleep(0)
        return self.acks[-1]

    def _note(self, ack):
        self.last = ack
        self.quiet = (not ack.playing) or (ack.stalled and ack.fcw_queued == 0)

    # ---- recovery
    def _settle(self):
        """Let any half-received frame time out in the FPGA, then drop stale input."""
        time.sleep(self.frame_timeout + 0.05)
        self.poll()
        self._lose_next_ack = False

    def state(self, want_quiet=False, wait=0.5):
        """PING until it is answered (and, if asked, until the FPGA is quiet); clears errors."""
        end = time.time() + wait
        for _ in range(self.retries + 1):
            n = len(self.acks)
            self.write(P.ping())
            ack = self._await_ack(n, self.ack_timeout)
            if ack is None or ack.last_type != P.PING:
                self.stats["lost_acks"] += 1
                self._settle()
                continue
            if ack.err:
                self._clear_errors()
                continue
            self._note(ack)
            if want_quiet and not self.quiet:
                if time.time() > end:
                    raise FpgaError(f"FPGA does not go quiet (status {ack.status:#04x})")
                time.sleep(0.002)
                continue
            return ack
        raise FpgaError("no answer to PING (is the FPGA programmed, baud rate right?)")

    def _clear_errors(self):
        n = len(self.acks)
        self.write(P.ctrl(flush=False, clr_err=True, **self.ctrl_state))
        self._await_ack(n, self.ack_timeout)

    # ---- commands
    def command(self, frame, timeout=None):
        """Send an idempotent command (PING, LOAD, CTRL, TAPS, DETCFG, LOCK) until it is
        acknowledged cleanly. Repeating one of these leaves the same state."""
        ftype = frame[1]
        assert ftype in IDEMPOTENT, "DATA and FCW must go through data() and fcw()"
        for attempt in range(self.retries + 1):
            n = len(self.acks)
            self._send(frame)
            ack = self._await_ack(n, timeout or self.ack_timeout)
            if ack is not None and not ack.err and ack.last_type == ftype:
                self._note(ack)
                if ftype == P.CTRL or ftype == P.LOAD:
                    self.quiet = self.quiet and not ack.playing
                return ack
            self.stats["retries"] += attempt < self.retries
            self._settle()
            self._clear_errors()
        raise FpgaError(f"command {ftype} failed {self.retries + 1} times")

    def ping(self):
        return self.command(P.ping())

    def ctrl(self, play=None, lockstep=None, rate=None, flush=False, clr_err=False):
        for k, v in (("play", play), ("lockstep", lockstep), ("rate", rate)):
            if v is not None:
                self.ctrl_state[k] = v
        return self.command(P.ctrl(flush=flush, clr_err=clr_err, **self.ctrl_state))

    def data(self, payload):
        """Send one DATA frame exactly once (see the module notes)."""
        base = self.last if self.quiet else self.state(want_quiet=True)
        if base.free < len(payload):
            raise FpgaError(f"no room: {base.free} free, {len(payload)} to send")
        frame = P.frame(P.DATA, payload)
        for attempt in range(self.retries + 1):
            n = len(self.acks)
            self._send(frame)
            ack = self._await_ack(n, self.ack_timeout)
            if ack is not None and not ack.err and ack.last_type == P.DATA:
                if ack.free != base.free - len(payload):
                    raise FpgaError(f"DATA ACK free {ack.free}, expected {base.free - len(payload)}")
                self._note(ack)
                return ack
            self._settle()
            now = self.state(want_quiet=True)
            if now.free == base.free - len(payload):            # it was taken; only the ACK was lost
                self.stats["taken_without_ack"] += 1
                return now
            if now.free != base.free:
                raise FpgaError(f"DATA outcome unknown: free {base.free} -> {now.free}")
            self.stats["retries"] += 1
        raise FpgaError(f"DATA failed {self.retries + 1} times")

    def fcw(self, code_fcw, carr_fcw):
        """Send one FCW exactly once (see the module notes)."""
        base = self.last if self.quiet else self.state(want_quiet=True)
        count = lambda a: (a.fcw_queued + a.results_sent) % 256  # noqa: E731
        frame = P.fcw(code_fcw, carr_fcw)
        for attempt in range(self.retries + 1):
            n = len(self.acks)
            self._send(frame)
            ack = self._await_ack(n, self.ack_timeout)
            if ack is not None and not ack.err and ack.last_type == P.FCW:
                self._note(ack)
                self.quiet = self.quiet and not ack.playing      # it may start a period now
                return ack
            self._settle()
            now = self.state(want_quiet=True)
            if count(now) == (count(base) + 1) % 256:
                self.stats["taken_without_ack"] += 1
                return now
            if count(now) != count(base):
                raise FpgaError(f"FCW outcome unknown: queued+results {count(base)} -> {count(now)}")
            self.stats["retries"] += 1
        raise FpgaError(f"FCW failed {self.retries + 1} times")

    def stream(self, payload, ack=None):
        """Send as much of `payload` as the buffer has room for, MAX_DATA bytes per frame.
        Returns (bytes sent, latest ack)."""
        sent, ack = 0, ack or self.last
        while sent < len(payload):
            piece = payload[sent:sent + P.MAX_DATA]
            if (self.last.free if self.quiet else self.state(want_quiet=True).free) < len(piece):
                break
            ack = self.data(piece)
            sent += len(piece)
        return sent, ack
