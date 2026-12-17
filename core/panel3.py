#!/usr/bin/env python3
"""Live call audio panel v3 (sounddevice + numpy).

Routes:
  phone : phone line in (Gold Touch)  -> headphones (HyperX)
  mic   : headset mic (HyperX)        -> phone line out (Gold Touch)
Filters/EQ are one linear-phase FIR per route rebuilt on change (vectorised).
Settings persist in settings.json next to this file.
Web UI: http://127.0.0.1:8766   run: ./venv/bin/python panel3.py
"""
import json, shutil, math, os, sys, threading, urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import ctypes, time, subprocess, collections, queue, wave
import numpy as np
import sounddevice as sd
from webaec import WebAEC, WebAPM
from resamp import Up, Down
import intro
try:
    import warnings; warnings.filterwarnings("ignore")
    from pyrnnoise import rnnoise as _rn
    RN_LIB = _rn.lib
except Exception:
    RN_LIB = None

SR = 48000
PORT = 8766
HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(HERE, "settings.json")

NEUTRAL = {
    "p_gain": 10.0, "p_low": 250, "p_high": 8100, "p_eq_low": 0, "p_eq_mid": 0, "p_eq_high": 0,
    "p_hum": 1, "p_ss_on": 0, "p_ss": 100, "p_ssfloor": -20, "p_gon": 0, "p_gth": -50, "p_gdep": -40, "p_nrmode": 0, "p_rnmix": 100, "p_dfn": 100, "p_nr": 0, "p_gate": -60, "p_aec": 1, "p_aec_str": 5, "p_wns": 0, "p_wagc": 0, "p_whp": 0, "p_ex_on": 0, "p_ex": 0, "p_pres": 0, "p_comp": 0, "p_lim": 1, "p_bal": 0, "p_mute": 0,
    "m_vol": 15, "m_pre": 1.0, "m_low": 0, "m_high": 8100, "m_hum": 0, "m_ss_on": 0, "m_ss": 100, "m_ssfloor": -20, "m_gon": 0, "m_gth": -50, "m_gdep": -40, "m_nrmode": 0, "m_rnmix": 100, "m_dfn": 100, "m_nr": 0, "m_gate": -60,
    "m_comp": 0, "m_mute": 0, "m_side": 0, "m_wns": 0, "m_wagc": 0, "m_whp": 0,
    "bs": 64, "sim_on": 0, "sim_file": "call4.wav", "sim_line": 0, "sim_noise": -60,
    "xl_on": 0, "xl_vol": -6, "me_fem": 0, "peer_fem": 0, "xl_b_on": 0, "xl_back": 1, "xl_intro": 1, "mode": 0, "dev_meet_in": "MacBook Air Microphone", "dev_meet_out": "MacBook Air Speakers", "meet_vol": 80,
    "dev_phone_in": "USB PnP Sound Device", "dev_phone_out": "HyperX Cloud III S Wireless",
    "dev_mic_in": "HyperX Cloud III S Wireless", "dev_mic_out": "USB PnP Sound Device",
}
LIMITS = {
    "p_gain": (0, 20), "p_low": (0, 300), "p_high": (2000, 8100), "p_eq_low": (-12, 12),
    "p_eq_mid": (-12, 12), "p_eq_high": (-12, 12), "p_hum": (0, 1), "p_ss_on": (0, 1), "p_ss": (0, 200), "p_ssfloor": (-40, 0), "p_gon": (0, 1), "p_gth": (-80, -20), "p_gdep": (-60, 0), "p_nrmode": (0, 3), "p_rnmix": (0, 100), "p_dfn": (6, 100), "p_nr": (0, 100), "p_gate": (-80, -30),
    "p_aec": (0, 1), "p_aec_str": (1, 10), "p_wns": (0, 1), "p_wagc": (0, 1), "p_whp": (0, 1), "m_wns": (0, 1), "m_wagc": (0, 1), "m_whp": (0, 1), "p_ex_on": (0, 1), "p_ex": (0, 100), "p_pres": (0, 6), "p_comp": (0, 100), "p_lim": (0, 1), "p_bal": (-100, 100), "p_mute": (0, 1),
    "m_vol": (0, 50), "m_pre": (1, 10), "m_low": (0, 300), "m_high": (2000, 8100), "m_hum": (0, 1), "m_ss_on": (0, 1), "m_ss": (0, 200), "m_ssfloor": (-40, 0), "m_gon": (0, 1), "m_gth": (-80, -20), "m_gdep": (-60, 0), "m_nrmode": (0, 3), "m_rnmix": (0, 100), "m_dfn": (6, 100), "m_nr": (0, 100),
    "m_gate": (-80, -30), "m_comp": (0, 100), "m_mute": (0, 1), "m_side": (0, 100),
    "bs": (64, 2048), "sim_on": (0, 1), "sim_line": (0, 1), "sim_noise": (-90, -30),
    "xl_on": (0, 1), "xl_vol": (-30, 6), "me_fem": (0, 1), "peer_fem": (0, 1), "xl_b_on": (0, 1), "xl_back": (0, 1), "xl_intro": (0, 1), "mode": (0, 1), "meet_vol": (0, 100),
}
RESTART_KEYS = {"bs", "dev_phone_in", "dev_phone_out", "dev_mic_in", "dev_mic_out"}

state = dict(NEUTRAL)
try:
    with open(SETTINGS) as f:
        state.update({k: v for k, v in json.load(f).items() if k in NEUTRAL})
except Exception:
    pass

# Features removed from the panel 15.12 (Igor: «убрать всё неиспользуемое»): always off, whatever a preset says.
FORCED = {"p_nrmode": 0, "m_nrmode": 0, "p_hum": 0, "m_hum": 0, "p_low": 0, "m_low": 0, "p_high": 8100, "m_high": 8100,
          "p_ss_on": 0, "m_ss_on": 0, "p_gon": 0, "m_gon": 0, "p_ex_on": 0, "p_pres": 0, "p_eq_low": 0, "p_eq_mid": 0,
          "p_eq_high": 0, "p_comp": 0, "m_comp": 0, "sim_on": 0}
state.update(FORCED)


def save():
    if any(state.get(k) != v for k, v in FORCED.items()):
        state.update(FORCED)
        try: eng.pc.rebuild(); eng.mc.rebuild()
        except Exception: pass
    try:
        with open(SETTINGS, "w") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def db(x):
    return 20 * math.log10(x) if x > 1e-6 else -120.0


def find(name, kind):
    for i, d in enumerate(sd.query_devices()):
        if d["name"] == name and d[f"max_{kind}_channels"] > 0:
            return i
    for i, d in enumerate(sd.query_devices()):
        if name.split()[0] in d["name"] and d[f"max_{kind}_channels"] > 0:
            return i
    raise RuntimeError(f"нет устройства: {name} ({kind})")


