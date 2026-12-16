#!/usr/bin/env python3
"""Tirgum core server (stage 1): phones and browsers send Hebrew speech over the tailnet, the Mac answers with text.

Clients connect to ws://127.0.0.1:8770/ws through Tailscale Serve (https on the tailnet only, never Funnel).

client -> server
  binary frame : PCM signed 16-bit little-endian, 16 kHz, mono (any length; 100 ms is typical)
  text frame   : {"t":"hello", "device":"pixel", "mode":"call"|"meeting"}   (first, optional)
                 {"t":"ping", "c":<client ms>}                               (echoed back as pong)
server -> client (JSON text frames)
  {"t":"ready", "session":id, "mt_device":...}     models loaded, audio is welcome
  {"t":"busy", "msg":...}                           no room for one more session (memory or the session limit)
  {"t":"hb", "ts":epoch}                            once a second: the Mac is alive
  {"t":"pong", "c":<client ms>}
  {"t":"partial", "he":...}                         the Hebrew heard so far ("" clears it)
  {"t":"final", "id":n, "he":..., "ru":..., "t_voice_end":epoch, "t_ru":epoch}
  {"t":"err", "msg":...}

Models are loaded once and shared by every session (one Hebrew recognizer, one NLLB translator); each session has
its own recognizer stream. Every session is recorded (16 kHz WAV + JSONL transcript) under recordings/, which is
never committed.

Access: only requests that Tailscale Serve marks with a Tailscale-User-Login listed in TIRGUM_ALLOW
(comma-separated) or in allow.txt next to this file. `--dev` also lets in requests without the header (tests on
the Mac itself).
"""
import argparse, asyncio, collections, concurrent.futures, http, itertools, json, os, re, subprocess, sys, threading, time, wave

import numpy as np
import websockets
from websockets.asyncio.server import serve

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import xl_worker  # noqa: E402  (shares the recognizer settings, MT and the pause detector with the panel)

PORT = int(os.environ.get("TIRGUM_PORT", "8770"))
MAX_SESSIONS = int(os.environ.get("TIRGUM_MAX_SESSIONS", "4"))
MIN_FREE_MB = int(os.environ.get("TIRGUM_MIN_FREE_MB", "600"))     # refuse a new session below this much free memory
REC_DIR = os.path.join(HERE, "recordings")
RATE = 16000


def allowlist():
    names = {s.strip().lower() for s in os.environ.get("TIRGUM_ALLOW", "").split(",") if s.strip()}
    p = os.path.join(HERE, "allow.txt")
    if os.path.isfile(p):
        with open(p) as f:
            names |= {s.strip().lower() for s in f if s.strip() and not s.startswith("#")}
    return names


def free_mb():
    """Free + inactive + purgeable memory (macOS vm_stat); None where it cannot be read."""
    try:
        out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=2).stdout
        page = int(re.search(r"page size of (\d+)", out).group(1))
        n = sum(int(re.search(rf"{k}:\s+(\d+)", out).group(1)) for k in ("Pages free", "Pages inactive", "Pages purgeable"))
        return n * page // (1 << 20)
    except Exception:
        return None


class Models:
    """Loaded once, in the background, so the server answers (with "loading") right after start."""
    def __init__(self):
        self.ready = threading.Event(); self.err = ""; self.rec = None; self.mt = None
        self.asr_lock = threading.Lock(); self.mt_lock = threading.Lock()
        threading.Thread(target=self.load, daemon=True).start()

    def load(self):
        try:
            t = time.time()
            self.rec = xl_worker.he_recognizer(); self.mt = xl_worker.MT()
            print(f"models ready in {time.time() - t:.1f}s, MT on {self.mt.device}", flush=True)
            self.ready.set()
        except Exception as e:
            self.err = str(e); print(f"models failed: {e}", flush=True)

    def translate(self, he):
        with self.mt_lock:
            return self.mt(he, "he", "ru")


MODELS = None
POOL = concurrent.futures.ThreadPoolExecutor(max_workers=4)
SESSIONS = {}
IDS = itertools.count(1)


class Session:
    """One client: its own recognizer stream, pause detector, recording; the same logic as the panel's direction A."""
    def __init__(self, sid, device, mode, send):
        self.sid, self.device, self.mode, self.send = sid, device, mode, send
        self.s = MODELS.rec.create_stream(); self.pz = xl_worker.Pause(); self.last = ""; self.n = 0
        self.t0 = time.time(); self.samples = 0
        os.makedirs(REC_DIR, exist_ok=True)
        base = os.path.join(REC_DIR, time.strftime("%Y%m%d-%H%M%S") + f"-{re.sub(r'[^A-Za-z0-9_-]', '', device)[:24] or 'dev'}-{sid}")
        self.wav = wave.open(base + ".wav", "wb"); self.wav.setnchannels(1); self.wav.setsampwidth(2); self.wav.setframerate(RATE)
        self.log = open(base + ".jsonl", "w", encoding="utf-8")
        self.note(t="start", device=device, mode=mode)

    def note(self, **d):
        d.setdefault("ts", time.time()); self.log.write(json.dumps(d, ensure_ascii=False) + "\n"); self.log.flush()

    def audio(self, pcm):
        """Runs in the pool (never two at once for one session): recognize, return events to send."""
        self.wav.writeframes(pcm); self.samples += len(pcm) // 2
        y = np.frombuffer(pcm, "<i2").astype(np.float32) / 32768.0
        rec, out = MODELS.rec, []
        self.pz.step(y, time.time())
        with MODELS.asr_lock:
            self.s.accept_waveform(RATE, y)
            while rec.is_ready(self.s): rec.decode_stream(self.s)
            txt = rec.get_result(self.s).strip()
        if txt != self.last:
            self.last = txt; out.append({"t": "partial", "he": txt})
        if self.pz.ended():                         # pause: flush the 1.28 s chunk now (as the panel does)
            with MODELS.asr_lock:
                self.s.accept_waveform(RATE, np.zeros(int(1.3 * RATE), np.float32))
                while rec.is_ready(self.s): rec.decode_stream(self.s)
                final = rec.get_result(self.s).strip(); self.s = rec.create_stream()
            out += self.finalize(final); self.last = ""; self.pz.spoke = False
        elif rec.is_endpoint(self.s):
            if self.pz.spoke: out += self.finalize(txt)
            else:
                self.pz.voiced_s = 0.0
                if self.last: out.append({"t": "partial", "he": ""})
            with MODELS.asr_lock: rec.reset(self.s)
            self.last = ""; self.pz.spoke = False
        return out

    def finalize(self, he):
        enough, self.pz.voiced_s = self.pz.voiced_s >= xl_worker.MIN_SPEECH_S, 0.0
        out = [{"t": "partial", "he": ""}]
        if he and enough:
            self.n += 1; t_voice = self.pz.t_voice
            ru = MODELS.translate(he)
            ev = {"t": "final", "id": self.n, "he": he, "ru": ru, "t_voice_end": t_voice, "t_ru": time.time()}
            self.note(**ev); out.append(ev)
        return out

    def close(self):
        self.note(t="stop", audio_s=self.samples / RATE)
        self.wav.close(); self.log.close()


