"""The admin page of the Tirgum core server: https://<mac>.<tailnet>.ts.net:8770/admin (through Tailscale Serve).

Status (models, sessions, memory, the log), control (pause new calls, restart, stop), the settings in server.env, and
the recorded calls (cards, Whisper's tries, gender changes, the audio; delete).

It lives on the server's own port: `connection_class()` gives websockets a connection class that looks at the request
line first. `/admin…` requests are answered here (GET, HEAD and POST: websockets itself takes only GET); everything else
goes to websockets as before. No new port is opened.

Access: every /admin request needs a Tailscale-User-Login from the allowlist (allow.txt or TIRGUM_ALLOW), also with
`--dev`: nothing here is reachable without the header. Changes are POST only, with JSON, the page's per-process token in
X-Tirgum-Csrf and no cross-site fetch. The recordings are private: they are served to the allowlist only.

Restart and stop: the server exits cleanly (live sessions are closed and their recordings finished); launchd
(install-autostart.sh, KeepAlive) starts it again. Stop also removes the job from launchd (`launchctl bootout`), so it
stays stopped until `launchctl bootstrap` or install-autostart.sh on the Mac.
"""
from __future__ import annotations

import asyncio, hmac, json, os, re, secrets, subprocess, sys, threading, time, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
LABEL = os.environ.get("TIRGUM_LAUNCHD_LABEL", "com.markin.tirgum-core")
LOG_PATH = os.environ.get("TIRGUM_LOG") or os.path.expanduser("~/Library/Logs/tirgum-core.log")
ENV_FILE = os.path.join(HERE, "server.env")
PAGE = os.path.join(HERE, "admin.html")
NAME_RE = re.compile(r"^\d{8}-\d{6}-[A-Za-z0-9_-]{1,24}-\d+$")     # recordings/<time>-<device>-<n> (server.Session)
MAX_HEAD = 16 * 1024
MAX_BODY = 64 * 1024
AUDIO_CHUNK = 4 << 20            # one range answer at most; the browser asks for the rest
STOP_WORD = "СТОП"
WATCHDOG_S = 30.0                # a stop that has not ended the process by then ends it hard

