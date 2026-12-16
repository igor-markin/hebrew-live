# Tirgum core (the Mac as the server)

Hebrew → Russian on my own devices: phone and Mac, no cloud. Everything is computed here, on the Mac; the phone
(Hebrew Live for Android) and browsers are clients over Tailscale.

| File | What it is |
| --- | --- |
| `panel3.py` | The call panel (web UI on http://127.0.0.1:8766): call audio routes, AEC, noise suppression, recordings, translation in both directions |
| `xl_worker.py` | Recognition (ivrit-ai zipformer, sherpa-onnx) and translation (NLLB, CTranslate2) for the panel |
| `server.py` | Stage 1 server: phones send audio, get text back (protocol in the file's docstring) |
| `phrases.py` | One session's phrases: recognizer stream, pauses, cards, drafts and finals, Russian/English check |
| `append_live.py`, `clause_mt.py`, `live_text.py` | Phrase cutting and translation by clauses, ported from Hebrew Live for Android 0.35 (`AppendLive`, `ClauseMt`, `LiveText`) |
| `translator_text.py`, `menu_words.py`, `number_guard.py`, `weekday_guard.py`, `gender.py`, `terms.py` | The phone's rules around the translator: numbers, menus, weekdays, gender, shared terms and the dictionary |
| `mt_bergamot.py`, `bergamot/` | Firefox's translator (Bergamot) through a small C shim; `setup-translator.sh` builds it and fetches the models |
| `foreign.py` | Hears a phrase again with Parakeet when it looks Russian or English |
| `replay.py` | Replays recordings offline through the new and the old logic and prints the lags |
| `test_client.py` | Sends a WAV to the server as a phone would |
| `blue_tts.py` | Hebrew TTS in my voice (runs in a separate Python, `$BLUE_PY`) |
| `webaec.py`, `resamp.py`, `dfn_worker.py`, `biquad.c` | AEC/APM, resampling, DeepFilterNet worker, hum notch |

Not in the repository (see `.gitignore`): `models/`, `voices/` (my voice clone), `presets/`, recordings and every WAV
(other people's speech never goes into a public repository or a shared test set), `settings.json`, `allow.txt`, and
the private data below.

## Server

```sh
cd core
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
./setup-translator.sh                               # Bergamot engine + models + word lists (needs cmake, ninja)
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

## Phrases and translation

The phone's logic (Hebrew Live for Android 0.35) runs here: a phrase is cut at a sentence end, a pause
(`TIRGUM_PAUSE`, 0.8 s) or, in long speech without pauses, at a clause boundary after 5 s (8 s at most); each open phrase
gets a draft translation in `partial.ru` and in `card` events, and its final pass when it closes. Old clients see the
same `partial`/`final` events as before.

The other side's gender (call mode): the Russian «я» and past tense follow the gender of the one speaking. The server
guesses it from the Hebrew («אני מתקשרת») and keeps the first guess; a client may set it instead with
`"other_gender": "m"|"f"|null` in `hello` or a `{"t":"gender","other":"m"|"f"|null}` frame at any time (the phone's
👩/👨 button). A set value is pinned: the Hebrew guess no longer changes it (a phrase whose own Hebrew shows the gender still
follows it, as on the phone); `null`
goes back to the guess. It applies to the next translations, not to cards already shown, and each change goes into the
session's `.jsonl` (`"t":"other_gender"`). Clients that send nothing work as before.

Translator: Bergamot (Mozilla tiny he→en + en→ru), about 15 ms a phrase (median, one thread) and 60 MB of memory,
against about 400 ms and 1.4 GB for NLLB 1.3B; `TIRGUM_MT=nllb` switches back. Measured on replays of real calls; a
4B LLM (MiLMMT, MLX) translated clean sentences best but took about 500 ms and 2.2 GB and invents text on noisy
recognition, so it is not used.

Private data, never committed, loaded from local paths:

- `TIRGUM_VOCABULARY` (default `vocabulary.json`): the shared dictionary, the same JSON as Hebrew Live's;
- `TIRGUM_CORE` (default `tirgum-core/`): `terms.tsv` of the shared terms;
- `TIRGUM_LEX` (default `lex/`): word lists for the Russian/English check (`setup-translator.sh` fetches them).

Without them the server still runs, with fewer rules. `TIRGUM_FOREIGN=0` turns the Russian/English check (Parakeet,
about 700 MB) off.

Replay: `./venv/bin/python replay.py recordings/<name>.wav` prints the phrases and their lags (`--old` for the old logic).
