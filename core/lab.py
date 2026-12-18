"""The sound lab (T-737, 18.12): per-session processing on the Mac that a client switches on and off live, for the
phone's «Звуковая лаборатория» screen. Nothing here runs unless the client sends a `lab` frame; a session without one
gets its audio untouched, as before.

client -> server
  {"t":"lab", "rnnoise":bool, "dfn":bool, "aec":bool, "pause":s|null, "join":s|null}   any field may be left out
  {"t":"lab_rec", "name":"...", "s":10}       the next `s` seconds of audio, as the recognizer gets it (after the Mac's
                                              processing), go to recordings/lab/<time>-<name>.wav (A/B probes)
server -> client
  {"t":"lab", "level_db":..., "peak_db":..., "clip_pct":..., "proc_ms":..., "on":[...], "rec":"name"|null,
   "dfn":null|"loading"|"failed: ...", "pause":s, "join":s}
                                              once a second while the lab is on: the audio after processing

The chain runs at 48 kHz: up ×3, echo cancellation (WebRTC AEC3, the reference is the BlueTTS voice this session sent
to the phone), RNNoise, DeepFilterNet3 (its own process, dry audio until it has loaded), down ×3. Each stage adds its
own latency (AEC 10 ms, RNNoise 30 ms, DFN 60 ms) only while it is on.
"""
import ctypes, os, re, subprocess, threading, time, wave

import numpy as np

import resamp

SR = 48000
HERE = os.path.dirname(os.path.abspath(__file__))
DFN_PY = os.path.expanduser(os.environ.get("TIRGUM_DFN_PY", "~/Dev/hebrew-live-models/tools/dfn-venv/bin/python"))
DFN_MODEL = os.path.expanduser(os.environ.get("TIRGUM_DFN_MODEL", "~/Dev/hebrew-live-models/denoise/DeepFilterNet3"))

try:
    from pyrnnoise import rnnoise as _rn
    RN_LIB = _rn.lib
except Exception:
    RN_LIB = None


def db(x):
    return float(20 * np.log10(x + 1e-9))


class RN:
    """RNNoise on 480-sample frames (48 kHz) with a FIFO: as in panel3.py."""
    F = 480

    def __init__(self):
        self.st = RN_LIB.rnnoise_create(None) if RN_LIB else None
        self.inq = np.zeros(0, np.float32); self.outq = np.zeros(self.F, np.float32); self.buf = np.zeros(self.F, np.float32)

    def run(self, x):
        if self.st is None: return x
        self.inq = np.concatenate([self.inq, x]); outs = [self.outq]
        while len(self.inq) >= self.F:
            self.buf[:] = self.inq[:self.F] * 32767.0
            RN_LIB.rnnoise_process_frame(ctypes.c_void_p(self.st), self.buf.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
                                         self.buf.ctypes.data_as(ctypes.POINTER(ctypes.c_float)))
            outs.append(self.buf / 32767.0); self.inq = self.inq[self.F:]
        q = np.concatenate(outs); y, self.outq = q[:len(x)].astype(np.float32), q[len(x):]
        return y


