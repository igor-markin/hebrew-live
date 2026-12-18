#!/usr/bin/env python3
"""Tirgum core server (stage 1): phones and browsers send Hebrew speech over the tailnet, the Mac answers with text.

Clients connect to ws://127.0.0.1:8770/ws through Tailscale Serve (https on the tailnet only, never Funnel).

client -> server
  binary frame : PCM signed 16-bit little-endian, 16 kHz, mono (any length; 100 ms is typical)
  text frame   : {"t":"hello", "device":"pixel", "mode":"call"|"meeting", "other_gender":"m"|"f"|null}   (first, optional)
                 hello may carry "voice": {"f": "emma", "m": "adam"} (BlueTTS stock voices): each final's Russian is then
                 read aloud and sent as {"t":"voice", "id":n, "sr":16000, "pcm":<base64 int16>} (17.12). Since 18.12
                 Silero reads it (xenia / aidar by the other side's gender) and the names only pick the BlueTTS voice
                 used with TIRGUM_RU_VOICE=blue or when Silero fails (silero_tts.py)
                 {"t":"gender", "other":"m"|"f"|null}                        (any time, optional)
                 {"t":"ping", "c":<client ms>}                               (echoed back as pong)
                 {"t":"lab", ...}, {"t":"lab_rec", ...}                      the sound lab (lab.py, 18.12): processing on the
                                                                             Mac, pause and join switched live; A/B probes
server -> client (JSON text frames)
  {"t":"ready", "session":id, "mt_device":...}     models loaded, audio is welcome
  {"t":"busy", "msg":...}                           no room for one more session (memory or the session limit)
  {"t":"hb", "ts":epoch}                            once a second: the Mac is alive
  {"t":"pong", "c":<client ms>}
  {"t":"partial", "he":..., "ru":...}               the open phrase: its Hebrew heard so far ("" clears it) and its
                                                    draft translation (new in 0.2: "ru"; may be "")
  {"t":"final", "id":n, "he":..., "ru":..., "t_voice_end":epoch, "t_ru":epoch, "reason":..., "state":..., "audio_s":[a, b]}
                                                    a phrase is over: shown once, as a line, never changed after
                                                    (with "asr": "whisper" also "he_draft": zipformer's Hebrew)
  {"t":"card", "id":n, "he":..., "ru":..., "closed":bool, "final":bool, "reason":..., "state":...}
                                                    (new, optional) the phrase `id` as it is now, every time its Hebrew
                                                    or its translation changes; "final": true comes with its `final`;
                                                    a closed one carries "lag": s since its last word reached the Mac
  {"t":"lab", ...}                                  once a second after a client's `lab` frame: see lab.py
  {"t":"err", "msg":...}

Phrases (phrases.py, append_live.py): the logic of Hebrew Live for Android 0.35.0's live screen, moved to the Mac. The
Hebrew comes word by word; a phrase (card) ends at a sentence end, at a pause, at a comma after 5 s of speech, or at
8 s anyway, so long speech without pauses is cut into phrases of 5–8 s. While a phrase grows its open sentence is
translated again at clause ends and when its first untranslated word has waited 3 s (the draft, in `partial` and
`card`); a closed phrase gets its final translation and one `final`. A client that knows only `partial` (the Hebrew)
and `final` (one line each) keeps working: `ru` in partial and the `card` events are new and may be ignored.

The other side's gender (new, optional): in a call the Russian of «я» and of the past tense follows the gender of
the one speaking. By default the server guesses it from the Hebrew («אני מתקשרת») and keeps its first guess. A client
can set it with "other_gender" in hello or with a `gender` frame: "m" or "f" pins it for the next translations (the
Hebrew guess no longer changes it; a phrase whose own Hebrew shows the gender, «אני מתקשר», still follows its Hebrew, as
on the phone); null goes back to the guess. Phrases
already translated are not translated again. Each change is logged in the session's JSONL. A client that sends
nothing gets the guess, as before.

`reason`: why the phrase closed ("sentence", "silence", "pause", "clause", "length", "stopped"); `state`: its final pass
("same", "replaced", "kept", "skipped"). `t_voice_end`: when the audio of its last word reached the Mac.

Translation: Firefox's translator (Bergamot, Mozilla's tiny he→en then en→ru, mt_bergamot.py), with the phone's
number, menu, gender and dictionary rules (translator_text.py, terms.py, gender.py); TIRGUM_MT=nllb takes NLLB
(CTranslate2) instead. Models are loaded once and shared by every session (one Hebrew recognizer, one translator); each
session has its own recognizer stream and phrases. A phrase that looks Russian or English (foreign.py: Parakeet and
word lists from setup-translator.sh; TIRGUM_FOREIGN=0 turns it off) is heard again and shown as said. With
TIRGUM_FINAL_ASR=whisper every closed phrase is heard again by Whisper turbo (final_asr.py, its own process on the GPU, one
queue for all sessions) before its last `card` and its `final`; its text and translation replace the zipformer's when the
checks pass, and such events carry "asr": "whisper" (new, optional). Every session is recorded (16 kHz WAV + JSONL: the phrases, their
calls and final passes) under recordings/, which is never committed.

The admin page (admin.py): /admin on the same port, status, pause/restart/stop, settings (server.env) and the recorded
calls, for the same allowlist (the header is needed there even with --dev).

Access: only requests that Tailscale Serve marks with a Tailscale-User-Login listed in TIRGUM_ALLOW
(comma-separated) or in allow.txt next to this file. `--dev` also lets in requests without the header (tests on
the Mac itself).
"""
import argparse, asyncio, base64, collections, concurrent.futures, http, itertools, json, os, re, subprocess, sys, threading, time, wave