# The variables the code reads and the page may change (the rest of server.env is kept as it is).
SETTINGS = [
    dict(key="TIRGUM_FINAL_ASR", kind="choice", default="", group="Whisper",
         title="Второй проход Whisper",
         choices=[["", "выключен"], ["whisper", "включён"]],
         help="Каждую законченную фразу заново слушает Whisper на видеокарте Мака. Точнее, но занимает около 2,5 ГБ памяти."),
    dict(key="TIRGUM_FINAL_MIN_SPEECH", kind="float", default="0.5", min=0.0, max=5.0, group="Whisper",
         title="Whisper: сколько секунд речи нужно фразе",
         help="Фразы короче не переслушиваются: на них Whisper выдумывает слова из дыхания."),
    dict(key="TIRGUM_FINAL_MAX_CER", kind="float", default="0.5", min=0.0, max=1.0, group="Whisper",
         title="Whisper: насколько текст может отличаться",
         help="Доля символов, которыми текст Whisper может отличаться от зипформера (0–1). Больше — берётся текст зипформера."),
    dict(key="TIRGUM_FINAL_MIN_FREE_MB", kind="int", default="3000", min=0, max=65536, group="Whisper",
         title="Whisper: свободная память при запуске, МБ",
         help="Если при запуске сервера свободно меньше, Whisper не загружается."),
    dict(key="TIRGUM_MT", kind="choice", default="bergamot", group="Перевод",
         title="Переводчик",
         choices=[["bergamot", "Bergamot (быстрый, 60 МБ)"], ["nllb", "NLLB 1.3B (медленнее, 1,4 ГБ)"]],
         help="Bergamot переводит фразу примерно за 15 мс, NLLB — примерно за 400 мс."),
    dict(key="TIRGUM_FINAL_MT", kind="choice", default="", group="Перевод",
         title="Чистовой перевод Hy-MT3",
         choices=[["", "выключен (только Bergamot)"], ["hymt", "включён"]],
         help="Законченную фразу заново переводит Hy-MT3 1.8B в фоне со словарём терминов: точнее Bergamot, числа проверяются. "
              "Около 1,6 ГБ памяти, "
              "около 0,5 с на фразу. Не успел или ошибся — остаётся перевод Bergamot."),
    dict(key="TIRGUM_FINAL_MT_MIN_FREE_MB", kind="int", default="3000", min=0, max=65536, group="Перевод",
         title="Hy-MT3: свободная память при запуске, МБ",
         help="Если при запуске сервера свободно меньше, Hy-MT3 не загружается и перевод идёт только через Bergamot."),
    dict(key="TIRGUM_MT_THREADS", kind="int", default="1", min=1, max=8, group="Перевод",
         title="Bergamot: потоков",
         help="Сколько ядер процессора даёт себе переводчик Bergamot."),
    dict(key="TIRGUM_FOREIGN", kind="choice", default="1", group="Распознавание",
         title="Проверка русского и английского",
         choices=[["1", "включена"], ["0", "выключена"]],
         help="Фразу, похожую на русскую или английскую, заново слушает Parakeet (около 700 МБ памяти)."),
    dict(key="TIRGUM_PAUSE", kind="float", default="0.8", min=0.2, max=3.0, group="Распознавание",
         title="Пауза, которая закрывает фразу, с",
         help="Короче — фразы короче и перевод раньше; длиннее — меньше обрывов посреди мысли."),
    dict(key="TIRGUM_MAX_SESSIONS", kind="int", default="4", min=1, max=16, group="Сервер",
         title="Сколько устройств одновременно",
         help="Следующему устройству сервер ответит «занят»."),
    dict(key="TIRGUM_MIN_FREE_MB", kind="int", default="600", min=0, max=65536, group="Сервер",
         title="Не начинать звонок, если свободно меньше, МБ",
         help="Новый звонок получит «занят: на Маке мало памяти»."),
]
SPEC = {s["key"]: s for s in SETTINGS}
SAFE_VALUE = re.compile(r"^[A-Za-z0-9._-]*$")      # server.env is read by sh (run-server.sh): nothing to quote
ENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$")


# ------------------------------------------------------------------ server.env
def parse_env(text):
    """KEY=value lines (also `export KEY=value`, quoted values); later lines win, as in sh."""
    out = {}
    for line in text.splitlines():
        m = ENV_LINE.match(line)
        if not m or line.lstrip().startswith("#"): continue
        v = m.group(2).strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'": v = v[1:-1]
        out[m.group(1)] = v
    return out


def validate(values):
    """{key: text} from the page -> ({key: value or None (the default: no line)}, {key: error in Russian})."""
    clean, errors = {}, {}
    for key, raw in values.items():
        s = SPEC.get(key)
        if s is None:
            errors[key] = "эту настройку здесь менять нельзя"; continue
        v = str(raw if raw is not None else "").strip().replace(",", ".") if s["kind"] != "choice" else str(raw or "")
        if s["kind"] == "choice":
            if v not in [c[0] for c in s["choices"]]:
                errors[key] = "нет такого варианта"; continue
        elif v == "":
            v = s["default"]
        else:
            try:
                n = float(v) if s["kind"] == "float" else int(v)
            except ValueError:
                errors[key] = "нужно " + ("число" if s["kind"] == "float" else "целое число"); continue
            if n != n or not s["min"] <= n <= s["max"]:
                errors[key] = f"от {fmt_num(s['min'])} до {fmt_num(s['max'])}"; continue
            v = fmt_num(n)
        if not SAFE_VALUE.match(v):
            errors[key] = "недопустимые символы"; continue
        clean[key] = None if v == s["default"] else v
    return clean, errors


def fmt_num(n):
    return str(int(n)) if float(n).is_integer() else repr(float(n))


