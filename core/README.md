# Tirgum core (the Mac as the server)

Hebrew → Russian on my own devices: phone and Mac, no cloud. Everything is computed here, on the Mac; the phone
(Hebrew Live for Android) and browsers are clients over Tailscale.

| File | What it is |
| --- | --- |
| `panel3.py` | The call panel (web UI on http://127.0.0.1:8766): call audio routes, AEC, noise suppression, recordings, translation in both directions |
| `xl_worker.py` | Recognition (ivrit-ai zipformer, sherpa-onnx) and translation (NLLB, CTranslate2) for the panel |
| `server.py` | Stage 1 server: phones send audio, get text back (protocol in the file's docstring) |
| `test_client.py` | Sends a WAV to the server as a phone would |
| `blue_tts.py` | Hebrew TTS in my voice (runs in a separate Python, `$BLUE_PY`) |
| `webaec.py`, `resamp.py`, `dfn_worker.py`, `biquad.c` | AEC/APM, resampling, DeepFilterNet worker, hum notch |

Not in the repository (see `.gitignore`): `models/`, `voices/` (my voice clone), `presets/`, recordings and every WAV
(other people's speech never goes into a public repository or a shared test set), `settings.json`, `allow.txt`.

## Server

```sh
cd core
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
cc -O3 -shared -o libbiquad.dylib biquad.c          # for the panel
echo "you@example.com" > allow.txt                  # Tailscale logins allowed in
./run-server.sh                                     # caffeinate -s + tailscale serve --https=8770 (tailnet only)
```

Autostart: `./install-autostart.sh` installs a launchd LaunchAgent (`com.markin.tirgum-core`) that starts
`run-server.sh` at login and restarts it if it stops (log: `~/Library/Logs/tirgum-core.log`);
`./install-autostart.sh --remove` takes it away.

- Access: only through Tailscale Serve, only logins listed in `allow.txt` or `TIRGUM_ALLOW` (the
  `Tailscale-User-Login` header). The server listens on 127.0.0.1 only. Funnel is never used.
- Several devices at once: the models are loaded once; each connection has its own recognizer stream. A new
  connection is refused (`busy`, with the reason) over `TIRGUM_MAX_SESSIONS` (4) or below `TIRGUM_MIN_FREE_MB` (600) of
  free memory.
- The Mac says `hb` every second; the phone shows «Мак недоступен» after 3 s of silence and reconnects by itself.
  A backlog over 3 s on the Mac is dropped, not queued.
- Every session is recorded: `recordings/<time>-<device>-<n>.wav` (16 kHz) and `.jsonl` (the phrases).
- The Mac sleeps with the lid closed whatever `caffeinate` does; `pmset disablesleep` is not used.

Check: `./venv/bin/python test_client.py some-hebrew.wav` (with `server.py --dev` for a local test without Serve).