import numpy as np
import websockets
from websockets.asyncio.server import serve

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import xl_worker  # noqa: E402  (shares the recognizer settings, MT and the pause detector with the panel)
import admin, clause_mt, final_asr, foreign, lab, phrases, terms  # noqa: E402

PORT = int(os.environ.get("TIRGUM_PORT", "8770"))
MAX_SESSIONS = int(os.environ.get("TIRGUM_MAX_SESSIONS", "4"))
MIN_FREE_MB = int(os.environ.get("TIRGUM_MIN_FREE_MB", "600"))     # refuse a new session below this much free memory
FINAL_ASR = os.environ.get("TIRGUM_FINAL_ASR", "").strip().lower()   # "whisper": Whisper's final pass (final_asr.py); off by default
FINAL_MIN_FREE_MB = int(os.environ.get("TIRGUM_FINAL_MIN_FREE_MB", "3000"))   # Whisper turbo takes about 2.5 GB
FINAL_MT = os.environ.get("TIRGUM_FINAL_MT", "").strip().lower()     # "hymt": the final translation with Hy-MT3, "gemma": with Gemma 4 E4B on LiteRT (final_mt.py); off by default
FINAL_MT_ON = ("hymt", "milmmt", "gemma")    # "milmmt", the earlier final translator's value, turns Hy-MT3 on: saved settings keep working
FINAL_MT_MIN_FREE_MB = int(os.environ.get("TIRGUM_FINAL_MT_MIN_FREE_MB", "3000"))   # Hy-MT3 1.8B 6-bit takes about 1.6 GB; a margin stays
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
        self.ready = threading.Event(); self.err = ""; self.rec = None; self.translator = None; self.mt_name = ""; self.foreign = None
        self.final = None; self.final_info = "off"; self.final_mt = None; self.final_mt_info = "off"
        self.asr_lock = threading.Lock(); self.mt_lock = threading.Lock()
        threading.Thread(target=self.load, daemon=True).start()

    def load(self):
        try:
            t = time.time()
            self.rec = phrases.recognizer()
            dictionary = terms.Terms.load()
            want = os.environ.get("TIRGUM_MT", "bergamot")
            import mt_bergamot
            if want == "bergamot" and mt_bergamot.available():
                engine = mt_bergamot.Bergamot().translate_batch; self.mt_name = "bergamot"
            else:
                if want == "bergamot": print("bergamot not found (libbergamot_c.dylib, models/bergamot): NLLB", flush=True)
                nllb = xl_worker.MT(); self.mt_name = f"nllb-{nllb.device}"

                def engine(texts, src, dst):
                    with self.mt_lock: return [nllb(x, src, dst) for x in texts]
            self.load_final_mt()
            self.translator = clause_mt.Translator(engine, dictionary, self.mt_name, final=self.final_mt)
            lex = foreign.Lexicon.load() if os.environ.get("TIRGUM_FOREIGN", "1") != "0" else None
            if lex and os.path.isdir(os.path.join(xl_worker.M, "parakeet")):
                self.foreign = foreign.Check(xl_worker.ru_recognizer(), lex, threading.Lock())
            self.load_final()
            print(f"models ready in {time.time() - t:.1f}s, MT {self.mt_name}, dictionary {dictionary.info()}, "
                  f"foreign check {'on' if self.foreign else 'off'}, final asr {self.final_info}, final mt {self.final_mt_info}", flush=True)
            self.ready.set()
        except Exception as e:
            self.err = str(e); print(f"models failed: {e}", flush=True)


    def load_final_mt(self):
        """Hy-MT3 (TIRGUM_FINAL_MT=hymt) or Gemma 4 E4B on LiteRT (=gemma) for the final translations, only with enough free
        memory; Bergamot otherwise."""
        if FINAL_MT in ("", "0", "off", "none"): return
        if FINAL_MT not in FINAL_MT_ON:
            self.final_mt_info = f"off (TIRGUM_FINAL_MT={FINAL_MT!r}: only 'hymt' and 'gemma' are known)"; return
        free = free_mb()
        if free is not None and free < FINAL_MT_MIN_FREE_MB:
            self.final_mt_info = f"off ({free} MB free < {FINAL_MT_MIN_FREE_MB})"; return
        try:
            import final_mt
            self.final_mt = final_mt.FinalMt(engine="gemma" if FINAL_MT == "gemma" else "hymt")
            self.final_mt_info = f"on ({self.final_mt.name} {os.path.basename(self.final_mt.model.rstrip('/'))}, loaded in {self.final_mt.load_s}s)"
        except Exception as e:
            self.final_mt = None; self.final_mt_info = f"off ({e})"

    def load_final(self):
        """Whisper's final pass, only with TIRGUM_FINAL_ASR=whisper and enough free memory; without it the server works as before."""
        if FINAL_ASR in ("", "0", "off", "none"): return
        if FINAL_ASR != "whisper":
            self.final_info = f"off (TIRGUM_FINAL_ASR={FINAL_ASR!r}: only 'whisper' is known)"; return
        free = free_mb()
        if free is not None and free < FINAL_MIN_FREE_MB:
            self.final_info = f"off ({free} MB free < {FINAL_MIN_FREE_MB})"; return
        try:
            self.final = final_asr.FinalAsr()
            self.final_info = (f"on (whisper {os.path.basename(self.final.model.rstrip('/'))}, loaded in {self.final.load_s}s, "
                               f"min speech {self.final.min_speech}s, max cer {self.final.max_cer})")
        except Exception as e:
            self.final = None; self.final_info = f"off ({e})"