def design_fir(low, high, eq=(0, 0, 0), n=512):
    """Linear-phase FIR from a target magnitude. None if neutral (bypass)."""
    if low <= 0 and high > 8000 and not any(eq):
        return None
    f = np.fft.rfftfreq(n, 1 / SR); f[0] = 1.0
    h = np.ones_like(f)
    if low > 0:
        h *= 1 / np.sqrt(1 + (low / f) ** 4)
    if high <= 8000:
        h *= 1 / np.sqrt(1 + (f / high) ** 4)
    gl, gm, gh = eq
    g_db = (gl / (1 + (f / 250) ** 4) + gm * np.exp(-np.log2(f / 1000) ** 2 / 2)
            + gh / (1 + (4000 / f) ** 4))
    h *= 10 ** (g_db / 20)
    ir = np.roll(np.fft.irfft(h, n), n // 2)[:n - 1] * np.hanning(n - 1)
    return ir.astype(np.float32)


FADE = 240  # 5 ms


class Ring:
    """Ring buffer held near a target fill. Clock drift is absorbed by stretching
    a block by +/-1 sample (smooth resample); underruns fade out/in, never hard-cut."""
    def __init__(self):
        self.buf = np.zeros(SR, dtype=np.float32); self.fill = 0
        self.lock = threading.Lock(); self.target = 512
        self.underruns = self.overflows = self.adjusts = 0; self.fadein = False

    def push(self, x):
        n = len(x)
        with self.lock:
            if self.fill + n > len(self.buf):
                self.overflows += 1; self.fill = 0
            self.buf[self.fill:self.fill + n] = x; self.fill += n

    def take(self, n):
        t = self.target
        with self.lock:
            if self.fill > t + 8 * n:                       # big backlog: jump to target
                self.overflows += 1
                self.buf[:t] = self.buf[self.fill - t:self.fill]; self.fill = t
            want = n + (1 if self.fill > t + n // 2 else -1 if self.fill < t - n // 2 else 0)
            if self.fill < want:                            # underrun: fade out what we have
                self.underruns += 1
                x = np.zeros(n, dtype=np.float32); k = min(self.fill, n)
                x[:k] = self.buf[:k]; self.fill = 0
                f = min(k, FADE)
                if f:
                    x[k - f:k] *= np.linspace(1, 0, f, dtype=np.float32)
                self.fadein = True
                return x
            x = self.buf[:want].copy()
            self.buf[:self.fill - want] = self.buf[want:self.fill]; self.fill -= want
        if want != n:
            self.adjusts += 1
            x = np.interp(np.linspace(0, want - 1, n), np.arange(want), x).astype(np.float32)
        if self.fadein:
            f = min(n, FADE); x[:f] *= np.linspace(0, 1, f, dtype=np.float32); self.fadein = False
        return x


class RN:
    """RNNoise on 480-sample frames with a FIFO; adds 10 ms latency."""
    F = 480
    DELAY = 1440  # measured: FIFO pre-roll 480 + RNNoise internal 960 samples = 30 ms

    def __init__(self):
        self.st = RN_LIB.rnnoise_create(None) if RN_LIB else None
        self.inq = np.zeros(0, dtype=np.float32)
        self.outq = np.zeros(self.F, dtype=np.float32)   # 10 ms pre-roll
        self.buf = np.zeros(self.F, dtype=np.float32)
        self.cost = 0.0  # seconds of CPU per second of audio (smoothed)

    def run(self, x):
        if self.st is None:
            return x
        t0 = time.perf_counter()
        self.inq = np.concatenate([self.inq, x])
        outs = [self.outq]
        while len(self.inq) >= self.F:
            self.buf[:] = self.inq[:self.F] * 32767.0
            ptr = self.buf.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
            RN_LIB.rnnoise_process_frame(ctypes.c_void_p(self.st), ptr, ptr)
            outs.append(self.buf / 32767.0); self.inq = self.inq[self.F:]
        q = np.concatenate(outs)
        y, self.outq = q[:len(x)].astype(np.float32), q[len(x):]
        dt = time.perf_counter() - t0
        self.cost = self.cost * 0.98 + 0.02 * dt / (len(x) / SR)
        return y


DFN_PY = os.path.expanduser("~/Dev/hebrew-live-models/tools/dfn-venv/bin/python")
DFN_MODEL = os.path.expanduser("~/Dev/hebrew-live-models/denoise/DeepFilterNet3")


class DFN:
    """DeepFilterNet3 in a worker process (dfn_worker.py). Wet delay = PRE + L samples."""
    HOP, L = 1920, 960
    PRE = 2 * 1920
    DELAY = PRE + L          # 4800 samples = 100 ms (measured worker shift L = 960)

    def __init__(self, pre):
        self.pre = pre; self.lock = threading.Lock()
        self.inq = collections.deque(); self.inn = 0
        self.outq = np.zeros(self.PRE, dtype=np.float32)
        self.underruns = 0; self.ok = False; self.cost = 0.0
        self.cv = threading.Condition(self.lock)
        env = dict(os.environ, DFN_MODEL=DFN_MODEL)
        self.p = subprocess.Popen([DFN_PY, os.path.join(HERE, "dfn_worker.py")], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=open(os.path.join(HERE, "dfn_worker.log"), "w"), env=env)
        threading.Thread(target=self.writer, daemon=True).start()
        threading.Thread(target=self.reader, daemon=True).start()

    def writer(self):
        while self.p.poll() is None:
            with self.cv:
                while self.inn < self.HOP:
                    self.cv.wait(0.5)
                buf = np.concatenate(list(self.inq)); self.inq.clear()
                chunk, rest = buf[:self.HOP], buf[self.HOP:]
                if len(rest): self.inq.append(rest)
                self.inn = len(rest)
            try:
                self.p.stdin.write(np.float32(state[self.pre + "dfn"]).tobytes() + chunk.astype(np.float32).tobytes())
                self.p.stdin.flush(); self.t0 = time.perf_counter()
            except Exception:
                return

    def reader(self):
        while True:
            raw = self.p.stdout.read(self.HOP * 4)
            if len(raw) < self.HOP * 4:
                return
            self.ok = True
            dt = time.perf_counter() - getattr(self, "t0", time.perf_counter())
            self.cost = self.cost * 0.9 + 0.1 * dt / (self.HOP / SR)
            y = np.frombuffer(raw, dtype=np.float32)
            with self.lock:
                self.outq = np.concatenate([self.outq, y])

    def run(self, x):
        n = len(x)
        with self.cv:
            self.inq.append(x.copy()); self.inn += n; self.cv.notify()
            if len(self.outq) >= n:
                y, self.outq = self.outq[:n], self.outq[n:]
            else:
                self.underruns += 1
                y = np.zeros(n, dtype=np.float32); k = len(self.outq); y[:k] = self.outq; self.outq = self.outq[:0]
            if len(self.outq) > self.PRE + 4 * self.HOP:     # worker caught up after a stall
                self.outq = self.outq[-self.PRE:]
        return y

    def close(self):
        try: self.p.kill()
        except Exception: pass


# ---- cleanup stages: hum notch (C biquads), spectral subtraction, gate ------
_BQ = ctypes.CDLL(os.path.join(HERE, "libbiquad.dylib"))
_BQ.biquad_cascade.argtypes = [ctypes.POINTER(ctypes.c_float), ctypes.c_int,
                               ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_double), ctypes.c_int]


def notch_coefs(freqs=(50, 100, 150, 200), q=30.0):
    c = []
    for f in freqs:
        w = 2 * math.pi * f / SR; al = math.sin(w) / (2 * q); cw = math.cos(w); a0 = 1 + al
        c += [1 / a0, -2 * cw / a0, 1 / a0, -2 * cw / a0, (1 - al) / a0]
    return np.array(c, dtype=np.float64)


def hp_coefs(fc, order=8):
    """Butterworth high-pass as cascaded biquads (RBJ form), 48 dB/oct at order 8."""
    c = []; w = 2 * math.pi * fc / SR; cw, sw = math.cos(w), math.sin(w)
    for k in range(order // 2):
        q = 1 / (2 * math.cos(math.pi * (2 * k + 1) / (2 * order))); al = sw / (2 * q); a0 = 1 + al
        c += [(1 + cw) / 2 / a0, -(1 + cw) / a0, (1 + cw) / 2 / a0, -2 * cw / a0, (1 - al) / a0]
    return np.array(c, dtype=np.float64)


def rbj(kind, f, q=0.7071, gain_db=0.0):
    w = 2 * math.pi * f / SR; cw, sw = math.cos(w), math.sin(w); al = sw / (2 * q); A = 10 ** (gain_db / 40)
    if kind == "hp":   b = [(1 + cw) / 2, -(1 + cw), (1 + cw) / 2]; a = [1 + al, -2 * cw, 1 - al]
    elif kind == "lp": b = [(1 - cw) / 2, 1 - cw, (1 - cw) / 2]; a = [1 + al, -2 * cw, 1 - al]
    else:              b = [1 + al * A, -2 * cw, 1 - al * A]; a = [1 + al / A, -2 * cw, 1 - al / A]   # peaking
    return [b[0] / a[0], b[1] / a[0], b[2] / a[0], a[1] / a[0], a[2] / a[0]]


class Cascade:
    """Fixed-state biquad cascade in C: same result at any block size."""
    def __init__(self, coefs):
        self.C = np.array(coefs, dtype=np.float64); self.n = len(coefs) // 5; self.z = np.zeros(2 * self.n, dtype=np.float64)

    def run(self, x):
        x = np.ascontiguousarray(x, dtype=np.float32).copy()
        _BQ.biquad_cascade(x.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), len(x),
                           self.C.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                           self.z.ctypes.data_as(ctypes.POINTER(ctypes.c_double)), self.n)
        return x


class Exciter:
    """«Яркость голоса»: harmonics from the 1.5-3.4 kHz band, kept to 3.4-7.5 kHz, mixed back. Latency: a few samples."""
    K = 40.0                                                  # 30% ≈ source-band level of harmonics on phone audio

    def __init__(self):
        self.band = Cascade(rbj("hp", 1500) + rbj("hp", 1500) + rbj("lp", 3400) + rbj("lp", 3400))
        self.keep = Cascade(rbj("hp", 3400, 0.54) + rbj("hp", 3400, 1.31) + rbj("lp", 7500))
        self.pres_db = None; self.pres = None

    def run(self, x, amount, pres_db):
        if amount > 0:
            b = self.band.run(x)
            h = np.maximum(b, 0) - 0.3 * np.tanh(3 * b)         # half-wave + soft saturation -> new harmonics
            x = x + self.keep.run(h) * (amount / 100 * self.K)
        if pres_db:
            if pres_db != self.pres_db:
                self.pres_db = pres_db; z = self.pres.z if self.pres else None
                self.pres = Cascade(rbj("peak", 2500, 0.8, pres_db))
                if z is not None: self.pres.z = z
            x = self.pres.run(x)
        return x.astype(np.float32)


class HP:
    def __init__(self):
        self.fc = 0; self.C = None; self.z = np.zeros(8, dtype=np.float64)

    def run(self, x, fc):
        if fc <= 0:
            return x
        if fc != self.fc:
            self.fc = fc; self.C = hp_coefs(fc)
        x = np.ascontiguousarray(x, dtype=np.float32).copy()
        _BQ.biquad_cascade(x.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), len(x),
                           self.C.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                           self.z.ctypes.data_as(ctypes.POINTER(ctypes.c_double)), 4)
        return x


class Hum:
    C = notch_coefs()

    def __init__(self):
        self.z = np.zeros(8, dtype=np.float64)

    def run(self, x):
        x = np.ascontiguousarray(x, dtype=np.float32).copy()
        _BQ.biquad_cascade(x.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), len(x),
                           self.C.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                           self.z.ctypes.data_as(ctypes.POINTER(ctypes.c_double)), 4)
        return x