class DFN:
    """DeepFilterNet3 in dfn_worker.py (its own venv). Loads in a thread; until then (or if it fails) the audio goes dry."""
    HOP, L = 1920, 960

    def __init__(self, atten_db=100.0):
        self.atten = np.float32(atten_db); self.p = None; self.ok = False; self.err = ""
        self.inq = np.zeros(0, np.float32); self.outq = np.zeros(self.HOP + self.L, np.float32)
        threading.Thread(target=self._start, daemon=True).start()

    def _start(self):
        try:
            p = subprocess.Popen([DFN_PY, os.path.join(HERE, "dfn_worker.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, env=dict(os.environ, DFN_MODEL=DFN_MODEL))
            p.stdin.write(self.atten.tobytes() + np.zeros(self.HOP, np.float32).tobytes()); p.stdin.flush()
            if len(p.stdout.read(self.HOP * 4)) < self.HOP * 4: raise RuntimeError("dfn_worker gave nothing")
            self.p = p; self.ok = True
        except Exception as e:
            self.err = str(e)[:200]

    def run(self, x):
        if not self.ok or self.p.poll() is not None: return x
        self.inq = np.concatenate([self.inq, x]); outs = [self.outq]
        while len(self.inq) >= self.HOP:
            self.p.stdin.write(self.atten.tobytes() + self.inq[:self.HOP].astype(np.float32).tobytes()); self.p.stdin.flush()
            outs.append(np.frombuffer(self.p.stdout.read(self.HOP * 4), np.float32)); self.inq = self.inq[self.HOP:]
        q = np.concatenate(outs); y, self.outq = q[:len(x)], q[len(x):]
        return y.astype(np.float32)

    def close(self):
        if self.p is not None:
            try: self.p.stdin.close(); self.p.terminate()
            except Exception: pass


class Lab:
    """One session's processing; `run` takes and gives 16 kHz float32. The settings change from the event loop while
    `run` works in the pool: each is one attribute, read once per chunk."""
    def __init__(self, note, rec_dir):
        self.note, self.rec_dir = note, rec_dir
        self.rnnoise = self.dfn = self.aec = False
        self.active = False                                # a lab frame came: stats go out
        self.up = resamp.Up(3); self.down = resamp.Down(3)
        self._rn = None; self._dfn = None; self._aec = None
        self.ref = np.zeros(0, np.float32); self.ref_lock = threading.Lock()
        self.rec = None; self.rec_left = 0; self.rec_name = None
        self.peak = 0.0; self.sq = 0.0; self.n = 0; self.clip = 0; self.proc = 0.0; self.last_stat = time.time()

    def set(self, d):
        """A `lab` frame; returns the fields it changed (pause and join are for the caller: they belong to the phrases)."""
        self.active = True; changed = {}
        for k in ("rnnoise", "dfn", "aec"):
            if isinstance(d.get(k), bool) and d[k] != getattr(self, k): setattr(self, k, d[k]); changed[k] = d[k]
        if self.dfn and self._dfn is None: self._dfn = DFN()
        if self.aec and self._aec is None:
            from webaec import WebAEC
            self._aec = WebAEC()
        if self.rnnoise and self._rn is None: self._rn = RN()
        if changed: self.note(t="lab", **changed)
        return changed

    def voice(self, pcm16):
        """The BlueTTS voice sent to the phone: the echo canceller's reference, from now on."""
        with self.ref_lock: self.ref = np.concatenate([self.ref, pcm16.astype(np.float32) / 32768.0])[-16000 * 30:]

    def record(self, name, seconds):
        name = re.sub(r"[^A-Za-z0-9._=+-]", "_", str(name))[:120] or "probe"
        os.makedirs(self.rec_dir, exist_ok=True)
        if self.rec is not None: self.rec.close()
        path = os.path.join(self.rec_dir, time.strftime("%Y%m%d-%H%M%S") + f"-{name}.wav")
        self.rec = wave.open(path, "wb"); self.rec.setnchannels(1); self.rec.setsampwidth(2); self.rec.setframerate(16000)
        self.rec_left = int(max(1, min(60, float(seconds))) * 16000); self.rec_name = name
        self.note(t="lab_rec", name=name, path=os.path.basename(path), s=self.rec_left / 16000)

    def run(self, x):
        t0 = time.perf_counter()
        if self.rnnoise or self.dfn or self.aec:
            y = self.up.run(x)
            if self.aec and self._aec is not None:
                with self.ref_lock: r, self.ref = self.ref[:len(x)], self.ref[len(x):]
                if len(r) < len(x): r = np.concatenate([r, np.zeros(len(x) - len(r), np.float32)])
                y = self._aec.run(y, np.repeat(r, 3))
            if self.rnnoise and self._rn is not None: y = self._rn.run(y)
            if self.dfn and self._dfn is not None: y = self._dfn.run(y)
            x = self.down.run(y)
        else:
            self.up.run(x); self.down.run(np.zeros(len(x) * 3, np.float32))   # keep their history, no clicks when switched on
        self.proc += time.perf_counter() - t0
        if self.active:
            a = np.abs(x); self.peak = max(self.peak, float(a.max(initial=0))); self.sq += float(np.sum(x.astype(np.float64) ** 2))
            self.n += len(x); self.clip += int(np.sum(a >= 0.999))
        if self.rec is not None:
            k = min(self.rec_left, len(x))
            self.rec.writeframes((np.clip(x[:k], -1, 1) * 32767).astype("<i2").tobytes()); self.rec_left -= k
            if self.rec_left <= 0: self.rec.close(); self.rec = None; self.note(t="lab_rec_end", name=self.rec_name); self.rec_name = None
        return x

    def stat(self):
        """Once a second while the lab is on, else None."""
        now = time.time()
        if not self.active or now - self.last_stat < 1.0 or self.n == 0: return None
        audio_s = self.n / 16000
        ev = {"t": "lab", "level_db": round(db(np.sqrt(self.sq / self.n)), 1), "peak_db": round(db(self.peak), 1),
              "clip_pct": round(100 * self.clip / self.n, 2), "proc_ms": round(1000 * self.proc / audio_s / 10, 1),
              "on": [k for k in ("aec", "rnnoise", "dfn") if getattr(self, k)], "rec": self.rec_name,
              "dfn": "loading" if self.dfn and self._dfn is not None and not self._dfn.ok and not self._dfn.err
              else (f"failed: {self._dfn.err}" if self._dfn is not None and self._dfn.err else None)}
        self.peak = self.sq = 0.0; self.n = self.clip = 0; self.proc = 0.0; self.last_stat = now
        return ev

    def close(self):
        if self.rec is not None: self.rec.close(); self.rec = None
        if self._dfn is not None: self._dfn.close()