async def handler(ws):
    sid = next(IDS)
    sendq = asyncio.Queue()

    async def send_json(d):
        try: await ws.send(json.dumps(d, ensure_ascii=False))
        except websockets.ConnectionClosed: pass

    if not MODELS.ready.is_set():
        await send_json({"t": "loading"})
        while not MODELS.ready.is_set():
            if MODELS.err:
                await send_json({"t": "err", "msg": f"models: {MODELS.err}"}); return
            await asyncio.sleep(0.2)
    free = free_mb()
    if len(SESSIONS) >= MAX_SESSIONS or (free is not None and free < MIN_FREE_MB):
        why = f"на Маке уже {len(SESSIONS)} сессий" if len(SESSIONS) >= MAX_SESSIONS else f"на Маке мало памяти ({free} МБ свободно)"
        await send_json({"t": "busy", "msg": why}); await ws.close(); return

    device, mode = ws.request.headers.get("X-Tirgum-Device", "client"), "call"
    sess = None; loop = asyncio.get_running_loop(); pending = collections.deque(); busy = False

    async def heartbeat():
        while True:
            await send_json({"t": "hb", "ts": time.time(), "sessions": len(SESSIONS)}); await asyncio.sleep(1.0)

    async def pump():
        """Recognize the audio in order, one chunk job at a time; a backlog over 3 s is dropped, not kept."""
        nonlocal busy
        while pending:
            if len(pending) > 30:
                dropped = len(pending) - 1
                for _ in range(dropped): pending.popleft()
                sess.note(t="dropped", chunks=dropped)
            pcm = pending.popleft()
            for ev in await loop.run_in_executor(POOL, sess.audio, pcm): await send_json(ev)
        busy = False

    hb = asyncio.create_task(heartbeat())
    try:
        async for msg in ws:
            if isinstance(msg, (bytes, bytearray)):
                if sess is None:
                    sess = Session(sid, device, mode, send_json); SESSIONS[sid] = sess
                    print(f"session {sid} {device} {mode} start", flush=True)
                pending.append(bytes(msg[: len(msg) // 2 * 2]))
                if not busy:
                    busy = True; asyncio.create_task(pump())
                continue
            try: d = json.loads(msg)
            except ValueError: continue
            if d.get("t") == "ping": await send_json({"t": "pong", "c": d.get("c")})
            elif d.get("t") == "hello":
                device = str(d.get("device", device))[:40]; mode = d.get("mode", mode) if d.get("mode") in ("call", "meeting") else mode
                await send_json({"t": "ready", "session": sid, "mt_device": MODELS.mt.device})
    except websockets.ConnectionClosed:
        pass
    finally:
        hb.cancel()
        if sess is not None:
            SESSIONS.pop(sid, None)
            while busy: await asyncio.sleep(0.05)
            sess.close(); print(f"session {sid} stop, {sess.samples / RATE:.0f}s audio", flush=True)


def make_gate(dev):
    allowed = allowlist()
    print(f"allowlist: {len(allowed)} login(s){' + requests without the header (--dev)' if dev else ''}", flush=True)

    def gate(conn, req):
        if req.path == "/health":
            body = json.dumps({"ok": MODELS.ready.is_set(), "err": MODELS.err, "sessions": len(SESSIONS), "free_mb": free_mb()})
            return conn.respond(http.HTTPStatus.OK, body + "\n")
        if req.path != "/ws":
            return conn.respond(http.HTTPStatus.NOT_FOUND, "not found\n")
        login = (req.headers.get("Tailscale-User-Login") or "").strip().lower()
        if login and login in allowed: return None
        if not login and dev: return None
        print(f"refused: login={login or '-'}", flush=True)
        return conn.respond(http.HTTPStatus.FORBIDDEN, "forbidden\n")
    return gate


async def main(dev):
    global MODELS
    MODELS = Models()
    async with serve(handler, "127.0.0.1", PORT, process_request=make_gate(dev), max_size=1 << 20, ping_interval=None):
        print(f"tirgum core ws://127.0.0.1:{PORT}/ws", flush=True)
        await asyncio.Future()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--dev", action="store_true", help="also allow requests without Tailscale-User-Login")
    asyncio.run(main(ap.parse_args().dev))