class SpecSub:
    """STFT spectral subtraction with a stored noise profile. Delay = N - HOP samples."""
    N, HOP = 1024, 256
    DELAY = N - HOP

    def __init__(self, pre):
        self.pre = pre; self.win = np.sqrt(np.hanning(self.N + 1)[:-1]).astype(np.float32)
        self.inbuf = np.zeros(self.N, dtype=np.float32); self.pend = np.zeros(0, dtype=np.float32)
        self.ola = np.zeros(self.N, dtype=np.float32); self.outq = np.zeros(0, dtype=np.float32)
        self.gprev = np.ones(self.N // 2 + 1, dtype=np.float32)
        self.path = os.path.join(HERE, f"noise_{pre.strip('_')}.npy")
        try: self.prof = np.load(self.path); self.prof_time = time.strftime("%H:%M", time.localtime(os.path.getmtime(self.path)))
        except Exception: self.prof = None; self.prof_time = ""
        self.cap = None; self.cap_left = 0

    def capture(self, seconds=3.0):
        self.cap = []; self.cap_left = int(seconds * SR / self.HOP)

    def frame(self, fr, active):
        X = np.fft.rfft(fr * self.win); mag = np.abs(X)
        if self.cap is not None:
            self.cap.append(mag); self.cap_left -= 1
            if self.cap_left <= 0:
                self.prof = np.mean(self.cap, axis=0).astype(np.float32); self.cap = None
                np.save(self.path, self.prof); self.prof_time = time.strftime("%H:%M:%S")
        if active and self.prof is not None:
            a = state[self.pre + "ss"] / 100; fl = 10 ** (state[self.pre + "ssfloor"] / 20)
            g = np.maximum(1 - a * self.prof / (mag + 1e-9), fl).astype(np.float32)
            g = 0.5 * g + 0.5 * self.gprev; self.gprev = g          # light temporal smoothing
            X = X * g
        return np.fft.irfft(X, self.N).astype(np.float32) * self.win

    def run(self, x, active):
        self.pend = np.concatenate([self.pend, x]); outs = []
        while len(self.pend) >= self.HOP:
            h, self.pend = self.pend[:self.HOP], self.pend[self.HOP:]
            self.inbuf = np.concatenate([self.inbuf[self.HOP:], h])
            self.ola += self.frame(self.inbuf, active)
            outs.append(self.ola[:self.HOP] / 2.0)                  # sqrt-hann^2 at 75% overlap sums to 2
            self.ola = np.concatenate([self.ola[self.HOP:], np.zeros(self.HOP, dtype=np.float32)])
        q = np.concatenate([self.outq] + outs) if outs else self.outq
        if len(q) < len(x):
            q = np.concatenate([np.zeros(len(x) - len(q), dtype=np.float32), q])
        y, self.outq = q[:len(x)], q[len(x):]
        return y


class Gate:
    """Downward expander: open above threshold (post-gain), hold 100 ms, attack 5 ms, release 150 ms."""
    def __init__(self, pre):
        self.pre = pre; self.g_db = 0.0; self.hold = 0.0; self.open = True

    def run(self, x):
        p = self.pre
        if not state[p + "gon"]:
            self.g_db = 0.0; self.open = True; return x
        n = len(x); dt = n / SR
        lvl = db(float(np.max(np.abs(x))) if n else 0.0)
        if lvl > state[p + "gth"]:
            self.open = True; self.hold = 0.1
        else:
            self.hold -= dt
            if self.hold <= 0: self.open = False
        target = 0.0 if self.open else float(state[p + "gdep"])
        tc = 0.005 if target > self.g_db else 0.150
        new = target + (self.g_db - target) * math.exp(-dt / tc)
        ramp = 10 ** (np.linspace(self.g_db, new, n, dtype=np.float32) / 20)
        self.g_db = new
        return x * ramp


class Chain:
    """Per-route processing: FIR (hp/lp/eq) -> gate -> compressor."""
    def __init__(self, pre):
        self.pre = pre; self.fir = None; self.hist = np.zeros(0, dtype=np.float32)
        self.gate = 1.0; self.cg = 1.0
        self.rn = RN() if RN_LIB else None
        self.dry = np.zeros(RN.DELAY, dtype=np.float32)  # align dry with wet
        self.hp = HP(); self.ex = Exciter(); self.hum = Hum(); self.ss = SpecSub(pre); self.gate2 = Gate(pre)
        self.dfn = None; self.dry_dfn = np.zeros(DFN.DELAY, dtype=np.float32)

    def rebuild(self):
        p = self.pre
        eq = (state.get(p + "eq_low", 0), state.get(p + "eq_mid", 0), state.get(p + "eq_high", 0))
        fir = design_fir(0, state[p + "high"], eq)              # low cut is the steep IIR high-pass
        if fir is not None and (self.fir is None or len(self.hist) != len(fir) - 1):
            self.hist = np.zeros(len(fir) - 1, dtype=np.float32)
        self.fir = fir

    def run(self, x):
        p = self.pre
        fir = self.fir
        if fir is not None:
            y = np.convolve(np.concatenate([self.hist, x]), fir, "valid").astype(np.float32)
            self.hist = np.concatenate([self.hist, x])[-(len(fir) - 1):]
            x = y
        if state[p + "hum"]:
            x = self.hum.run(x)
        x = self.ss.run(x, bool(state[p + "ss_on"]))             # always runs: constant delay, capture works
        mode = state[p + "nrmode"]
        if mode == 3:
            if self.dfn is None:
                self.dfn = DFN(p); self.dry_dfn = np.zeros(DFN.DELAY, dtype=np.float32)
            dq = np.concatenate([self.dry_dfn, x]); dry = dq[:len(x)]; self.dry_dfn = dq[len(x):]
            wet = self.dfn.run(x)                                 # always feed the worker
            if self.dfn.p.poll() is not None:                     # worker died: fall back to RNNoise
                state[p + "nrmode"] = 2; self.dfn = None; x = dry
            else:
                x = wet if self.dfn.ok else dry                   # until model is loaded: delayed dry
        elif mode == 2 and self.rn is not None:                   # RNNoise, dry/wet mix
            dq = np.concatenate([self.dry, x]); dry = dq[:len(x)]; self.dry = dq[len(x):]
            wet = self.rn.run(x); m = state[p + "rnmix"] / 100
            x = (wet * m + dry * (1 - m)).astype(np.float32)
        elif self.rn is not None:
            self.rn.cost *= 0.98
        nr = state[p + "nr"] if mode == 1 else 0
        if nr > 0:                                          # noise gate: depth = nr %
            rms = float(np.sqrt(np.mean(x * x))) + 1e-9
            g = 1.0 if db(rms) > state[p + "gate"] else 10 ** (-40 * nr / 100 / 20)
            self.gate = g if g > self.gate else self.gate * 0.85 + g * 0.15
            x = x * self.gate
        else:
            self.gate = 1.0
        x = self.hp.run(x, state[p + "low"])      # after noise reduction: RNNoise needs the full band
        if p == "p_" and state["p_ex_on"]:
            x = self.ex.run(x, state["p_ex"], state["p_pres"])
        return x

    def comp(self, x):
        c = state[self.pre + "comp"]
        if c <= 0:
            self.cg = 1.0; return x
        ratio = 1 + c * 0.07; thr = -24.0
        lvl = db(float(np.sqrt(np.mean(x * x))) + 1e-9)
        red = (lvl - thr) * (1 - 1 / ratio) if lvl > thr else 0.0
        g = 10 ** (-red / 20)
        old = self.cg
        self.cg = g if g < self.cg else self.cg + (g - self.cg) * 0.05   # fast attack, slow release
        return (x * np.linspace(old, self.cg, len(x), dtype=np.float32)).astype(np.float32)  # ramp: no gain step at block edge


class Recorder:
    """Writes processed audio (and a raw copy) from a queue in its own thread; never blocks callbacks."""
    def __init__(self):
        self.on = False; self.q = queue.Queue(); self.file = ""; self.t0 = 0.0; self.secs = 0.0
        self.level = -120.0; self.th = None

    def feed(self, kind, x):
        if self.on:
            self.q.put((kind, np.array(x, dtype=np.float32)))

    def start(self, what):
        if self.on:
            return
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.what = what if what in ("p", "m", "both") else "both"
        self.file = f"rec-{stamp}.wav"
        ch = 1                                     # processed recording: always mono, everything in the centre
        self.w = wave.open(os.path.join(HERE, self.file), "wb"); self.w.setnchannels(ch); self.w.setsampwidth(2); self.w.setframerate(SR)
        self.wr = wave.open(os.path.join(HERE, f"rec-{stamp}-raw.wav"), "wb"); self.wr.setnchannels(2); self.wr.setsampwidth(2); self.wr.setframerate(SR)
        self.q = queue.Queue(); self.t0 = time.time(); self.secs = 0.0; self.on = True
        self.th = threading.Thread(target=self.loop, daemon=True); self.th.start()

    def stop(self):
        if not self.on:
            return
        self.on = False; self.q.put(None); self.th.join(3)

    @staticmethod
    def i16(x):
        return (np.clip(x, -1, 1) * 32767).astype("<i2")

    def loop(self):
        b = {k: [np.zeros(0, np.float32)] for k in ("po", "mo", "pi", "mi", "ms")}
        def pair(a, c, w):
            n = min(sum(map(len, b[a])), sum(map(len, b[c])))
            if n == 0: return None
            A = np.concatenate(b[a]); C = np.concatenate(b[c])
            b[a] = [A[n:]]; b[c] = [C[n:]]
            st = np.empty(2 * n, np.float32); st[0::2] = A[:n]; st[1::2] = C[:n]
            w.writeframes(self.i16(st).tobytes()); return A[:n]
        while True:
            item = self.q.get()
            if item is not None:
                k, x = item; b[k].append(x)
            if self.what == "both":                 # caller + me summed into one mono track
                n = min(sum(map(len, b["po"])), sum(map(len, b["mo"])))
                y = None
                if n:
                    A = np.concatenate(b["po"]); C = np.concatenate(b["mo"])
                    b["po"] = [A[n:]]; b["mo"] = [C[n:]]
                    y = A[:n] * 0.7 + C[:n] * 0.7          # headroom, then soft knee above 0.7
                    a_ = np.abs(y); y = np.where(a_ < 0.7, y, np.sign(y) * (0.7 + 0.3 * np.tanh((a_ - 0.7) / 0.3)))
                    self.w.writeframes(self.i16(y).tobytes())
            else:
                key = "po" if self.what == "p" else "mo"
                y = np.concatenate(b[key]); b[key] = [np.zeros(0, np.float32)]
                if len(y): self.w.writeframes(self.i16(y).tobytes())
                b["mo" if self.what == "p" else "po"] = [np.zeros(0, np.float32)]
            if y is not None and len(y):
                self.level = db(float(np.max(np.abs(y))))
            pair("pi", "ms", self.wr)              # diagnostic: from phone (raw) | sent to phone
            self.secs = time.time() - self.t0
            if item is None:
                self.w.close(); self.wr.close(); return


rec = Recorder()


class SessionRec:
    """T-734: while a translation direction is on, records one folder rec-<datetime>/ with separate tracks, a mix and
    the transcript. caller-raw = phone line in, caller-clean = caller as heard (before the translation voice),
    igor-mic = raw mic, tts-ru-to-igor = Russian voice into the headphones, tts-he-to-caller = Hebrew voice to the phone,
    mix.wav stereo: L = everything in the headphones, R = everything sent to the phone.
    Callbacks only append to deques (no locks, no queue); a writer thread writes every 0.1 s in big blocks."""
    TRACKS = {"pi": "caller-raw", "po": "caller-clean", "mi": "igor-mic", "tts": "tts-ru-to-igor", "the": "tts-he-to-caller"}

    def __init__(self):
        self.on = False; self.dir = ""; self.th = None; self.t0 = 0.0
        self.buf = {k: collections.deque() for k in list(self.TRACKS) + ["ho", "ms"]}; self.txt = collections.deque()

    def feed(self, kind, x):
        if self.on:
            self.buf[kind].append(np.array(x, dtype=np.float32))

    def line(self, t, who, src, dst):
        if self.on:
            self.txt.append((t, who, src, dst))

    def start(self):
        if self.on:
            return
        self.dir = os.path.join(HERE, time.strftime("rec-%Y%m%d-%H%M%S")); os.makedirs(self.dir, exist_ok=True)
        self.w = {}
        for k, name in self.TRACKS.items():
            w = wave.open(os.path.join(self.dir, name + ".wav"), "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); self.w[k] = w
        self.mix = wave.open(os.path.join(self.dir, "mix.wav"), "wb"); self.mix.setnchannels(2); self.mix.setsampwidth(2); self.mix.setframerate(SR)
        self.tr = open(os.path.join(self.dir, "transcript.txt"), "a", encoding="utf-8")
        for d in self.buf.values(): d.clear()
        self.t0 = time.time(); self.on = True; self.stop_ev = threading.Event()
        self.th = threading.Thread(target=self.loop, daemon=True); self.th.start()

    def stop(self):
        if not self.on:
            return
        self.on = False; self.stop_ev.set(); self.th.join(3)

    @staticmethod
    def drain(d):
        out = []
        while d:
            out.append(d.popleft())
        return out

    def loop(self):
        rest = {"ho": np.zeros(0, np.float32), "ms": np.zeros(0, np.float32)}
        while True:
            last = self.stop_ev.wait(0.1)
            for k, w in self.w.items():
                a = self.drain(self.buf[k])
                if a: w.writeframes(Recorder.i16(np.concatenate(a)).tobytes())
            for k in rest:
                a = self.drain(self.buf[k])
                if a: rest[k] = np.concatenate([rest[k]] + a)
            n = min(len(rest["ho"]), len(rest["ms"]))
            if n:
                st = np.empty(2 * n, np.float32); st[0::2] = rest["ho"][:n]; st[1::2] = rest["ms"][:n]
                self.mix.writeframes(Recorder.i16(st).tobytes()); rest = {k: v[n:] for k, v in rest.items()}
            while self.txt:
                t, who, a, b = self.txt.popleft()
                self.tr.write(f"{time.strftime('%H:%M:%S', time.localtime(t))}\t{who}: {a}\n\t\t→ {b}\n"); self.tr.flush()
            if last:
                for w in self.w.values(): w.close()
                self.mix.close(); self.tr.close(); return


class Player:
    """Queued TTS clips played block by block from an audio callback; notes when each clip starts."""
    def __init__(self):
        self.q = collections.deque(); self.cur = None; self.pos = 0; self.started = {}

    def busy(self):
        return bool(self.q) or self.cur is not None

    def clear(self):
        self.q.clear(); self.cur = None

    def take(self, n):
        if not self.busy():
            return None
        out = np.zeros(n, np.float32); i = 0
        while i < n:
            if self.cur is None:
                if not self.q: break
                self.cur = self.q.popleft(); self.pos = 0; self.started[self.cur[0]] = time.time()
            y = self.cur[1]; k = min(n - i, len(y) - self.pos)
            out[i:i + k] = y[self.pos:self.pos + k]; i += k; self.pos += k
            if self.pos >= len(y): self.cur = None
        return out


def load_wav48(path):
    m, sr = wav_mono_memmap(path); y = np.array(m[:, 0], np.float32) / 32768; del m
    if sr != SR: y = np.interp(np.arange(0, len(y), sr / SR), np.arange(len(y)), y).astype(np.float32)
    return y


ME_DB = -32.0                                       # meeting: my headset mic louder than this = I am talking
BLUE_PY = os.environ.get("BLUE_PY", os.path.expanduser("~/Dev/assistant/.venv/bin/python"))      # Python 3.14 with onnxruntime (the panel venv has none)


class Xlate:
    """T-734. Direction A: caller Hebrew -> Russian text + Milena voice in the headphones. Direction B: my Russian ->
    Hebrew text -> BlueTTS (my clone) into the phone instead of my own voice. ASR/MT run in xl_worker.py, BlueTTS in
    blue_tts.py (another Python); callbacks only append audio to a deque and take ready TTS samples."""
    def __init__(self):
        self.proc = None; self.blue = None; self.ok = False; self.blue_ok = False; self.err = ""; self.dev = ""
        self.partial = ""; self.lines = []; self.seq = 0; self.a = Player(); self.b = Player()
        self.out = collections.deque(); self.usage = {"cpu": 0.0, "rss_mb": 0, "blue_cpu": 0.0, "blue_rss_mb": 0}
        self.inj = None; self.inj_pos = 0; self.inj_kind = "A"       # /xltest: a WAV added to the phone line (A) or my mic (B)
        self.caller_db = -20.0                          # decaying peak of the caller's voice in the headphones
        self.b_last = 0.0                               # when my Hebrew voice last played into the phone
        self.mon_on = True; self.me_last = 0.0
        self.blue_info = {}; self.tmp = os.path.join(HERE, "tts-tmp"); os.makedirs(self.tmp, exist_ok=True)
        self.intro = intro.Once(); self.intro_n = 0; self.intro_lock = threading.Lock()   # notice at the call start

    # --- control -------------------------------------------------------------
    def sync(self):
        want = bool(state.get("xl_on")) or bool(state.get("xl_b_on"))
        if want and self.proc is None: self.start()
        elif not want and self.proc is not None: self.stop()
        if self.proc is not None:
            self.send(b"C", json.dumps({"peer_fem": state["peer_fem"], "me_fem": state["me_fem"]}).encode())
        if state.get("xl_b_on") and self.blue is None: self.start_blue()
        if not state.get("xl_b_on"): self.b.clear()
        if not state.get("xl_on"): self.a.clear(); self.partial = ""
        self.intro.arm(state.get("xl_b_on")); self.say_intro()
        if state.get("mode") == 1 and not sess.on: sess.start()      # meeting: recording always on
        elif state.get("mode") != 1 and self.proc is None and sess.on: sess.stop()

    def start(self):
        try:
            self.proc = subprocess.Popen([sys.executable, os.path.join(HERE, "xl_worker.py")], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=open(os.path.join(HERE, "xl_worker.log"), "w"), bufsize=0)
        except Exception as e:
            self.err = str(e); self.proc = None; return
        self.ok = False; self.err = ""; self.out.clear(); p = self.proc
        for f in (self.writer, self.reader):          # no `ps` monitor: the workers report their own usage
            threading.Thread(target=f, args=(p,), daemon=True).start()
        if not sess.on: sess.start()

    def start_blue(self):
        try:
            self.blue = subprocess.Popen([BLUE_PY, os.path.join(HERE, "blue_tts.py"), "--serve"], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=open(os.path.join(HERE, "blue_tts.log"), "w"), text=True, bufsize=1)
        except Exception as e:
            self.err = f"BlueTTS: {e}"; self.blue = None; return
        self.blue_ok = False
        threading.Thread(target=self.blue_reader, args=(self.blue,), daemon=True).start()

    def stop(self):
        for name in ("proc", "blue"):
            p = getattr(self, name); setattr(self, name, None)
            if p:
                try: p.stdin.close()
                except Exception: pass
                try: p.terminate(); p.wait(3)
                except Exception: pass
        self.ok = self.blue_ok = False; self.partial = ""; self.a.clear(); self.b.clear()
        if state.get("mode") != 1: sess.stop()

    # --- audio in (callbacks) ------------------------------------------------
    def feed(self, x):                              # caller after AEC/NS
        if self.ok and state["xl_on"]:
            # while my Hebrew voice goes to the phone (and 0.6 s after) the line echoes it back: the caller's
            # recognizer gets silence then, or it would translate my own phrase back to me (measured 15.12)
            if time.time() - self.b_last < 0.6: x = np.zeros(len(x), np.float32)
            # meeting: the room mic also hears me speaking Russian; while my headset mic has my voice (and 0.4 s
            # after), the Hebrew recognizer gets silence
            elif state["mode"] and time.time() - self.me_last < 0.4: x = np.zeros(len(x), np.float32)
            self.out.append((b"A", np.array(x, np.float32)))

    def feed_b(self, x):                            # my mic after NS (meeting: after AEC against the speaker too)
        # No muting while my Hebrew plays (step 5): muting cut my next phrase's first word. The loop of step 4
        # («Okay» -> «אוקיי» -> «Okay») is stopped by the AEC in meeting mode and by the worker dropping phrases
        # without Cyrillic (Parakeet writes the Hebrew echo in Latin letters).
        if self.ok and state["xl_b_on"]:
            self.out.append((b"B", np.array(x, np.float32)))

    def send(self, kind, payload):
        self.out.append((kind, payload))

    def writer(self, p):
        import struct
        while p is self.proc:
            time.sleep(0.02)
            if not self.out: continue
            groups = {}
            while self.out:
                k, x = self.out.popleft()
                if k == b"C":
                    groups.setdefault(b"C", []).append(x)
                else:
                    groups.setdefault(k, []).append(x)
            try:
                for k, xs in groups.items():
                    if k == b"C":
                        for c in xs: p.stdin.write(b"C" + struct.pack("<I", len(c)) + c)
                    else:
                        b = np.concatenate(xs).tobytes(); p.stdin.write(k + struct.pack("<I", len(b)) + b)
            except Exception as e:
                self.err = f"worker: {e}"; return

    # --- results -------------------------------------------------------------
    def add_line(self, d):
        self.seq += 1; d["n"] = self.seq; self.lines.append(d); self.lines = self.lines[-200:]

    def find(self, who, i):
        for L in reversed(self.lines):
            if L["who"] == who and L["id"] == i: return L
        return None

    def reader(self, p):
        for raw in p.stdout:
            try: d = json.loads(raw)
            except Exception: continue
            t = d.get("t")
            if t == "ready":
                self.ok = True; self.dev = d.get("mt_device", "")
                self.send(b"C", json.dumps({"peer_fem": state["peer_fem"], "me_fem": state["me_fem"]}).encode())
            elif t == "partial": self.partial = d["he"]
            elif t == "final":
                d.update(who="peer", src=d["he"], dst=d["ru"], lat_text=round((d["t_text"] - d["t_voice_end"]) * 1000),
                         lat_tr=round((d["t_ru"] - d["t_voice_end"]) * 1000))
                self.add_line(d); sess.line(d["t_text"], "Собеседник", d["he"], d["ru"])
            elif t == "tts":
                try: y = load_wav48(d["path"]); os.remove(d["path"])
                except Exception as e: self.err = f"tts load: {e}"; continue
                pk = float(np.max(np.abs(y))) if len(y) else 0
                if pk > 0: y = y / pk                       # peak 0 dBFS, then caller level + 🔈 slider at play time
                if state["xl_on"]: self.a.q.append((d["id"], y.astype(np.float32)))
            elif t == "final_b":
                d.update(who="me", src=d["ru"], dst=d["he"], lat_text=round((d["t_text"] - d["t_voice_end"]) * 1000),
                         lat_tr=round((d["t_he"] - d["t_voice_end"]) * 1000))
                self.add_line(d); sess.line(d["t_he"], "Я", d["ru"], d["he"])
                self.tts_b(d)
            elif t == "back_b":
                L = self.find("me", d["id"])
                if L: L["back"] = d["back"]
            elif t == "usage": self.usage["cpu"] = d["cpu"]; self.usage["rss_mb"] = d["rss_mb"]
            elif t == "err": self.err = d.get("msg", "")
        if p is self.proc: self.err = self.err or "worker stopped"; self.ok = False

    def tts_b(self, d):                             # my Hebrew line -> BlueTTS -> the phone
        if self.blue is None: self.err = "BlueTTS не запущен"; return
        try:
            self.blue.stdin.write(json.dumps({"id": d["id"], "text": d["he"], "voice": self.my_voice(),
                                              "speaker": 2 if state["me_fem"] else 1, "target": 2 if state["peer_fem"] else 1,
                                              "out": os.path.join(self.tmp, f"b{d['id']}.wav")}, ensure_ascii=False) + "\n")
            self.blue.stdin.flush(); d["t_sent_tts"] = time.time()
        except Exception as e: self.err = f"BlueTTS: {e}"

    def say_intro(self, now_button=False):
        """Says «I am speaking through a translator» once in my voice when Direction B goes on (or now, by the button)."""
        with self.intro_lock:
            if self.blue is None or not state.get("xl_b_on"): return
            if now_button:
                if not self.blue_ok: return
            elif not self.intro.take(self.blue_ok, state.get("xl_intro")): return
            self.intro_n += 1; now = time.time(); he = intro.text_he(state["me_fem"])
            d = {"t": "final_b", "id": f"intro{self.intro_n}", "who": "me", "ru": intro.RU, "he": he, "src": intro.RU,
                 "dst": he, "t_text": now, "t_he": now, "t_voice_end": now, "lat_text": 0, "lat_tr": 0}
            self.add_line(d); sess.line(now, "Я", intro.RU, he)
            self.tts_b(d)

    @staticmethod
    def my_voice():                                 # voices/igor-local.json (unverified source) is never used toward people
        if state["me_fem"]: return "noa"
        return "igor" if os.path.isfile(os.path.join(HERE, "voices", "igor.json")) else "david"

    def blue_reader(self, p):
        for raw in p.stdout:
            try: d = json.loads(raw)
            except Exception: continue
            if d.get("t") == "ready": self.blue_ok = True; self.say_intro(); continue
            if d.get("t") == "usage": self.usage["blue_cpu"] = d["cpu"]; self.usage["blue_rss_mb"] = d["rss_mb"]; continue
            L = self.find("me", d.get("id"))
            if d.get("err"): self.err = f"BlueTTS: {d['err']}"; continue
            try: y = load_wav48(d["path"]); os.remove(d["path"])
            except Exception as e: self.err = f"BlueTTS load: {e}"; continue
            if L is not None:
                L["tts_ms"] = d.get("g2p_ms", 0) + d.get("model_ms", 0)
            if state["xl_b_on"]: self.b.q.append((d["id"], y))
        if p is self.blue: self.blue_ok = False; self.err = self.err or "BlueTTS stopped"

    def monitor(self, p):
        while p is self.proc:
            if not self.mon_on: time.sleep(1); continue
            for key, q in (("", p), ("blue_", self.blue)):
                if q is None: continue
                try:
                    o = subprocess.run(["ps", "-o", "%cpu=,rss=", "-p", str(q.pid)], capture_output=True, text=True, timeout=3).stdout.split()
                    self.usage[key + "cpu"] = float(o[0]); self.usage[key + "rss_mb"] = int(o[1]) // 1024
                except Exception: pass
            time.sleep(2)

    # --- audio out (callbacks) -----------------------------------------------
    def take_a(self, n, caller_block_db):          # Russian voice for the headphones
        if caller_block_db > -50:                   # caller speaking: decaying peak, about 0.5 dB/s
            self.caller_db = max(caller_block_db, self.caller_db)
        self.caller_db = max(-40.0, self.caller_db - 0.5 * n / SR)
        y = self.a.take(n)
        if y is None: return None
        return y * (10 ** ((min(-3.0, self.caller_db) + state["xl_vol"]) / 20))

    def take_b(self, n):                            # Hebrew voice for the phone
        y = self.b.take(n)
        if y is None: return None
        self.b_last = time.time(); return y * 0.9

    def latencies(self):
        for who, pl in (("peer", self.a), ("me", self.b)):
            for i, t in list(pl.started.items()):
                L = self.find(who, i)
                if L is not None and "lat_tts" not in L: L["lat_tts"] = round((t - L["t_voice_end"]) * 1000)
                pl.started.pop(i, None)

    # --- test injection --------------------------------------------------------
    def inject(self, name, peak_db=-30.0, kind="A"):
        y = load_wav48(os.path.join(HERE, os.path.basename(name)))
        y = y * (10 ** (peak_db / 20) / (float(np.max(np.abs(y))) + 1e-9))
        self.inj_kind = kind; self.inj_pos = 0; self.inj = y.astype(np.float32)

    def inj_take(self, n, kind):
        y = self.inj
        if y is None or kind != self.inj_kind: return None
        out = np.zeros(n, np.float32); k = min(n, len(y) - self.inj_pos)
        out[:k] = y[self.inj_pos:self.inj_pos + k]; self.inj_pos += k
        if self.inj_pos >= len(y): self.inj = None
        return out

    def info(self):
        self.latencies()
        keys = ("n", "id", "who", "src", "dst", "back", "t_text", "lat_text", "lat_tr", "lat_tts", "tts_ms")
        return {"on": self.proc is not None, "ok": self.ok, "blue_on": self.blue is not None, "blue_ok": self.blue_ok,
                "err": self.err, "dev": self.dev, "partial": self.partial, "voice": self.my_voice(),
                "lines": [{k: L.get(k) for k in keys} for L in self.lines[-40:]], "caller_db": round(self.caller_db, 1),
                "rec": os.path.basename(sess.dir) if sess.on else "", "usage": self.usage}


sess = SessionRec()
xl = Xlate()


def wav_mono_memmap(path):
    """int16 mono view of a PCM WAV without loading it (channel 0 if stereo)."""
    with open(path, "rb") as f:
        hdr = f.read(12); ch = sr = 0
        while True:
            h = f.read(8)
            if len(h) < 8: raise ValueError("no data chunk")
            cid, size = h[:4], int.from_bytes(h[4:], "little")
            if cid == b"fmt ":
                fmt = f.read(size); ch = int.from_bytes(fmt[2:4], "little"); sr = int.from_bytes(fmt[4:8], "little")
            elif cid == b"data":
                off = f.tell(); break
            else:
                f.seek(size + (size & 1), 1)
    m = np.memmap(path, dtype="<i2", mode="r", offset=off)
    m = m[:len(m) // ch * ch].reshape(-1, ch)               # (frames, channels); Sim mixes them to mono
    return m, sr


class Sim:
    """Call simulator: replaces the phone-line input with a WAV file played in real time."""
    def __init__(self):
        self.playing = False; self.pos = 0.0; self.data = None; self.name = ""; self.sr = SR
        self.lp = None; self.hum_ph = 0.0; self.norm = 1.0; self.rng = np.random.default_rng()
        self.fir = design_fir(300, 3400); self.hist = np.zeros(len(self.fir) - 1, dtype=np.float32)

    def files(self):
        return sorted(f for f in os.listdir(HERE) if f.endswith(".wav"))

    def load(self, name):
        if name == self.name and self.data is not None:
            return
        path = os.path.join(HERE, os.path.basename(name))
        self.data, self.sr = wav_mono_memmap(path); self.name = name; self.pos = 0
        seg = self.data[: min(len(self.data), SR * 60)].astype(np.float32).mean(axis=1) / 32768        # level from first minute
        r = np.sqrt(np.mean(seg[:len(seg) // 2400 * 2400].reshape(-1, 2400) ** 2, axis=1)) if len(seg) >= 2400 else np.array([1e-3])
        act = r[r > np.percentile(r, 50)] if len(r) else np.array([1e-3])
        self.norm = 10 ** (-44 / 20) / (float(np.sqrt(np.mean(act ** 2))) + 1e-9)

    def take(self, n):
        if self.data is None or not self.playing or len(self.data) == 0:
            return np.zeros(n, dtype=np.float32)
        step = self.sr / SR                                   # e.g. 16 kHz file -> 1/3 source sample per output sample
        t = self.pos + step * np.arange(n); i0 = np.floor(t).astype(np.int64); fr = (t - i0).astype(np.float32)
        L = len(self.data)
        a0 = self.data[i0 % L].astype(np.float32).mean(axis=1); a1 = self.data[(i0 + 1) % L].astype(np.float32).mean(axis=1)
        x = (a0 + (a1 - a0) * fr) / 32768                    # linear-interpolation resampling to 48 kHz
        self.pos = (self.pos + step * n) % L
        if state["sim_line"]:
            z = np.concatenate([self.hist, x]); x = np.convolve(z, self.fir, "valid").astype(np.float32); self.hist = z[-(len(self.fir) - 1):]
            x = x * self.norm
            x += (10 ** (state["sim_noise"] / 20) * self.rng.standard_normal(n)).astype(np.float32)
            t = self.hum_ph + 2 * np.pi * 50 * np.arange(n) / SR; self.hum_ph = float(t[-1] + 2 * np.pi * 50 / SR) % (2 * np.pi)
            x += (10 ** (-60 / 20) * np.sin(t)).astype(np.float32)
        return x

    def info(self):
        dur = len(self.data) / self.sr if self.data is not None else 0
        return {"files": self.files(), "playing": self.playing, "pos": round(float(self.pos) / self.sr, 1), "dur": round(dur, 1),
                "name": self.name, "rate_ok": self.sr == SR}


sim = Sim()


class Engine:
    def __init__(self):
        self.lock = threading.Lock()
        self.phone_ring, self.mic_ring, self.side_ring = Ring(), Ring(), Ring()
        self.pc, self.mc = Chain("p_"), Chain("m_")
        self.lv = {"pi": -120.0, "po": -120.0, "mi": -120.0, "mo": -120.0}
        self.lim_p = self.lim_m = 1.0
        self.samples = self.clipped = 0
        self.streams = []; self.error = ""; self.side_lat = 0
        self.aec = WebAEC(delay_ms=35); self.papm = WebAPM(); self.mapm = WebAPM(); self.ref_q = np.zeros(0, np.float32); self.ref_lock = threading.Lock()
        self.mstreams = []; self.merror = ""; self.rapm = WebAPM(); self.lv["ri"] = self.lv["ro"] = -120.0
        # meeting: my Hebrew from the speaker reaches my headset mic; AEC3 with what the speaker plays as reference
        self.maec = WebAEC(delay_ms=80); self.mref = np.zeros(0, np.float32); self.mref_lock = threading.Lock()
        self.glitch = {"out_under": 0, "in_over": 0, "late": 0, "slow": 0, "max_gap": 0.0, "max_cb": 0.0, "cb_avg": 0.0, "last": 0.0}
        self.hp_a = 1 / (1 + 2 * np.pi * 100 / SR); self.hp_x = self.hp_y = 0.0
        self.pc.rebuild(); self.mc.rebuild()

    # --- callbacks ---------------------------------------------------------
    def phone_in(self, data, frames, t, st):
        if st.input_overflow: self.glitch["in_over"] += 1
        x = sim.take(frames) if state["sim_on"] else data[:, 0].copy()
        if xl.inj is not None:                          # T-734 test injection, same path as the phone line
            ij = xl.inj_take(frames, "A")
            if ij is not None: x = x + ij
        self.lv["pi"] = db(float(np.max(np.abs(x)))); rec.feed("pi", x)
        if not state["mode"]: sess.feed("pi", x)
        ref = self.ref_take(frames)                     # what we sent to the phone, same clock (Gold Touch)
        if state["p_aec"] and not state["sim_on"]:
            x = self.aec.run(x, ref)
        x = self.papm.run(x, state["p_wns"], state["p_wagc"], state["p_whp"])
        if not state["mode"]: xl.feed(x)                # T-734: caller after AEC/NS -> Hebrew ASR worker (meeting: the room mic)
        self.phone_ring.push(x)

    def ref_take(self, n):
        with self.ref_lock:
            q = self.ref_q
            if len(q) < n:
                q = np.concatenate([np.zeros(n - len(q), np.float32), q])
            r, self.ref_q = q[:n], q[n:]
        return r

    def ref_put(self, x):
        with self.ref_lock:
            self.ref_q = np.concatenate([self.ref_q, x])[-SR // 2:]   # keep at most 0.5 s

    def mic_in(self, data, frames, t, st):
        d0 = data[:, 0]
        if xl.inj is not None:                          # T-734 test injection into my mic (Direction B)
            ij = xl.inj_take(frames, "B")
            if ij is not None: d0 = d0 + ij
        rec.feed("mi", d0); sess.feed("mi", d0)
        if state["mode"] and state["xl_b_on"]:          # T-734 meeting: cancel the speaker's Hebrew in my mic
            with self.mref_lock:
                q = self.mref
                if len(q) < frames: q = np.concatenate([np.zeros(frames - len(q), np.float32), q])
                ref, self.mref = q[:frames], q[frames:]
            d0 = self.maec.run(d0, ref)
        x = self.mapm.run(d0, state["m_wns"], state["m_wagc"], state["m_whp"]) * float(state["m_pre"]); self.lv["mi"] = db(float(np.max(np.abs(x))))
        xl.feed_b(x)                                    # T-734 Direction B: my voice after NS -> Russian ASR
        if state["mode"] and self.lv["mi"] > ME_DB: xl.me_last = time.time()   # meeting: I am talking
        self.mic_ring.push(x.astype(np.float32)); self.side_ring.push(x.astype(np.float32))

    def limit(self, x, lim, on=True):
        self.samples += len(x); self.clipped += int(np.count_nonzero(np.abs(x) > 1.0))
        if on:
            p = float(np.max(np.abs(x))) if len(x) else 0.0
            t = 0.9 / p if p > 0.9 else 1.0
            new = t if t < lim else min(1.0, lim + 0.02)
            x = x * np.linspace(lim, new, len(x), dtype=np.float32); lim = new
        a = np.abs(x); k = 0.7                               # soft knee (tanh) above 0.7
        y = np.where(a < k, x, np.sign(x) * (k + (1 - k) * np.tanh((a - k) / (1 - k))))
        return y.astype(np.float32), lim

    def phone_out(self, out, frames, t, st):
        t0 = time.perf_counter(); g = self.glitch
        if st.output_underflow: g["out_under"] += 1
        if g["last"]: 
            dt = (t0 - g["last"]) * 1000; exp = frames / SR * 1000
            if dt > exp * 1.8: g["late"] += 1
            g["max_gap"] = max(g["max_gap"], round(dt, 1))
        g["last"] = t0
        try:
            self._phone_out(out, frames, t, st)
        finally:
            ms = (time.perf_counter() - t0) * 1000
            g["max_cb"] = max(g["max_cb"], round(ms, 1)); g["cb_avg"] = round(g["cb_avg"] * 0.98 + ms * 0.02, 2)
            if ms > frames / SR * 1000 * 0.5: g["slow"] += 1

    def _phone_out(self, out, frames, t, st):
        x = self.pc.run(self.phone_ring.take(frames)) * float(state["p_gain"])
        x = self.pc.gate2.run(x)
        x = self.pc.comp(x)
        if state["p_mute"]:
            x = x * 0
        x, self.lim_p = self.limit(x, self.lim_p, bool(state["p_lim"]))
        self.lv["po"] = db(float(np.max(np.abs(x)))); rec.feed("po", x)
        if sess.on or xl.a.busy():                      # T-734: Russian voice mixed into the headphones only
            if state["mode"]: tt = xl.take_a(frames, self.lv.get("ro", -120.0))
            else: sess.feed("po", x); tt = xl.take_a(frames, self.lv["po"])
            if tt is None: tt = np.zeros(frames, np.float32)
            x = np.clip(x + tt, -1, 1).astype(np.float32); sess.feed("tts", tt); sess.feed("ho", x)
        if out.shape[1] >= 2:
            b = state["p_bal"] / 100
            out[:, 0] = x * (1 - max(0.0, b)); out[:, 1] = x * (1 - max(0.0, -b))
            if out.shape[1] > 2:
                out[:, 2:] = 0
        else:
            out[:, 0] = x

    def side_cb(self, indata, out, frames, t, st):
        """Fast self-monitor: own duplex stream mic -> ears, tiny block, gain + 1st-order high-pass only."""
        g = state["m_side"] / 100 * float(state["m_pre"])
        if g <= 0:
            out[:] = 0; return
        x = indata[:, 0].astype(np.float64); y = np.empty_like(x)
        a = self.hp_a; px, py = self.hp_x, self.hp_y
        for i in range(len(x)):                   # 100 Hz high-pass, 32 samples -> cheap
            py = a * (py + x[i] - px); px = x[i]; y[i] = py
        self.hp_x, self.hp_y = px, py
        y = np.clip(y * g, -0.9, 0.9).astype(np.float32)
        out[:] = y[:, None]

    def mic_out(self, out, frames, t, st):
        x = self.mc.run(self.mic_ring.take(frames))
        x = self.mc.gate2.run(x)
        x = self.mc.comp(x)
        rec.feed("mo", np.clip(x, -1, 1))         # record my cleaned voice at full level, before the to-phone volume
        x = x * (state["m_vol"] / 100)
        if state["m_mute"]:
            x = x * 0
        x, self.lim_m = self.limit(x, self.lim_m)
        self.lv["mo"] = db(float(np.max(np.abs(x))))
        if state["sim_on"]:                       # simulator: my voice goes nowhere (never to the phone)
            out[:] = 0; z = np.zeros(frames, np.float32); rec.feed("ms", z); sess.feed("ms", z); sess.feed("the", z); self.ref_put(z); return
        if state["xl_b_on"] and not state["mode"]:  # T-734 Direction B: my own voice does not go to the phone, only the Hebrew voice
            tb = xl.take_b(frames)
            tb = np.zeros(frames, np.float32) if tb is None else tb * (state["m_vol"] / 100)   # same to-phone volume as my voice
            x = np.clip(tb, -1, 1).astype(np.float32); sess.feed("the", x); self.lv["mo"] = db(float(np.max(np.abs(x))))
        elif not state["mode"]:
            sess.feed("the", np.zeros(frames, np.float32))
        rec.feed("ms", x); self.ref_put(np.asarray(x, np.float32))
        if not state["mode"]: sess.feed("ms", x)
        out[:] = x[:, None]

    # --- streams -------------------------------------------------------------
    def start(self):
        with self.lock:
            self.stop_streams()
            if True:                            # always rescan: after a replug PortAudio's cached indices point at other devices
                try: sd._terminate(); sd._initialize()
                except Exception: pass
            bs = int(state["bs"])
            self.glitch.update(out_under=0, in_over=0, late=0, slow=0, max_gap=0.0, max_cb=0.0, cb_avg=0.0, last=0.0)
            for r in (self.phone_ring, self.mic_ring, self.side_ring):
                r.target = 2 * bs + FADE; r.fill = 0
            try:
                pi, po = find(state["dev_phone_in"], "input"), find(state["dev_phone_out"], "output")
                mi, mo = find(state["dev_mic_in"], "input"), find(state["dev_mic_out"], "output")
                missing = [n for n, d in (("dev_phone_in", pi), ("dev_phone_out", po), ("dev_mic_in", mi), ("dev_mic_out", mo)) if d is None]
                if missing:                       # never fall back to the system default: it may loop my voice into my ears
                    raise RuntimeError("нет устройства: " + ", ".join(state[k] for k in missing))
                ch = lambda d: min(2, sd.query_devices(d)["max_output_channels"])
                def ratio(d):                     # devices at 16/24 kHz (Bluetooth headset mode) run natively, resampled to 48 kHz
                    r = int(sd.query_devices(d)["default_samplerate"])
                    return SR // r if (r < SR and SR % r == 0) else 1
                L = {"pi": ratio(pi), "po": ratio(po), "mi": ratio(mi), "mo": ratio(mo)}
                self.rates = {k: SR // v for k, v in L.items()}
                kw = lambda k: dict(samplerate=SR // L[k], blocksize=max(16, bs // L[k]), latency="low", dtype="float32")
                self.streams = [
                    sd.InputStream(device=pi, channels=1, callback=self.wrap_in(self.phone_in, L["pi"]), **kw("pi")),
                    sd.OutputStream(device=po, channels=ch(po), callback=self.wrap_out(self.phone_out, L["po"]), **kw("po")),
                    sd.InputStream(device=mi, channels=1, callback=self.wrap_in(self.mic_in, L["mi"]), **kw("mi")),
                    sd.OutputStream(device=mo, channels=ch(mo), callback=self.wrap_out(self.mic_out, L["mo"]), **kw("mo")),
                ]
                if L["mi"] == L["po"]:            # fast self-monitor needs one rate for mic and ears
                    rs = SR // L["po"]; self.hp_a = 1 / (1 + 2 * np.pi * 100 / rs)
                    self.streams.append(sd.Stream(device=(mi, po), channels=(1, ch(po)), samplerate=rs, blocksize=32,
                                                  latency="low", dtype="float32", callback=self.side_cb))
                self.nstreams = len(self.streams)
                for s in self.streams:
                    s.start()
                if self.nstreams == 5:
                    li, lo = self.streams[4].latency
                    self.side_lat = round((li + lo + 32 / (SR // L["po"])) * 1000, 1)
                self.error = ""
            except Exception as e:
                self.error = str(e)
        self.meet_sync()

    # --- meeting mode (T-734): room mic -> Direction A, my Hebrew voice -> a speaker; the phone path is untouched ---
    def meet_sync(self):
        for s_ in self.mstreams:
            try: s_.stop(); s_.close()
            except Exception: pass
        self.mstreams = []; self.merror = ""
        if not state.get("mode"):
            return
        try:
            mi, mo = find(state["dev_meet_in"], "input"), find(state["dev_meet_out"], "output")
            def ratio(d):
                r = int(sd.query_devices(d)["default_samplerate"])
                return SR // r if (r < SR and SR % r == 0) else 1
            Li, Lo = ratio(mi), ratio(mo); bs = 480
            self.mstreams = [
                sd.InputStream(device=mi, channels=1, samplerate=SR // Li, blocksize=bs // Li, latency="low", dtype="float32",
                               callback=self.wrap_in(self.room_in, Li)),
                sd.OutputStream(device=mo, channels=min(2, sd.query_devices(mo)["max_output_channels"]), samplerate=SR // Lo,
                                blocksize=bs // Lo, latency="low", dtype="float32", callback=self.wrap_out(self.room_out, Lo)),
            ]
            for s_ in self.mstreams: s_.start()
        except Exception as e:
            self.merror = str(e)

    def room_in(self, data, frames, t, st):
        x = data[:, 0].copy()
        if xl.inj is not None:
            ij = xl.inj_take(frames, "R")
            if ij is not None: x = x + ij
        self.lv["ri"] = db(float(np.max(np.abs(x)))); sess.feed("pi", x)
        y = self.rapm.run(x, 1, 0, 1)                   # WebRTC NS + high-pass, no AGC
        self.lv["ro"] = db(float(np.max(np.abs(y)))); sess.feed("po", y)
        xl.feed(y)

    def room_out(self, out, frames, t, st):
        tb = xl.take_b(frames) if state["xl_b_on"] else None
        x = np.zeros(frames, np.float32) if tb is None else np.clip(tb * (state["meet_vol"] / 100), -1, 1).astype(np.float32)
        sess.feed("the", x); sess.feed("ms", x)
        if state["xl_b_on"]:
            with self.mref_lock: self.mref = np.concatenate([self.mref, x])[-SR // 2:]
        out[:] = x[:, None]

    @staticmethod
    def wrap_in(cb, L):
        if L == 1:
            return cb
        up = Up(L)
        def f(data, frames, t, st):
            y = up.run(data[:, 0].astype(np.float64))
            cb(y[:, None], len(y), t, st)
        return f

    @staticmethod
    def wrap_out(cb, L):
        if L == 1:
            return cb
        downs = {}
        def f(out, frames, t, st):
            big = np.zeros((frames * L, out.shape[1]), np.float32)
            cb(big, frames * L, t, st)
            for c in range(out.shape[1]):
                d = downs.setdefault(c, Down(L)); out[:, c] = d.run(big[:, c].astype(np.float64))
        return f

    def stop_streams(self):
        for s_ in getattr(self, "mstreams", []):
            try: s_.stop(); s_.close()
            except Exception: pass
        self.mstreams = []
        for s in self.streams:
            try: s.stop(); s.close()
            except Exception: pass
        self.streams = []

    def latency(self):
        if len(self.streams) < 4:
            return 0, 0
        s = self.streams
        lp = (s[0].latency + s[1].latency + self.phone_ring.fill / SR) * 1000
        lp += SpecSub.DELAY / SR * 1000 + {2: 30, 3: 100}.get(state["p_nrmode"], 0)
        lm = (s[2].latency + s[3].latency + self.mic_ring.fill / SR) * 1000
        lm += SpecSub.DELAY / SR * 1000 + {2: 30, 3: 100}.get(state["m_nrmode"], 0)
        return round(lp), round(lm)


eng = Engine()


def setv(k, v):
    if k.startswith("dev_") or k == "sim_file":       # dev_meet_in / dev_meet_out too
        state[k] = str(v)
    else:
        lo, hi = LIMITS[k]; v = max(lo, min(hi, float(v)))
        state[k] = v if k in ("p_gain", "m_pre") else int(round(v))
    if k[2:] in ("low", "high", "eq_low", "eq_mid", "eq_high"):
        (eng.pc if k.startswith("p_") else eng.mc).rebuild()


def devices():
    ins, outs = [], []
    for d in sd.query_devices():
        if d["max_input_channels"] > 0: ins.append(d["name"])
        if d["max_output_channels"] > 0: outs.append(d["name"])
    return {"in": sorted(set(ins)), "out": sorted(set(outs))}


HTML = r"""<!doctype html><html lang=ru><meta charset=utf-8><title>Звонок — панель v3</title>
<style>body{font:17px -apple-system,sans-serif;max-width:720px;margin:20px auto;padding:0 12px;background:#1e1e1e;color:#eee}
h3{margin:26px 0 6px;border-bottom:1px solid #555}.row{margin:12px 0}label{display:block;margin-bottom:4px}
input[type=range]{width:100%}select{font-size:16px;width:100%}
button{font-size:16px;padding:7px 12px;border-radius:8px;border:2px solid #aaa;background:#333;color:#fff;margin:4px 6px 4px 0}
button.on{background:#2b5d2b}.bar{height:14px;background:#333;border-radius:4px;overflow:hidden}
.bar div{height:100%;background:#9ad;width:0}small{color:#aaa}</style>
<h2>Звонок: панель звука v3</h2><p id=st>…</p>
<div><button onclick="act('/restart')">Перезапустить звук</button><button onclick="if(confirm('Сбросить все настройки к нейтральным?'))act('/reset')">Сбросить всё к нейтральному</button></div>
<div id=ui></div>
<h3>Уровни (пик, dBFS)</h3>
<div class=row><label>С телефона: <b id=l_pi></b></label><div class=bar><div id=b_pi></div></div></div>
<div class=row><label>В наушники: <b id=l_po></b></label><div class=bar><div id=b_po></div></div></div>
<div class=row><label>Мой микрофон: <b id=l_mi></b></label><div class=bar><div id=b_mi></div></div></div>
<div class=row><label>В телефон: <b id=l_mo></b></label><div class=bar><div id=b_mo></div></div></div>
<script>
const off=v=>v?v+' Гц':'выкл', hi=v=>v>8000?'выкл':(v/1000).toFixed(1)+' кГц', dbf=v=>(v>0?'+':'')+v+' дБ', pc=v=>v+'%';
const S=[
 ['h','Собеседник → мои уши'],
 ['p_gain','Громкость',0,20,0.5,v=>v+'×'],['p_low','Срез низа (гул)',0,300,10,off],['p_high','Срез верха (шипение)',2000,8100,100,hi],
 ['p_eq_low','Эквалайзер: низ (250 Гц)',-12,12,1,dbf],['p_eq_mid','Эквалайзер: середина (1 кГц)',-12,12,1,dbf],['p_eq_high','Эквалайзер: верх (4 кГц)',-12,12,1,dbf],
 ['t','p_hum','Подавить гул 50 Гц (и 100/150/200)'],['b','p','🎙 Запомнить шум (3 с тишины)'],['t','p_ss_on','Вычитать запомненный шум'],['p_ss','Вычитание: сила',0,200,10,pc],['p_ssfloor','Вычитание: пол (меньше — тише фон, но «бульканье»)',-40,0,1,v=>v+' дБ'],['t','p_gon','Гейт: тишина в паузах'],['p_gth','Гейт: порог',-80,-20,1,v=>v+' dBFS'],['p_gdep','Гейт: глубина',-60,0,1,v=>v+' дБ'],['g','p'],['s','p_nrmode','Шумоподавление: вид',['выкл','простое (глушит паузы)','RNNoise (нейросеть, +30 мс)','DeepFilterNet (нейросеть, +100 мс)']],['p_dfn','DeepFilterNet: предел подавления',6,100,2,v=>v>=100?'без предела':v+' дБ'],['p_rnmix','RNNoise: сила',0,100,5,pc],['p_nr','Простое шумоподавление: сила',0,100,5,v=>v?v+'%':'выкл'],['p_gate','Шумоподавление: порог — тише этого считается шумом',-80,-30,1,v=>v+' dBFS'],
 ['p_comp','Автогромкость (компрессор): сила',0,100,5,v=>v?v+'%':'выкл'],['p_bal','Баланс',-100,100,10,v=>v==0?'по центру':v<0?'левее на '+(-v)+'%':'правее на '+v+'%'],
 ['t','p_lim','Ограничитель от перегрузки'],['t','p_mute','Выключить звук собеседника (mute)'],
 ['h','Мой голос → телефон'],
 ['m_vol','Громкость в телефон',0,50,1,pc],['m_pre','Усиление микрофона',1,10,0.5,v=>v+'×'],['m_low','Срез низа',0,300,10,off],['m_high','Срез верха',2000,8100,100,hi],
 ['t','m_hum','Подавить гул 50 Гц (и 100/150/200)'],['b','m','🎙 Запомнить шум (3 с тишины)'],['t','m_ss_on','Вычитать запомненный шум'],['m_ss','Вычитание: сила',0,200,10,pc],['m_ssfloor','Вычитание: пол (меньше — тише фон, но «бульканье»)',-40,0,1,v=>v+' дБ'],['t','m_gon','Гейт: тишина в паузах'],['m_gth','Гейт: порог',-80,-20,1,v=>v+' dBFS'],['m_gdep','Гейт: глубина',-60,0,1,v=>v+' дБ'],['g','m'],['s','m_nrmode','Шумоподавление: вид',['выкл','простое (глушит паузы)','RNNoise (нейросеть, +30 мс)','DeepFilterNet (нейросеть, +100 мс)']],['m_dfn','DeepFilterNet: предел подавления',6,100,2,v=>v>=100?'без предела':v+' дБ'],['m_rnmix','RNNoise: сила',0,100,5,pc],['m_nr','Простое шумоподавление: сила',0,100,5,v=>v?v+'%':'выкл'],['m_gate','Шумоподавление: порог',-80,-30,1,v=>v+' dBFS'],
 ['m_comp','Компрессор: сила',0,100,5,v=>v?v+'%':'выкл'],['m_side','Слышать свой голос в наушниках',0,100,5,v=>v?v+'%':'выкл'],
 ['t','m_mute','Выключить мой микрофон (mute)'],
 ['h','Общее'],
 ['bs','Размер буфера: меньше — меньше задержка, больше — устойчивее (перезапуск звука)',64,2048,0,v=>v+' сэмплов = '+(v/48).toFixed(1)+' мс'],
 ['d','dev_phone_in','Вход с телефона','in'],['d','dev_phone_out','Выход в наушники','out'],['d','dev_mic_in','Мой микрофон','in'],['d','dev_mic_out','Выход в телефон','out'],
];
const BS=[64,128,256,512,1024,2048];let fmt={},tm={};
function send(k,v){clearTimeout(tm[k]);tm[k]=setTimeout(()=>fetch('/set?'+k+'='+encodeURIComponent(v)).then(r=>r.json()).then(show),k=='bs'?400:30)}
function act(u){fetch(u).then(r=>r.json()).then(s=>{show(s);for(const k in fmt){const e=document.getElementById(k);if(e)e.value=k=='bs'?BS.indexOf(s.bs):s[k]}})}
let h='';for(const r of S){
 if(r[0]=='h')h+='<h3>'+r[1]+'</h3>';
 else if(r[0]=='t')h+='<div class=row><button id='+r[1]+' onclick="send(\''+r[1]+'\',this.dataset.v==1?0:1)"></button> '+r[2]+'</div>';
 else if(r[0]=='b')h+='<div class=row><button class=act onclick="fetch(\'/noise?r='+r[1]+'\')">'+r[2]+'</button> <b id=prof_'+r[1]+'></b></div>';
 else if(r[0]=='g')h+='<div class=row>Состояние гейта: <b id=gate_'+r[1]+'></b></div>';
 else if(r[0]=='s')h+='<div class=row><label>'+r[2]+'</label><select id='+r[1]+' data-fixed=1 onchange="send(\''+r[1]+'\',this.value)">'+r[3].map((o,i)=>'<option value='+i+'>'+o+'</option>').join('')+'</select></div>';
 else if(r[0]=='d')h+='<div class=row><label>'+r[2]+' <small>(смена — перезапуск звука)</small></label><select id='+r[1]+' data-kind='+r[3]+' onchange="send(\''+r[1]+'\',this.value)"></select></div>';
 else{fmt[r[0]]=r[5];const bs=r[0]=='bs';h+='<div class=row><label>'+r[1]+': <b id=v_'+r[0]+'></b></label><input id='+r[0]+' type=range min='+(bs?0:r[2])+' max='+(bs?5:r[3])+' step='+(bs?1:r[4])+'></div>'}}
ui.innerHTML=h;
for(const k in fmt){const e=document.getElementById(k);e.oninput=()=>{const v=k=='bs'?BS[+e.value]:+e.value;document.getElementById('v_'+k).textContent=fmt[k](v);send(k,v)}}
let devs=null,first=true;
function lvl(id,v){document.getElementById('l_'+id).textContent=v<=-119?'тишина':v.toFixed(0)+(v>-1?' ПЕРЕГРУЗ':'');document.getElementById('b_'+id).style.width=Math.max(0,(v+60)/60*100)+'%'}
function show(s){
 if(s.devices&&!devs){devs=s.devices;for(const e of document.querySelectorAll('select[data-kind]'))e.innerHTML=devs[e.dataset.kind].map(n=>'<option>'+n+'</option>').join('')}
 for(const k in fmt){const e=document.getElementById(k);if(document.activeElement!==e||first)e.value=k=='bs'?BS.indexOf(s.bs):s[k];document.getElementById('v_'+k).textContent=fmt[k](k=='bs'?s.bs:+s[k])}
 for(const k of['p','m']){const c=s.clean[k];document.getElementById('prof_'+k).textContent=c.capturing?'⏺ записываю шум… молчите':c.prof?'профиль записан ✓ '+c.prof:'профиля нет ✗';
  document.getElementById('gate_'+k).textContent=s[k+'_gon']?(c.gate_open?'🔊 открыт':'🔇 закрыт'):'выкл'}
 for(const b of document.querySelectorAll('button[id]')){const v=s[b.id];b.dataset.v=v;b.textContent=v?'ВКЛ ✓':'ВЫКЛ ✗';b.className=v?'on':''}
 for(const e of document.querySelectorAll('select'))if(document.activeElement!==e)e.value=s[e.id];
 first=false;
 st.innerHTML=(s.error?'<b>ОШИБКА:</b> '+s.error+'<br>':'')+'Задержка: собеседник → уши <b>'+s.lat[0]+' мс</b>, мой голос → телефон <b>'+s.lat[1]+' мс</b>. RNNoise: '+(s.rn_ok?'есть, нагрузка ЦП '+s.rn_cpu+'%':'не загружен')+'. DeepFilterNet: '+(s.dfn.p.on||s.dfn.m.on?'работает, нагрузка '+(s.dfn.p.cpu+s.dfn.m.cpu)+'%, обрывы '+(s.dfn.p.under+s.dfn.m.under):'выкл')+'. Обрывы: собеседник '+s.rings.phone.under+'/'+s.rings.phone.over+', мой голос '+s.rings.mic.under+'/'+s.rings.mic.over+' (недобор/переполнение). Подгонка часов: '+(s.rings.phone.adj+s.rings.mic.adj)+'. Перегруз: '+s.clip_pct+'%. Сумма обрывов: '+s.under+'. '+(s.running?'Звук <b>работает</b>.':'Звук <b>ОСТАНОВЛЕН</b>.')+' <small>Настройки сохраняются сами.</small>';
 lvl('pi',s.lv.pi);lvl('po',s.lv.po);lvl('mi',s.lv.mi);lvl('mo',s.lv.mo)}
fetch('/state?dev=1').then(r=>r.json()).then(show);setInterval(()=>fetch('/state').then(r=>r.json()).then(show),300);
</script></html>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def j(self, extra=None):
        d = dict(state, lv=eng.lv, lat=eng.latency(), error=eng.error,
                 running=len(eng.streams) == getattr(eng, "nstreams", 5) and len(eng.streams) > 0 and all(s.active for s in eng.streams), rates=getattr(eng, "rates", {}),
                 under=eng.phone_ring.underruns + eng.mic_ring.underruns,
                 rings={k: {"under": r.underruns, "over": r.overflows, "adj": r.adjusts}
                        for k, r in (("phone", eng.phone_ring), ("mic", eng.mic_ring))},
                 clip_pct=round(100 * eng.clipped / max(1, eng.samples), 3), rn_ok=RN_LIB is not None,
                 rn_cpu=round(100 * sum(c.rn.cost for c in (eng.pc, eng.mc) if c.rn), 1),
                 sim=sim.info(),
                 side_lat=eng.side_lat, aec={"engine": "WebRTC AEC3"}, glitch={k: v for k, v in eng.glitch.items() if k != "last"},
                 has_backup=os.path.exists(os.path.join(HERE, "settings.backup.json")),
                 xl=xl.info(), meet={"on": bool(eng.mstreams), "err": eng.merror, "ri": eng.lv["ri"], "ro": eng.lv["ro"]},
                 rec={"on": rec.on, "file": rec.file, "secs": round(rec.secs if rec.on else rec.secs, 1), "level": rec.level},
                 clean={k: {"gate_open": c.gate2.open, "prof": c.ss.prof_time, "capturing": c.ss.cap is not None}
                        for k, c in (("p", eng.pc), ("m", eng.mc))},
                 dfn={k: {"on": c.dfn is not None and c.dfn.ok, "under": c.dfn.underruns if c.dfn else 0,
                          "cpu": round(100 * c.dfn.cost, 1) if c.dfn else 0} for k, c in (("p", eng.pc), ("m", eng.mc))})
        if extra: d.update(extra)
        b = json.dumps(d, ensure_ascii=False).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def records(self, path, q):
        if path == "/records":
            b = open(os.path.join(HERE, "records.html"), "rb").read(); self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        if path == "/api/records":
            out = []
            for f in os.listdir(HERE):
                if not (f.startswith("rec-") and f.endswith(".wav")) or f.endswith("-raw.wav"):
                    continue
                fp = os.path.join(HERE, f)
                try:
                    with wave.open(fp) as w: dur = w.getnframes() / w.getframerate(); ch = w.getnchannels()
                except Exception:
                    dur, ch = 0, 0
                out.append({"name": f, "t": os.path.getmtime(fp), "dur": round(dur, 1), "ch": ch,
                            "busy": rec.on and rec.file == f})
            out.sort(key=lambda r: r["t"], reverse=True)
            b = json.dumps(out).encode(); self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        name = os.path.basename(q.get("name", ""))
        fp = os.path.join(HERE, name)
        if q.get("reveal") and name.endswith(".wav") and os.path.isfile(fp):
            subprocess.Popen(["open", "-R", fp]); self.send_response(204); self.end_headers(); return
        if not (name.endswith(".wav") and os.path.isfile(fp)):
            self.send_response(404); self.end_headers(); return
        size = os.path.getsize(fp); start, end = 0, size - 1
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            a, _, z = rng[6:].partition("-"); start = int(a or 0); end = int(z) if z else size - 1
            self.send_response(206); self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", "audio/wav"); self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1)); self.end_headers()
        with open(fp, "rb") as f:
            f.seek(start); left = end - start + 1
            while left > 0:
                chunk = f.read(min(65536, left))
                if not chunk: break
                try: self.wfile.write(chunk)
                except Exception: return
                left -= len(chunk)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = dict(urllib.parse.parse_qsl(u.query))
        if u.path in ("/records", "/api/records", "/wav"):
            return self.records(u.path, q)
        if u.path == "/expert":                       # old page: everything is on the main page now
            self.send_response(302); self.send_header("Location", "/"); self.end_headers(); return
        if u.path == "/":
            b = open(os.path.join(HERE, "panel_simple.html"), "rb").read(); self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        elif u.path == "/state":
            self.j({"devices": devices(), "neutral": NEUTRAL} if q.get("dev") else None)
        elif u.path in ("/set", "/preset"):
            restart = False
            if u.path == "/preset":
                with open(os.path.join(HERE, "presets", "igor-2026-12-15.json")) as f:
                    q = {k: v for k, v in json.load(f).items() if not k.startswith("dev_")}
                restart = "bs" in q and float(q["bs"]) != float(state["bs"])
            for k, v in q.items():
                if k in NEUTRAL:
                    try:
                        setv(k, v); restart |= k in RESTART_KEYS
                    except Exception:
                        pass
            save(); xl.sync()
            if any(k in q for k in ("mode", "dev_meet_in", "dev_meet_out")) and not restart:
                eng.meet_sync()
            if restart:
                eng.start()
            self.j()
        elif u.path == "/savepreset":            # current settings become "my preset"; the old one is kept with a timestamp
            pf = os.path.join(HERE, "presets", "igor-2026-12-15.json")
            if os.path.exists(pf):
                shutil.copy2(pf, pf[:-5] + time.strftime(".before-%Y%m%d-%H%M%S.json"))
            with open(pf, "w") as f:
                json.dump(state, f, ensure_ascii=False, indent=1)
            self.j()
        elif u.path == "/undo":
            try:
                with open(os.path.join(HERE, "settings.backup.json")) as f:
                    old = json.load(f)
                restart = any(old.get(k) != state.get(k) for k in RESTART_KEYS)
                state.update({k: v for k, v in old.items() if k in NEUTRAL})
                eng.pc.rebuild(); eng.mc.rebuild(); save()
                if restart: eng.start()
            except Exception:
                pass
            self.j()
        elif u.path == "/reset":
            with open(os.path.join(HERE, "settings.backup.json"), "w") as f:
                json.dump(state, f, ensure_ascii=False, indent=1)
            state.clear(); state.update(NEUTRAL); eng.pc.rebuild(); eng.mc.rebuild(); save(); eng.start(); self.j()
        elif u.path == "/sim":
            try:
                if "file" in q: state["sim_file"] = os.path.basename(q["file"]); sim.load(state["sim_file"]); save()
                if q.get("cmd") == "play": sim.load(state["sim_file"]); sim.playing = True
                elif q.get("cmd") == "pause": sim.playing = False
                elif q.get("cmd") == "start": sim.pos = 0
                if "seek" in q and sim.data is not None: sim.pos = float(q["seek"]) * sim.sr % max(1, len(sim.data))
                err = ""
            except Exception as e:
                err = str(e)
            self.j({"sim_err": err})
        elif u.path == "/xldebug":                    # T-734 measurement switches
            if "swi" in q: sys.setswitchinterval(float(q["swi"]))
            if "mon" in q: xl.mon_on = q["mon"] == "1"
            self.j({"swi": sys.getswitchinterval(), "mon": xl.mon_on})
        elif u.path == "/xlintro":                    # «🔊 Сказать сейчас»
            xl.say_intro(now_button=True); self.j()
        elif u.path == "/xltest":
            try: xl.inject(q.get("file", "test-t734-he.wav"), float(q.get("peak", -30)), q.get("to", "A")); err = ""
            except Exception as e: err = str(e)
            self.j({"xltest_err": err})
        elif u.path == "/rec":
            if q.get("cmd") == "start": rec.start(q.get("what", "both"))
            elif q.get("cmd") == "stop": rec.stop()
            self.j()
        elif u.path == "/noise":
            (eng.pc if q.get("r") == "p" else eng.mc).ss.capture(3.0); self.j()
        elif u.path == "/restart":
            eng.start(); self.j()
        else:
            self.send_response(404); self.end_headers()


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)   # bind first: fails fast if port busy
    eng.start()

    def device_names():
        # fresh list from a child process: this process's PortAudio list is cached, and macOS silently
        # moves a stream to the system default device (HyperX) when its own device is unplugged
        try:
            out = subprocess.run([sys.executable, "-c", "import sounddevice as sd;print('\\n'.join('%s|%d|%d|%d' % (d['name'], d['max_input_channels'], d['max_output_channels'], d['default_samplerate']) for d in sd.query_devices()))"],
                                 capture_output=True, text=True, timeout=10).stdout
            return set(out.splitlines())
        except Exception:
            return None

    def watchdog():                          # device unplugged/replugged/turned off: reopen on the right device
        seen = device_names()
        while True:
            time.sleep(3)
            now = device_names()
            changed = now is not None and seen is not None and now != seen
            if now is not None: seen = now
            ok = len(eng.streams) == getattr(eng, "nstreams", 5) and len(eng.streams) > 0 and all(s.active for s in eng.streams)
            if changed:
                eng.stop_streams(); eng.error = "устройства переподключены, открываю заново"
            if changed or not ok:
                eng.start()
    threading.Thread(target=watchdog, daemon=True).start()
    xl.sync()
    print(f"panel v3 http://127.0.0.1:{PORT} error={eng.error!r}", flush=True)
    try:
        srv.serve_forever()
    finally:
        rec.stop(); xl.stop(); eng.stop_streams()
