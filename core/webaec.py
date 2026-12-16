"""WebRTC AEC3 (via livekit's AudioProcessingModule) for arbitrary block sizes at 48 kHz.
Adds one 10 ms frame of latency. near = what came from the phone, ref = what we sent to the phone."""
import numpy as np
from livekit import rtc

F = 480                                             # 10 ms at 48 kHz


class WebAEC:
    def __init__(self, delay_ms=35, ns=False):
        self.apm = rtc.AudioProcessingModule(echo_cancellation=True, noise_suppression=ns,
                                             high_pass_filter=False, auto_gain_control=False)
        self.apm.set_stream_delay_ms(delay_ms)
        self.near = np.zeros(0, np.float32); self.ref = np.zeros(0, np.float32)
        self.out = np.zeros(F, np.float32)          # prime: one frame of latency

    @staticmethod
    def _i16(x):
        return (np.clip(x, -1, 1) * 32767).astype(np.int16)

    def run(self, x, ref):
        self.near = np.concatenate([self.near, x.astype(np.float32)])
        self.ref = np.concatenate([self.ref, ref.astype(np.float32)])
        while len(self.near) >= F and len(self.ref) >= F:
            r = rtc.AudioFrame(self._i16(self.ref[:F]).tobytes(), 48000, 1, F); self.apm.process_reverse_stream(r)
            n = rtc.AudioFrame(self._i16(self.near[:F]).tobytes(), 48000, 1, F); self.apm.process_stream(n)
            y = np.frombuffer(bytes(n.data), np.int16).astype(np.float32) / 32768
            self.out = np.concatenate([self.out, y]); self.near = self.near[F:]; self.ref = self.ref[F:]
        if len(self.out) < len(x):                   # never starve: pad with silence
            self.out = np.concatenate([np.zeros(len(x) - len(self.out), np.float32), self.out])
        y, self.out = self.out[:len(x)], self.out[len(x):]
        return y


class WebAPM:
    """WebRTC noise suppression / auto gain / high-pass, switchable live. Off = passthrough, no latency."""

    def __init__(self):
        self.key = None

    def run(self, x, ns=False, agc=False, hpf=False):
        key = (bool(ns), bool(agc), bool(hpf))
        if not any(key):
            self.key = None; return x
        if key != self.key:
            self.key = key
            self.apm = rtc.AudioProcessingModule(echo_cancellation=False, noise_suppression=key[0],
                                                 auto_gain_control=key[1], high_pass_filter=key[2])
            self.buf = np.zeros(0, np.float32); self.out = np.zeros(F, np.float32)
        self.buf = np.concatenate([self.buf, x.astype(np.float32)])
        while len(self.buf) >= F:
            n = rtc.AudioFrame(WebAEC._i16(self.buf[:F]).tobytes(), 48000, 1, F); self.apm.process_stream(n)
            self.out = np.concatenate([self.out, np.frombuffer(bytes(n.data), np.int16).astype(np.float32) / 32768])
            self.buf = self.buf[F:]
        if len(self.out) < len(x):
            self.out = np.concatenate([np.zeros(len(x) - len(self.out), np.float32), self.out])
        y, self.out = self.out[:len(x)], self.out[len(x):]
        return y