def update_env(text, changes):
    """server.env with `changes` ({key: value, or None to remove the key}); other lines and comments are kept."""
    lines, seen = [], set()
    for line in text.splitlines():
        m = ENV_LINE.match(line)
        if m and not line.lstrip().startswith("#") and m.group(1) in changes:
            key = m.group(1)
            if key in seen or changes[key] is None: continue          # duplicates go, a default needs no line
            seen.add(key); lines.append(f"{key}={changes[key]}"); continue
        lines.append(line)
    for key, v in changes.items():
        if key not in seen and v is not None: lines.append(f"{key}={v}")
    return "\n".join(lines).rstrip("\n") + "\n" if lines else ""


def write_env(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: f.write(text)
    os.replace(tmp, path)


def read_text(path):
    try:
        with open(path, encoding="utf-8") as f: return f.read()
    except FileNotFoundError:
        return ""


# ------------------------------------------------------------------ recordings
def rec_time(name):
    m = re.match(r"^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d)-", name)
    return f"{m[1]}-{m[2]}-{m[3]} {m[4]}:{m[5]}:{m[6]}" if m else ""


def read_events(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try: out.append(json.loads(line))
                except ValueError: pass
    except OSError:
        pass
    return out


def wav_seconds(path):
    try: return max(0.0, (os.path.getsize(path) - 44) / 32000.0)       # 16 kHz, 16-bit mono
    except OSError: return None


def summarize(rec_dir, name, live=False):
    jl, wav = os.path.join(rec_dir, name + ".jsonl"), os.path.join(rec_dir, name + ".wav")
    ev = read_events(jl)
    start = next((e for e in ev if e.get("t") == "start"), {})
    stop = next((e for e in reversed(ev) if e.get("t") == "stop"), None)
    dur = stop.get("audio_s") if stop else None
    if dur is None and os.path.isfile(wav): dur = wav_seconds(wav)
    tries = [e for e in ev if e.get("t") == "final_asr"]
    mts = [e for e in ev if e.get("t") == "final_mt"]
    size = sum(os.path.getsize(p) for p in (jl, wav) if os.path.isfile(p))
    return {"name": name, "time": rec_time(name), "device": start.get("device") or name.split("-", 2)[-1].rsplit("-", 1)[0],
            "mode": start.get("mode"), "mt": start.get("mt"), "final_asr": start.get("final_asr"),
            "final_mt": start.get("final_mt"), "final_mt_tries": len(mts), "final_mt_used": sum(1 for e in mts if e.get("used")),
            "seconds": round(dur, 1) if isinstance(dur, (int, float)) else None,
            "cards": sum(1 for e in ev if e.get("t") == "final"), "whisper_tries": len(tries),
            "whisper_used": sum(1 for e in tries if e.get("used")),
            "gender_changes": sum(1 for e in ev if e.get("t") == "other_gender"),
            "has_wav": os.path.isfile(wav), "bytes": size, "live": live, "finished": stop is not None}


def list_calls(rec_dir, live=()):
    names = set()
    try:
        for f in os.listdir(rec_dir):
            base, ext = os.path.splitext(f)
            if ext in (".wav", ".jsonl") and NAME_RE.match(base): names.add(base)
    except OSError:
        return []
    return [summarize(rec_dir, n, n in live) for n in sorted(names, reverse=True)]


def call_detail(rec_dir, name, live=False):
    ev = read_events(os.path.join(rec_dir, name + ".jsonl"))
    t0 = next((e.get("ts") for e in ev if e.get("t") == "start"), None) or (ev[0].get("ts") if ev else 0) or 0
    cards, order, extra = {}, [], []

    def card(i):
        if i not in cards: cards[i] = {"id": i}; order.append(i)
        return cards[i]

    for e in ev:
        t = e.get("t"); at = round((e.get("ts") or t0) - t0, 1)
        if t == "final" and e.get("id") is not None:
            c = card(e["id"]); c.update({k: e.get(k) for k in ("he", "ru", "reason", "state", "asr", "audio_s", "foreign")}); c["at"] = at
        elif t == "card_closed" and e.get("card") is not None:
            c = card(e["card"]); c.setdefault("he", e.get("he")); c.setdefault("ru", e.get("ru"))
            c.setdefault("audio_s", [e.get("start_audio_s"), e.get("end_audio_s")]); c.setdefault("at", at)
        elif t == "final_asr" and e.get("card") is not None:
            card(e["card"])["whisper"] = {k: e.get(k) for k in ("he_zipformer", "he_whisper", "ru_zipformer", "ru_whisper", "used",
                                                                 "rejected", "cer", "ms", "voiced_s", "err")}
        elif t == "final_mt" and e.get("card") is not None:
            card(e["card"])["final_mt"] = dict({k: e.get(k) for k in ("ru_bergamot", "used", "why", "ms", "late_s", "err")},
                                              ru_final=e.get("ru_final", e.get("ru_milmmt")))   # ru_milmmt: recordings before 18.12
        elif t == "language" and e.get("card") is not None:
            card(e["card"])["language"] = {k: e.get(k) for k in ("hebrew_score", "share", "ru_hebrew")}
        elif t == "final_pass" and e.get("card") is not None:
            card(e["card"])["final_pass"] = {k: e.get(k) for k in ("ru_draft", "ru_final", "state", "why", "rejected")}
        elif t == "other_gender":
            extra.append({"t": "gender", "at": at, "other": e.get("other"), "was": e.get("was"), "why": e.get("why")})
        elif t in ("err", "dropped", "noise"):
            extra.append({"t": t, "at": at, **{k: e.get(k) for k in ("msg", "chunks", "he", "ru", "voiced_s") if k in e}})
    out = summarize(rec_dir, name, live)
    out["cards"] = [cards[i] for i in order]
    out["events"] = extra
    return out


def delete_call(rec_dir, name, live=()):
    """(ok, message). Only names that look like recordings, only inside rec_dir, never a session still being recorded."""
    if not isinstance(name, str) or not NAME_RE.match(name): return False, "нет такой записи"
    if name in live: return False, "этот звонок ещё идёт"
    root = os.path.realpath(rec_dir); gone = 0
    for ext in (".wav", ".jsonl"):
        p = os.path.realpath(os.path.join(rec_dir, name + ext))
        if os.path.dirname(p) != root: return False, "нет такой записи"
        if os.path.isfile(p): os.remove(p); gone += 1
    return (True, "удалено") if gone else (False, "нет такой записи")


def parse_range(value, size):
    """(start, end inclusive) for a single `bytes=` range, None for no or an unusable header, False when not satisfiable."""
    m = re.match(r"^\s*bytes=(\d*)-(\d*)\s*$", value or "")
    if not m or (not m[1] and not m[2]): return None
    if m[1]:
        a = int(m[1]); b = int(m[2]) if m[2] else size - 1
    else:
        n = int(m[2]); a, b = max(0, size - n), size - 1
    if a >= size or b < a: return False
    return a, min(b, size - 1, a + AUDIO_CHUNK - 1)


# ------------------------------------------------------------------ the log
ERR_RE = re.compile(r"(?i)traceback|error|exception|failed|refused|\berr\b|не удалось")
WARN_RE = re.compile(r"(?i)\bbusy\b|dropped|\boff \(|warning|admin:")


def tail(path, n=50):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2); size = f.tell(); f.seek(max(0, size - 64 * 1024))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    if size > 64 * 1024: lines = lines[1:]
    return [{"line": s[:500], "level": "error" if ERR_RE.search(s) else "warn" if WARN_RE.search(s) else ""} for s in lines[-n:]]


def git(*args):
    try:
        r = subprocess.run(["git", "-C", HERE, *args], capture_output=True, text=True, timeout=3)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


# ------------------------------------------------------------------ the admin
class Admin:
    """`srv`: the server module (MODELS, SESSIONS, REC_DIR, free_mb, MAX_SESSIONS, MIN_FREE_MB, allowlist)."""

    def __init__(self, srv, allowed=None, env_file=ENV_FILE, log_path=LOG_PATH, label=LABEL):
        self.srv = srv; self.env_file = env_file; self.log_path = log_path; self.label = label
        self.allowed = set(allowed if allowed is not None else srv.allowlist())
        self.token = secrets.token_urlsafe(32)
        self.paused = False; self.paused_by = ""
        self.started = time.time(); self.pid = os.getpid()
        self.env0 = {s["key"]: os.environ.get(s["key"]) for s in SETTINGS}   # what this process runs with
        self.launchd = os.environ.get("XPC_SERVICE_NAME") == label
        self.uid = os.getuid()
        self.version = self._version()
        self._disk = (0.0, "")
        self._loop = None; self._stop = None; self.stopping = ""

    # ---- facts
    def _version(self):
        line = git("log", "-1", "--format=%h%x09%cI%x09%s")
        h, d, s = (line.split("\t", 2) + ["", "", ""])[:3] if line else ("", "", "")
        return {"commit": h, "date": d, "subject": s, "dirty": bool(git("status", "--porcelain", "--untracked-files=no"))}

    def disk_commit(self):
        if time.time() - self._disk[0] > 30: self._disk = (time.time(), git("rev-parse", "--short", "HEAD"))
        return self._disk[1]

    def live_names(self):
        out = set()
        for s in list(self.srv.SESSIONS.values()):
            try: out.add(os.path.basename(s.log.name)[: -len(".jsonl")])
            except Exception: pass
        return out

    def plist(self):
        return os.path.expanduser(f"~/Library/LaunchAgents/{self.label}.plist")

    def start_commands(self):
        return [f"launchctl bootstrap gui/{self.uid} {self.plist()}", f"cd {HERE} && ./install-autostart.sh"]

    def status(self):
        m = self.srv.MODELS
        now = time.time()
        sessions = []
        for sid, s in list(self.srv.SESSIONS.items()):
            sessions.append({"id": sid, "device": s.device, "mode": s.mode, "seconds": round(now - s.t0),
                             "audio_s": round(s.samples / 16000.0), "other": getattr(getattr(s, "ph", None), "other", None)})
        fin = getattr(m, "final", None)
        final = {"on": fin is not None and not fin.dead, "info": m.final_info if fin is None else
                 (f"сломался: {fin.dead}" if fin.dead else m.final_info)}
        fmt = getattr(m, "final_mt", None); fmt_info = getattr(m, "final_mt_info", "off")
        final_mt = {"on": fmt is not None and not fmt.dead, "info": fmt_info if fmt is None else
                    (f"сломался: {fmt.dead}" if fmt.dead else fmt_info)}
        tr = getattr(m, "translator", None); dic = None
        try: dic = tr.terms.info() if tr is not None and tr.terms is not None else None
        except Exception: pass
        state = "error" if m.err else "loading" if not m.ready.is_set() else "paused" if self.paused else "ready"
        if self.stopping: state = "stopping"
        disk = self.disk_commit()
        return {"state": state, "err": m.err, "pid": self.pid, "started": self.started, "uptime_s": round(now - self.started),
                "now": now, "version": dict(self.version, disk=disk, behind=bool(disk and self.version["commit"] and
                                                                                not disk.startswith(self.version["commit"]))),
                "launchd": {"managed": self.launchd, "label": self.label, "start": self.start_commands()},
                "paused": self.paused, "paused_by": self.paused_by,
                "sessions": sessions, "max_sessions": self.srv.MAX_SESSIONS, "free_mb": self.srv.free_mb(),
                "min_free_mb": self.srv.MIN_FREE_MB,
                "load_min_free_mb": {"whisper": getattr(self.srv, "FINAL_MIN_FREE_MB", None),
                                     "final_mt": getattr(self.srv, "FINAL_MT_MIN_FREE_MB", None)},
                "models": {"ready": m.ready.is_set(), "asr": "зипформер ivrit-ai (sherpa-onnx)" if m.rec is not None else None,
                           "mt": m.mt_name or None, "foreign": m.foreign is not None, "final": final, "final_mt": final_mt,
                           "dictionary": dic},
                "log": tail(self.log_path, 50), "log_path": self.log_path}

    def settings(self):
        text = read_text(self.env_file); file = parse_env(text)
        items = []
        for s in SETTINGS:
            k = s["key"]
            items.append(dict(s, file=file.get(k), running=self.env0.get(k)))
        other = [k for k in file if k not in SPEC]
        return {"items": items, "other_keys": other, "path": self.env_file, "exists": os.path.isfile(self.env_file)}

    # ---- actions (POST)
    def busy_msg(self):
        return "Приём звонков на Маке приостановлен на странице управления. Попробуйте позже."

    def action(self, name, d, login):
        sessions = len(self.srv.SESSIONS)
        if self.stopping: return 409, {"error": "сервер уже останавливается"}
        if name == "pause":
            self.paused = bool(d.get("paused")); self.paused_by = login if self.paused else ""
            print(f"admin: {'paused' if self.paused else 'resumed'} by {login}", flush=True)
            return 200, {"ok": True, "paused": self.paused}
        if name == "restart":
            if not self.launchd:
                return 409, {"error": "Сервер запущен не через launchd: после выхода его некому запустить. "
                                      "Перезапустите его на Маке."}
            if sessions and not d.get("force"): return 409, {"need_confirm": True, "sessions": sessions}
            self.request_stop("restart", login); return 200, {"ok": True, "pid": self.pid}
        if name == "stop":
            if d.get("confirm") != STOP_WORD: return 400, {"error": f"Чтобы остановить, введите слово {STOP_WORD}."}
            if sessions and not d.get("force"): return 409, {"need_confirm": True, "sessions": sessions}
            self.request_stop("stop", login); return 200, {"ok": True, "start": self.start_commands(), "launchd": self.launchd}
        if name == "settings":
            values = d.get("values")
            if not isinstance(values, dict): return 400, {"error": "нет значений"}
            clean, errors = validate(values)
            if errors: return 400, {"errors": errors}
            old = parse_env(read_text(self.env_file))
            write_env(self.env_file, update_env(read_text(self.env_file), clean))
            what = ", ".join(k + "=" + (v or "default") for k, v in clean.items() if old.get(k) != v) or "no changes"
            print(f"admin: server.env saved by {login}: {what}", flush=True)
            return 200, {"ok": True, "saved": True}
        if name == "delete":
            ok, msg = delete_call(self.srv.REC_DIR, d.get("name"), self.live_names())
            if ok: print(f"admin: recording {d.get('name')} deleted by {login}", flush=True)
            return (200 if ok else 400), ({"ok": True} if ok else {"error": msg})
        return 404, {"error": "нет такого действия"}

    # ---- stop and restart
    def request_stop(self, kind, login):
        self.stopping = kind; self.paused = True
        print(f"admin: {kind} by {login}", flush=True)
        if self._loop is not None:
            self._loop.call_soon_threadsafe(lambda: self._loop.call_later(0.5, lambda: self._stop.done() or self._stop.set_result(kind)))

    async def run(self, server):
        """Serve until restart or stop; then close the sessions (their recordings get finished) and return the exit code."""
        self._loop = asyncio.get_running_loop(); self._stop = self._loop.create_future()
        kind = await self._stop
        threading.Thread(target=self._watchdog, daemon=True).start()
        server.close()                                   # every live connection gets 1001; handlers finish their sessions
        try: await asyncio.wait_for(server.wait_closed(), 20)
        except asyncio.TimeoutError: print("admin: sessions did not close in 20 s", flush=True)
        fin = getattr(self.srv.MODELS, "final", None)
        if fin is not None: fin.close()
        if kind == "stop" and self.launchd:
            print(f"admin: launchctl bootout gui/{self.uid}/{self.label}; to start again: {self.start_commands()[0]}", flush=True)
            subprocess.Popen(["launchctl", "bootout", f"gui/{self.uid}/{self.label}"], start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            await asyncio.sleep(15)                      # launchd ends this process; still here means bootout failed
            print("admin: launchctl bootout did not stop the server", flush=True)
            return 1
        print(f"admin: exit ({kind})", flush=True)
        return 0

    def _watchdog(self):
        time.sleep(WATCHDOG_S)
        print("admin: the server did not exit in time, ending it", flush=True); os._exit(3)

    # ---- HTTP
    def check(self, headers):
        login = (headers.get("tailscale-user-login") or "").strip().lower()
        return login if login and login in self.allowed else None

    async def respond(self, method, target, headers, body):
        """(status, [(header, value)], body bytes) for one /admin request."""
        url = urllib.parse.urlsplit(target); path = url.path.rstrip("/") or "/"
        q = dict(urllib.parse.parse_qsl(url.query))
        login = self.check(headers)
        if login is None:
            print(f"refused: login={(headers.get('tailscale-user-login') or '-').strip()[:80]} {path}", flush=True)
            return text(403, "forbidden\n")
        if method in ("GET", "HEAD"):
            if path == "/admin":
                page = read_text(PAGE).replace("{{CSRF}}", self.token)
                return 200, [("Content-Type", "text/html; charset=utf-8")], page.encode()
            if path == "/admin/api/status": return js(200, self.status())
            if path == "/admin/api/settings": return js(200, self.settings())
            if path == "/admin/api/calls": return js(200, {"calls": list_calls(self.srv.REC_DIR, self.live_names())})
            if path == "/admin/api/call":
                name = q.get("name", "")
                if not NAME_RE.match(name) or not os.path.isfile(os.path.join(self.srv.REC_DIR, name + ".jsonl")):
                    return js(404, {"error": "нет такой записи"})
                return js(200, call_detail(self.srv.REC_DIR, name, name in self.live_names()))
            m = re.match(r"^/admin/audio/([^/]+)\.wav$", path)
            if m: return self.audio(m.group(1), headers)
            return text(404, "not found\n")
        if method == "POST":
            m = re.match(r"^/admin/api/(\w+)$", path)
            if not m: return text(404, "not found\n")
            if (headers.get("sec-fetch-site") or "same-origin") not in ("same-origin", "none"):
                return js(403, {"error": "запрос с чужого сайта"})
            if not hmac.compare_digest((headers.get("x-tirgum-csrf") or "").encode(), self.token.encode()):
                return js(403, {"error": "страница устарела: обновите её"})
            if not (headers.get("content-type") or "").startswith("application/json"):
                return js(415, {"error": "нужен JSON"})
            try: d = json.loads(body.decode("utf-8") or "{}")
            except ValueError: return js(400, {"error": "плохой JSON"})
            if not isinstance(d, dict): return js(400, {"error": "плохой JSON"})
            return js(*self.action(m.group(1), d, login))
        return text(405, "method not allowed\n")

    def audio(self, name, headers):
        if not NAME_RE.match(name): return text(404, "not found\n")
        p = os.path.join(self.srv.REC_DIR, name + ".wav")
        try: size = os.path.getsize(p)
        except OSError: return text(404, "not found\n")
        h = [("Content-Type", "audio/wav"), ("Accept-Ranges", "bytes")]
        r = parse_range(headers.get("range"), size)
        if r is False: return 416, h + [("Content-Range", f"bytes */{size}")], b""
        a, b = r if r else (0, size - 1)
        with open(p, "rb") as f:
            f.seek(a); data = f.read(b - a + 1)
        if r: return 206, h + [("Content-Range", f"bytes {a}-{a + len(data) - 1}/{size}")], data
        return 200, h, data


def js(status, d):
    return status, [("Content-Type", "application/json; charset=utf-8")], json.dumps(d, ensure_ascii=False).encode()


def text(status, s):
    return status, [("Content-Type", "text/plain; charset=utf-8")], s.encode()


SECURITY_HEADERS = [
    ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                                "media-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; form-action 'none'"),
]
REASONS = {200: "OK", 206: "Partial Content", 400: "Bad Request", 403: "Forbidden", 404: "Not Found", 405: "Method Not Allowed",
           409: "Conflict", 411: "Length Required", 413: "Payload Too Large", 415: "Unsupported Media Type",
           416: "Range Not Satisfiable", 431: "Request Header Fields Too Large", 500: "Internal Server Error"}


def http_bytes(status, headers, body, head_only=False):
    lines = [f"HTTP/1.1 {status} {REASONS.get(status, 'OK')}"]
    for k, v in headers + SECURITY_HEADERS + [("Content-Length", str(len(body))), ("Connection", "close")]:
        lines.append(f"{k}: {v}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1", "replace") + (b"" if head_only else body)


def parse_head(raw):
    """(method, target, {lower-case header: value}) or None."""
    try:
        text_ = raw.decode("latin-1")
    except Exception:
        return None
    lines = text_.split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3 or not parts[2].startswith("HTTP/1."): return None
    headers = {}
    for line in lines[1:]:
        if not line: continue
        k, sep, v = line.partition(":")
        if not sep: return None
        k = k.strip().lower()
        if k not in headers: headers[k] = v.strip()          # the first one wins (Tailscale Serve sets its own)
    return parts[0], parts[1], headers


def is_admin_line(line):
    parts = line.split(b" ")
    return len(parts) == 3 and (parts[1] == b"/admin" or parts[1].startswith((b"/admin/", b"/admin?")))


def connection_class(admin):
    """A websockets ServerConnection that answers /admin requests itself and hands the rest to websockets unchanged."""
    from websockets.asyncio.connection import Connection
    from websockets.asyncio.server import ServerConnection

    class AdminOrWs(ServerConnection):
        def connection_made(self, transport):
            Connection.connection_made(self, transport)    # the websockets handler starts once the request line is known
            self._route = None; self._buf = b""
            self._timer = asyncio.get_event_loop().call_later(10.0, self._idle)

        def _idle(self):
            if self._route != "ws": self.transport.close()

        def connection_lost(self, exc):
            self._timer.cancel()
            super().connection_lost(exc)

        def data_received(self, data):
            if self._route == "ws": return super().data_received(data)
            if self._route == "done": return
            self._buf += data
            if self._route is None:
                end = self._buf.find(b"\r\n")
                if end < 0 and len(self._buf) < 8192: return
                if end >= 0 and is_admin_line(self._buf[:end]):
                    self._route = "admin"
                else:
                    self._route = "ws"; self._timer.cancel(); data, self._buf = self._buf, b""
                    self.server.start_connection_handler(self)
                    return super().data_received(data)
            self._admin_feed()

        def _admin_feed(self):
            end = self._buf.find(b"\r\n\r\n")
            if end < 0:
                if len(self._buf) > MAX_HEAD: self._answer(431, "request header too large\n")
                return
            head = parse_head(self._buf[:end])
            if head is None: return self._answer(400, "bad request\n")
            method, target, headers = head
            if "transfer-encoding" in headers: return self._answer(411, "length required\n")
            try: n = int(headers.get("content-length") or 0)
            except ValueError: return self._answer(400, "bad request\n")
            if n < 0 or n > MAX_BODY: return self._answer(413, "too large\n")
            body = self._buf[end + 4:]
            if len(body) < n: return
            self._route = "done"; self._timer.cancel()
            asyncio.ensure_future(self._serve(method, target, headers, body[:n]))

        def _answer(self, status, msg):
            self._route = "done"; self._timer.cancel()
            self.transport.write(http_bytes(*text(status, msg))); self.transport.close()

        async def _serve(self, method, target, headers, body):
            try:
                status, h, out = await admin.respond(method, target, headers, body)
            except Exception as e:
                print(f"admin: error on {method} {target.split('?')[0]}: {e!r}", flush=True)
                status, h, out = text(500, "internal error\n")
            if not self.transport.is_closing():
                self.transport.write(http_bytes(status, h, out, method == "HEAD")); self.transport.close()

    return AdminOrWs
