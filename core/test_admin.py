"""core/admin.py: server.env editing, the allowlist and CSRF checks, recordings (synthetic files only).

  ./venv/bin/python -m unittest test_admin
"""
import asyncio, json, logging, os, socket, sys, tempfile, threading, time, types, unittest, wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import admin  # noqa: E402

LOGIN = "owner@example.com"
NAME = "20260101-120000-testphone-1"


def fake_server(rec_dir):
    models = types.SimpleNamespace(ready=threading.Event(), err="", rec=object(), mt_name="bergamot", foreign=None, final=None,
                                   final_info="off", translator=None)
    models.ready.set()
    return types.SimpleNamespace(MODELS=models, SESSIONS={}, REC_DIR=rec_dir, free_mb=lambda: 4321, MAX_SESSIONS=4,
                                 MIN_FREE_MB=600, allowlist=lambda: {LOGIN})


def write_call(rec_dir, name=NAME, seconds=1.0):
    """A made-up call: a tone and two invented phrases, nothing from a real recording."""
    with wave.open(os.path.join(rec_dir, name + ".wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b"\x01\x00" * int(16000 * seconds))
    events = [
        {"t": "start", "ts": 100.0, "device": "testphone", "mode": "call", "mt": "bergamot", "final_asr": "whisper"},
        {"t": "other_gender", "ts": 100.5, "other": "f", "was": None, "why": "start"},
        {"t": "card_closed", "ts": 101.0, "card": 1, "he": "שלום עולם", "ru": "Привет, мир", "start_audio_s": 0.1, "end_audio_s": 0.9},
        {"t": "final_asr", "ts": 101.2, "card": 1, "he_zipformer": "שלום עולם", "he_whisper": "שלום עולם", "used": False,
         "rejected": "same", "cer": 0.0},
        {"t": "final", "ts": 101.3, "id": 1, "he": "שלום עולם", "ru": "Привет, мир", "reason": "pause", "state": "same",
         "audio_s": [0.1, 0.9]},
        {"t": "final_mt", "ts": 101.5, "card": 1, "he": "שלום עולם", "ru_bergamot": "Привет, мир", "ru_final": "Здравствуй, мир",
         "used": True, "why": None, "ms": 480.0, "late_s": 0.4},
        {"t": "final_asr", "ts": 102.0, "card": 2, "he_zipformer": "בדיקה", "used": False, "rejected": "short"},
        {"t": "final", "ts": 102.1, "id": 2, "he": "בדיקה", "ru": "Проверка", "reason": "stopped", "state": "skipped"},
        {"t": "final_mt", "ts": 102.3, "card": 2, "he": "בדיקה", "ru_bergamot": "Проверка", "ru_milmmt": "Проверка",
         "used": False, "why": "same", "ms": 300.0},
        {"t": "stop", "ts": 103.0, "audio_s": seconds},
    ]
    with open(os.path.join(rec_dir, name + ".jsonl"), "w", encoding="utf-8") as f:
        for e in events: f.write(json.dumps(e, ensure_ascii=False) + "\n")


class EnvFile(unittest.TestCase):
    def test_update_keeps_other_lines(self):
        text = "# my settings\nTIRGUM_FINAL_ASR=whisper\nexport OTHER_THING=1\nTIRGUM_PAUSE=0.9\nTIRGUM_PAUSE=1.1\n\n# end\n"
        out = admin.update_env(text, {"TIRGUM_PAUSE": "1.2", "TIRGUM_FINAL_ASR": None, "TIRGUM_MT": "nllb"})
        self.assertEqual(out, "# my settings\nexport OTHER_THING=1\nTIRGUM_PAUSE=1.2\n\n# end\nTIRGUM_MT=nllb\n")
        self.assertEqual(admin.parse_env(out), {"OTHER_THING": "1", "TIRGUM_PAUSE": "1.2", "TIRGUM_MT": "nllb"})

    def test_empty_and_comments(self):
        self.assertEqual(admin.update_env("", {"TIRGUM_PAUSE": None}), "")
        self.assertEqual(admin.update_env("", {"TIRGUM_PAUSE": "1"}), "TIRGUM_PAUSE=1\n")
        self.assertEqual(admin.update_env("#TIRGUM_PAUSE=2\n", {"TIRGUM_PAUSE": "1"}), "#TIRGUM_PAUSE=2\nTIRGUM_PAUSE=1\n")
        self.assertEqual(admin.parse_env("A='x'\nB=\"y\"\n#C=1\n"), {"A": "x", "B": "y"})

    def test_validate(self):
        clean, errors = admin.validate({"TIRGUM_PAUSE": "1,25", "TIRGUM_FINAL_MAX_CER": "0.5", "TIRGUM_MT": "nllb",
                                        "TIRGUM_MAX_SESSIONS": "6", "TIRGUM_FINAL_ASR": "whisper"})
        self.assertEqual(errors, {})
        self.assertEqual(clean, {"TIRGUM_PAUSE": "1.25", "TIRGUM_FINAL_MAX_CER": None, "TIRGUM_MT": "nllb",
                                 "TIRGUM_MAX_SESSIONS": "6", "TIRGUM_FINAL_ASR": "whisper"})
        _, errors = admin.validate({"TIRGUM_PAUSE": "9", "TIRGUM_FINAL_MAX_CER": "abc", "TIRGUM_MT": "gpt",
                                    "TIRGUM_MAX_SESSIONS": "2.5", "TIRGUM_PORT": "1", "TIRGUM_FINAL_MIN_SPEECH": "nan",
                                    "TIRGUM_MIN_FREE_MB": "1;reboot"})
        self.assertEqual(set(errors), {"TIRGUM_PAUSE", "TIRGUM_FINAL_MAX_CER", "TIRGUM_MT", "TIRGUM_MAX_SESSIONS", "TIRGUM_PORT",
                                       "TIRGUM_FINAL_MIN_SPEECH", "TIRGUM_MIN_FREE_MB"})

    def test_settings_are_read_by_the_code(self):
        core = os.path.dirname(os.path.abspath(admin.__file__))
        code = "".join(open(os.path.join(core, f), encoding="utf-8").read() for f in os.listdir(core)
                       if f.endswith(".py") and f != "admin.py")
        for s in admin.SETTINGS:
            self.assertIn(f'"{s["key"]}"', code, s["key"])


class Http(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.dir = self.tmp.name
        self.rec = os.path.join(self.dir, "recordings"); os.makedirs(self.rec)
        self.srv = fake_server(self.rec)
        self.a = admin.Admin(self.srv, env_file=os.path.join(self.dir, "server.env"), log_path=os.path.join(self.dir, "x.log"))

    def tearDown(self):
        self.tmp.cleanup()

    def req(self, method, path, headers=None, body=b"", login=LOGIN):
        h = {k.lower(): v for k, v in (headers or {}).items()}
        if login: h["tailscale-user-login"] = login
        return asyncio.run(self.a.respond(method, path, h, body))

    def post(self, path, d, **kw):
        h = {"Content-Type": "application/json", "X-Tirgum-Csrf": self.a.token}; h.update(kw.pop("headers", {}))
        return self.req("POST", path, h, json.dumps(d).encode(), **kw)

    def test_allowlist(self):
        for path in ("/admin", "/admin/api/status", "/admin/api/calls", f"/admin/audio/{NAME}.wav", "/admin/nothing"):
            self.assertEqual(self.req("GET", path, login=None)[0], 403, path)
            self.assertEqual(self.req("GET", path, login="someone@example.com")[0], 403, path)
        self.assertEqual(self.post("/admin/api/pause", {"paused": True}, login=None)[0], 403)
        self.assertEqual(self.post("/admin/api/pause", {"paused": True}, login="someone@example.com")[0], 403)
        self.assertFalse(self.a.paused)
        status, _, body = self.req("GET", "/admin", login=LOGIN.upper())
        self.assertEqual(status, 200)
        self.assertIn(self.a.token.encode(), body)

    def test_csrf(self):
        self.assertEqual(self.req("POST", "/admin/api/pause", {"Content-Type": "application/json"}, b'{"paused":true}')[0], 403)
        self.assertEqual(self.post("/admin/api/pause", {"paused": True}, headers={"X-Tirgum-Csrf": "wrong"})[0], 403)
        self.assertEqual(self.post("/admin/api/pause", {"paused": True}, headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.post("/admin/api/pause", {"paused": True}, headers={"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.req("GET", "/admin/api/pause")[0], 404)          # no change through GET
        self.assertFalse(self.a.paused)
        self.assertEqual(self.post("/admin/api/pause", {"paused": True})[0], 200)
        self.assertTrue(self.a.paused)
        self.assertEqual(self.req("PUT", "/admin/api/pause")[0], 405)

    def test_status(self):
        status, _, body = self.req("GET", "/admin/api/status")
        d = json.loads(body)
        self.assertEqual((status, d["state"], d["free_mb"], d["sessions"]), (200, "ready", 4321, []))
        self.assertEqual(d["models"]["final_mt"], {"on": False, "info": "off"})
        self.srv.MODELS.final_mt = types.SimpleNamespace(dead=""); self.srv.MODELS.final_mt_info = "on (hy-mt3 hy-mt3-1.8b-6bit)"
        self.srv.FINAL_MT_MIN_FREE_MB = 5000
        d = json.loads(self.req("GET", "/admin/api/status")[2])
        self.assertEqual(d["models"]["final_mt"], {"on": True, "info": "on (hy-mt3 hy-mt3-1.8b-6bit)"})
        self.assertEqual(d["load_min_free_mb"]["final_mt"], 5000)

    def test_settings_post(self):
        with open(self.a.env_file, "w") as f: f.write("# mine\nSOMETHING_ELSE=1\n")
        status, _, body = self.post("/admin/api/settings", {"values": {"TIRGUM_PAUSE": "x"}})
        self.assertEqual(status, 400); self.assertIn("TIRGUM_PAUSE", json.loads(body)["errors"])
        status, _, _ = self.post("/admin/api/settings", {"values": {"TIRGUM_PAUSE": "1.0", "TIRGUM_FINAL_ASR": "whisper"}})
        self.assertEqual(status, 200)
        self.assertEqual(open(self.a.env_file).read(), "# mine\nSOMETHING_ELSE=1\nTIRGUM_PAUSE=1\nTIRGUM_FINAL_ASR=whisper\n")
        d = json.loads(self.req("GET", "/admin/api/settings")[2])
        self.assertEqual(d["other_keys"], ["SOMETHING_ELSE"])

    def test_restart_and_stop_guards(self):
        self.a.launchd = False
        self.assertEqual(self.post("/admin/api/restart", {})[0], 409)
        self.assertEqual(self.post("/admin/api/stop", {"confirm": "stop"})[0], 400)
        self.a.launchd = True
        self.srv.SESSIONS[1] = types.SimpleNamespace(device="p", mode="call", t0=0, samples=0, log=types.SimpleNamespace(name="x.jsonl"))
        status, _, body = self.post("/admin/api/restart", {})
        self.assertEqual((status, json.loads(body).get("need_confirm")), (409, True))
        self.assertEqual(self.a.stopping, "")
        self.assertEqual(self.post("/admin/api/restart", {"force": True})[0], 200)
        self.assertEqual(self.a.stopping, "restart")
        self.assertTrue(self.a.paused)

    def test_calls(self):
        write_call(self.rec)
        write_call(self.rec, "20260102-090000-other-7")
        open(os.path.join(self.rec, "notes.txt"), "w").close()
        calls = json.loads(self.req("GET", "/admin/api/calls")[2])["calls"]
        self.assertEqual([c["name"] for c in calls], ["20260102-090000-other-7", NAME])
        c = calls[1]
        self.assertEqual((c["device"], c["cards"], c["whisper_tries"], c["whisper_used"], c["gender_changes"], c["seconds"]),
                         ("testphone", 2, 2, 0, 1, 1.0))
        d = json.loads(self.req("GET", f"/admin/api/call?name={NAME}")[2])
        self.assertEqual([x["id"] for x in d["cards"]], [1, 2])
        self.assertEqual(d["cards"][0]["whisper"]["rejected"], "same")
        self.assertEqual((c["final_mt_tries"], c["final_mt_used"]), (2, 1))
        self.assertEqual(d["cards"][0]["final_mt"]["ru_final"], "Здравствуй, мир")
        self.assertEqual(d["cards"][1]["final_mt"]["ru_final"], "Проверка")     # ru_milmmt of a recording before 18.12
        self.assertEqual((d["cards"][1]["final_mt"]["used"], d["cards"][1]["final_mt"]["why"]), (False, "same"))
        self.assertEqual(d["events"][0], {"t": "gender", "at": 0.5, "other": "f", "was": None, "why": "start"})
        self.assertEqual(self.req("GET", "/admin/api/call?name=../../etc/passwd")[0], 404)

    def test_audio_ranges(self):
        write_call(self.rec)
        size = os.path.getsize(os.path.join(self.rec, NAME + ".wav"))
        status, h, body = self.req("GET", f"/admin/audio/{NAME}.wav")
        self.assertEqual((status, len(body)), (200, size))
        status, h, body = self.req("GET", f"/admin/audio/{NAME}.wav", {"Range": "bytes=10-19"})
        self.assertEqual((status, len(body), dict(h)["Content-Range"]), (206, 10, f"bytes 10-19/{size}"))
        status, h, body = self.req("GET", f"/admin/audio/{NAME}.wav", {"Range": "bytes=-4"})
        self.assertEqual((status, len(body)), (206, 4))
        self.assertEqual(self.req("GET", f"/admin/audio/{NAME}.wav", {"Range": f"bytes={size}-"})[0], 416)
        self.assertEqual(self.req("GET", "/admin/audio/..%2Fserver.wav")[0], 404)
        self.assertEqual(admin.parse_range("bytes=0-", 10 * admin.AUDIO_CHUNK), (0, admin.AUDIO_CHUNK - 1))

    def test_delete(self):
        write_call(self.rec); write_call(self.rec, "20260102-090000-other-7")
        outside = os.path.join(self.dir, "server.env"); open(outside, "w").close()
        for bad in ("../server", "20260101-120000-x-1/../../server", "", None, NAME + ".wav"):
            self.assertEqual(self.post("/admin/api/delete", {"name": bad})[0], 400, bad)
        self.assertTrue(os.path.isfile(outside))
        self.srv.SESSIONS[3] = types.SimpleNamespace(log=types.SimpleNamespace(name=os.path.join(self.rec, NAME + ".jsonl")))
        self.assertEqual(self.post("/admin/api/delete", {"name": NAME})[0], 400)       # still being recorded
        self.srv.SESSIONS.clear()
        self.assertEqual(self.post("/admin/api/delete", {"name": NAME})[0], 200)
        self.assertEqual(sorted(os.listdir(self.rec)), ["20260102-090000-other-7.jsonl", "20260102-090000-other-7.wav"])
        self.assertEqual(self.post("/admin/api/delete", {"name": NAME})[0], 400)

    def test_log_tail(self):
        with open(self.a.log_path, "w") as f:
            f.write("".join(f"line {i}\n" for i in range(80)) + "models failed: boom\nsession 1 stop\n")
        log = json.loads(self.req("GET", "/admin/api/status")[2])["log"]
        self.assertEqual(len(log), 50)
        self.assertEqual(log[-2], {"line": "models failed: boom", "level": "error"})
        self.assertEqual(log[-1]["level"], "")


try:
    import websockets  # noqa: F401
    from websockets.asyncio.server import serve
except ImportError:
    serve = None


@unittest.skipIf(serve is None, "websockets is not installed")
class SharedPort(unittest.TestCase):
    """/admin and the WebSocket on one port: the admin answers its own requests, websockets gets the rest."""

    def test_routes(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        a = admin.Admin(fake_server(tmp.name), env_file=os.path.join(tmp.name, "server.env"))

        logging.getLogger("websockets").setLevel(logging.CRITICAL)      # the refused POST /ws below is logged as an error

        async def echo(ws):
            async for m in ws: await ws.send(m)

        def raw(port, *parts):
            with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
                for i, part in enumerate(parts):
                    if i: time.sleep(0.2)
                    s.sendall(part)
                out = b""
                while True:
                    b = s.recv(65536)
                    if not b: return out
                    out += b

        async def main():
            async with serve(echo, "127.0.0.1", 0, create_connection=admin.connection_class(a)) as server:
                port = server.sockets[0].getsockname()[1]
                loop = asyncio.get_running_loop()
                from websockets.asyncio.client import connect
                async with connect(f"ws://127.0.0.1:{port}/ws") as ws:
                    await ws.send("hi"); self.assertEqual(await ws.recv(), "hi")
                r = await loop.run_in_executor(None, raw, port, b"GET /admin HTTP/1.1\r\nHost: x\r\n\r\n")
                self.assertTrue(r.startswith(b"HTTP/1.1 403"), r[:40])
                body = json.dumps({"paused": True}).encode()
                req = (f"POST /admin/api/pause HTTP/1.1\r\nHost: x\r\nTailscale-User-Login: {LOGIN}\r\n"
                       f"Content-Type: application/json\r\nX-Tirgum-Csrf: {a.token}\r\nContent-Length: {len(body)}\r\n\r\n").encode()
                r = await loop.run_in_executor(None, raw, port, req[:20], req[20:-10], req[-10:] + body)   # a slow client
                self.assertTrue(r.startswith(b"HTTP/1.1 200"), r[:40]); self.assertTrue(a.paused)
                self.assertIn(b"X-Frame-Options: DENY", r)
                r = await loop.run_in_executor(None, raw, port, b"POST /ws HTTP/1.1\r\nHost: x\r\n\r\n")
                self.assertFalse(r.startswith(b"HTTP/1.1 2"), r[:40])       # websockets refuses it itself, as before

        asyncio.run(main())


if __name__ == "__main__":
    unittest.main()