MODELS = None
ADMIN = None                                       # admin.Admin: /admin, pause, restart, stop
POOL = concurrent.futures.ThreadPoolExecutor(max_workers=4)
VOICE_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=1)


class TtsWorker:
    """The translation read in Russian by a TTS worker in its own Python (`script --serve`), for a client that asks for
    it in hello ("voice": {...}); started at the first such client, one queue for all (BlueTTS 17.12, Silero 18.12).
    The worker answers {"id", "pcm": base64 int16 16 kHz} per line. After a failure it stays off until a restart."""
    def __init__(self, name, script, py_var, py_default, env=None):
        self.name, self.script, self.py_var, self.py_default, self.env = name, script, py_var, py_default, env or {}
        self.p = None; self.lock = threading.Lock(); self.dead = ""

    def _start(self):
        py = os.environ.get(self.py_var) or os.path.expanduser(self.py_default)
        self.p = subprocess.Popen([py, os.path.join(HERE, self.script), "--serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, bufsize=1, env=dict(os.environ, **self.env))
        while True:
            line = self.p.stdout.readline()
            if not line: raise RuntimeError(f"{self.script} did not start")
            if json.loads(line).get("t") == "ready": return

    def say(self, text, voice):
        """PCM 16 kHz as base64, or None."""
        with self.lock:
            if self.dead: return None
            try:
                if self.p is None or self.p.poll() is not None: self._start()
                self.p.stdin.write(json.dumps({"id": 1, "text": text, "voice": voice, "lang": "ru"}, ensure_ascii=False) + "\n")
                self.p.stdin.flush()
                while True:
                    line = self.p.stdout.readline()
                    if not line: raise RuntimeError(f"{self.script} stopped")
                    j = json.loads(line)
                    if j.get("id") == 1:                              # {"err"} for one phrase: no voice, still on
                        if j.get("err"): print(f"{self.name} voice: {j['err'][:200]}", flush=True)
                        return j.get("pcm")
            except Exception as e:
                self.dead = str(e)[:200]; print(f"{self.name} voice off: {self.dead}", flush=True); return None


BLUE = TtsWorker("blue", "blue_tts.py", "BLUE_PY", "~/Dev/assistant/.venv/bin/python", {"BLUE_THREADS": "2"})
# Silero v5_6_ru (T-737, 18.12): Igor's choice for the Russian voice; CC BY-NC 4.0, non-commercial use only
SILERO = TtsWorker("silero", "silero_tts.py", "SILERO_PY", "~/Dev/assistant/.venv-silero/bin/python", {"SILERO_THREADS": "2"})
RU_VOICE = os.environ.get("TIRGUM_RU_VOICE", "silero")           # "silero" (default) or "blue" (the voice of 17.12)
SILERO_VOICE = {"f": os.environ.get("TIRGUM_SILERO_F", "xenia"), "m": os.environ.get("TIRGUM_SILERO_M", "aidar")}


def ru_voice(text, gender, voices):
    """The Russian `text` read in the voice for `gender` ("f"/"m"): Silero, or BlueTTS when TIRGUM_RU_VOICE=blue or
    Silero is off. `voices` are the client's BlueTTS names. Returns (pcm base64 or None, engine, voice)."""
    if RU_VOICE != "blue" and not SILERO.dead:
        pcm = SILERO.say(text, SILERO_VOICE[gender])
        if pcm is not None or not SILERO.dead: return pcm, "silero", SILERO_VOICE[gender]
    voice = voices.get(gender) or voices.get("f") or voices.get("m")
    return BLUE.say(text, voice), "blue", voice


SESSIONS = {}
IDS = itertools.count(1)


class Session:
    """One client: its recognizer stream, phrases (phrases.Phrases) and recording."""
    def __init__(self, sid, device, mode, send, other=None):
        self.sid, self.device, self.mode, self.send = sid, device, mode, send
        self.t0 = time.time(); self.samples = 0; self.out = []
        os.makedirs(REC_DIR, exist_ok=True)
        base = os.path.join(REC_DIR, time.strftime("%Y%m%d-%H%M%S") + f"-{re.sub(r'[^A-Za-z0-9_-]', '', device)[:24] or 'dev'}-{sid}")
        self.wav = wave.open(base + ".wav", "wb"); self.wav.setnchannels(1); self.wav.setsampwidth(2); self.wav.setframerate(RATE)
        self.log = open(base + ".jsonl", "w", encoding="utf-8")
        self.note(t="start", device=device, mode=mode, mt=MODELS.mt_name,
                  final_mt=MODELS.final_mt.name if MODELS.final_mt is not None and not MODELS.final_mt.dead else None,
                  final_asr="whisper" if MODELS.final is not None and not MODELS.final.dead else None)
        self.ph = phrases.Phrases(MODELS.rec, MODELS.asr_lock, MODELS.translator, self.out.append, self.note, mode=mode,
                                 foreign=MODELS.foreign, final=MODELS.final)
        if other is not None: self.ph.set_other(other, "start")
        self.lab = lab.Lab(self.note, os.path.join(REC_DIR, "lab"))

    def set_lab(self, d):
        """A `lab` frame: the Mac's processing (lab.Lab) and this session's pause and join."""
        self.lab.set(d)
        num = lambda k: d[k] if isinstance(d.get(k), (int, float)) and not isinstance(d.get(k), bool) else None
        if num("pause") is not None or num("join") is not None: self.ph.set_timing(num("pause"), num("join"))

    def note(self, **d):
        d.setdefault("ts", time.time()); self.log.write(json.dumps(d, ensure_ascii=False) + "\n"); self.log.flush()

    def audio(self, pcm):
        """Runs in the pool (never two at once for one session): recognize, translate, return events to send."""
        self.wav.writeframes(pcm); self.samples += len(pcm) // 2
        self.ph.audio(self.lab.run(np.frombuffer(pcm, "<i2").astype(np.float32) / 32768.0))
        st = self.lab.stat()
        if st is not None: st.update(pause=self.ph.pause, join=self.ph.live.join); self.out.append(st)
        out, self.out[:] = list(self.out), []
        return out

    def finish(self):
        """The client went: the open phrase gets its last call (logged, nobody to send it to)."""
        try: self.ph.finish()
        except Exception as e: self.note(t="err", msg=f"finish: {e}")

    def close(self):
        self.note(t="stop", audio_s=self.samples / RATE)
        self.lab.close()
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
    if ADMIN is not None and ADMIN.paused:
        await send_json({"t": "busy", "msg": ADMIN.busy_msg()}); await ws.close(); return
    free = free_mb()
    if len(SESSIONS) >= MAX_SESSIONS or (free is not None and free < MIN_FREE_MB):
        why = f"на Маке уже {len(SESSIONS)} сессий" if len(SESSIONS) >= MAX_SESSIONS else f"на Маке мало памяти ({free} МБ свободно)"
        await send_json({"t": "busy", "msg": why}); await ws.close(); return

    device, mode = ws.request.headers.get("X-Tirgum-Device", "client"), "call"
    sess = None; loop = asyncio.get_running_loop(); pending = collections.deque(); busy = False
    other = None                                    # the other side's gender as the client set it ("m", "f" or None)
    voices = {}                                     # BlueTTS voices the client asked for: the translation read in Russian
    lab_wanted = {}                                 # the sound lab's last frame, for a session not yet started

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
            for ev in await loop.run_in_executor(POOL, sess.audio, pcm):
                await send_json(ev)
                ru = ev.get("ru") or ""
                if ev.get("t") == "final" and voices and ru.strip() and not ru.startswith("["): asyncio.create_task(speak(ev["id"], ru))
        busy = False

    async def speak(cid, ru):
        gender = "f" if (sess is not None and sess.ph.other == "f") or not voices.get("m") else "m"
        t0 = time.time()
        pcm, engine, voice = await loop.run_in_executor(VOICE_POOL, ru_voice, ru, gender, voices)
        if pcm:
            await send_json({"t": "voice", "id": cid, "sr": 16000, "pcm": pcm})
            if sess is not None and sess.lab.aec: sess.lab.voice(np.frombuffer(base64.b64decode(pcm), "<i2"))
        if sess is not None: sess.note(t="voice", id=cid, engine=engine, voice=voice, ok=bool(pcm), ms=round((time.time() - t0) * 1000))

    hb = asyncio.create_task(heartbeat())
    try:
        async for msg in ws:
            if isinstance(msg, (bytes, bytearray)):
                if sess is None:
                    sess = Session(sid, device, mode, send_json, other); SESSIONS[sid] = sess
                    if lab_wanted: sess.set_lab(lab_wanted)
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
                if "other_gender" in d: other = d["other_gender"] if d["other_gender"] in ("m", "f") else None
                if isinstance(d.get("voice"), dict): voices = {g: str(v)[:20] for g, v in d["voice"].items() if g in ("f", "m")}
                await send_json({"t": "ready", "session": sid, "mt_device": MODELS.mt_name})
            elif d.get("t") == "lab":
                lab_wanted.update(d)
                if sess is not None: await loop.run_in_executor(POOL, sess.set_lab, d)
            elif d.get("t") == "lab_rec" and sess is not None:
                sess.lab.record(d.get("name", "probe"), d.get("s", 10))
            elif d.get("t") == "gender":
                other = d.get("other") if d.get("other") in ("m", "f") else None
                if sess is not None: sess.ph.set_other(other)
    except websockets.ConnectionClosed:
        pass
    finally:
        hb.cancel()
        if sess is not None:
            SESSIONS.pop(sid, None)
            while busy: await asyncio.sleep(0.05)
            await loop.run_in_executor(POOL, sess.finish)
            sess.close(); print(f"session {sid} stop, {sess.samples / RATE:.0f}s audio", flush=True)


def make_gate(dev):
    allowed = allowlist()
    print(f"allowlist: {len(allowed)} login(s){' + requests without the header (--dev)' if dev else ''}", flush=True)

    def gate(conn, req):
        if req.path == "/health":
            fin = MODELS.final; fmt = MODELS.final_mt
            body = json.dumps({"ok": MODELS.ready.is_set(), "err": MODELS.err, "sessions": len(SESSIONS), "free_mb": free_mb(),
                               "final_asr": ("whisper" if not fin.dead else f"failed: {fin.dead}") if fin is not None else MODELS.final_info,
                               "final_mt": (getattr(fmt, "name", "hy-mt3") if not fmt.dead else f"failed: {fmt.dead}") if fmt is not None else MODELS.final_mt_info})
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
    global MODELS, ADMIN
    MODELS = Models()
    ADMIN = admin.Admin(sys.modules[__name__])
    async with serve(handler, "127.0.0.1", PORT, process_request=make_gate(dev), max_size=1 << 20, ping_interval=None,
                     create_connection=admin.connection_class(ADMIN)) as server:
        print(f"tirgum core ws://127.0.0.1:{PORT}/ws, admin page /admin", flush=True)
        return await ADMIN.run(server)               # until restart or stop from the admin page


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--dev", action="store_true", help="also allow requests without Tailscale-User-Login")
    sys.exit(asyncio.run(main(ap.parse_args().dev)))
