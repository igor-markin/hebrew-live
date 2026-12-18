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
| `admin.py`, `admin.html` | The admin page (`/admin`): status, pause/restart/stop, settings, recorded calls |
| `blue_tts.py` | Hebrew TTS in my voice (runs in a separate Python, `$BLUE_PY`) |
| `silero_tts.py`, `setup-silero.sh` | The Russian voice (Silero v5_6_ru, xenia / aidar by the other side's gender; CC BY-NC 4.0, non-commercial) in a separate Python (`$SILERO_PY`); `TIRGUM_RU_VOICE=blue` brings back BlueTTS, which is also used when Silero fails |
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
recognition, so it does not write the drafts; a translation model gives the settled phrases their final text (below).

Private data, never committed, loaded from local paths:

- `TIRGUM_VOCABULARY` (default `vocabulary.json`): the shared dictionary, the same JSON as Hebrew Live's;
- `TIRGUM_CORE` (default `tirgum-core/`): `terms.tsv` of the shared terms;
- `TIRGUM_LEX` (default `lex/`): word lists for the Russian/English check (`setup-translator.sh` fetches them).

Without them the server still runs, with fewer rules. `TIRGUM_FOREIGN=0` turns the Russian/English check (Parakeet,
about 700 MB) off.

Replay: `./venv/bin/python replay.py recordings/<name>.wav` prints the phrases and their lags (`--old` for the old logic).
Tests (synthetic text only): `./venv/bin/python -m unittest test_ivr_menu`.

Phone menus: a button («אנא הקישו 6», «הקישו כוכבית 1») ends the card of the item it belongs to. An item that ends with a
full stop before its button (a card after a button card, with no «press» of its own) waits up to 3 s for the next word:
«please» or «press» goes on in it, anything else starts a new card. A phrase whose Hebrew is too far from Hebrew
(`foreign.NOT_HEBREW`) shows only what was heard in Russian or English, or «[другой язык]».

## Whisper's final pass (optional)

With `TIRGUM_FINAL_ASR=whisper` every closed phrase is heard again by ivrit-ai whisper-large-v3-turbo on the Mac's GPU
(`final_asr.py`, MLX) before its last `card` and its `final` go out. The zipformer stays for the live text and the
drafts. Whisper's text and a new Bergamot translation replace the zipformer's when both checks pass:

- the phrase has at least `TIRGUM_FINAL_MIN_SPEECH` (0.5) seconds of speech. Below that Whisper makes up words from a
  breath («תודה רבה»);
- Whisper's text is within `TIRGUM_FINAL_MAX_CER` (0.5, character error rate) of the zipformer's.

Whisper hears a card with a margin of audio around it, so words of the neighbouring cards can get in. `final_asr.trim`
drops them before the checks. It uses Whisper's word times (cross-attention alignment, about 10 ms) and the neighbours'
texts. At the end it drops words after the zipformer's last word of the card, because they belong to the next card;
at the start, the previous card's words. Words before the zipformer's first word stay, since the zipformer may have
lost them.

Such events carry `"asr": "whisper"`. Clients that do not know the field ignore it. Each try goes to the session's
`.jsonl` as `final_asr`: both texts, both translations, the CER, the milliseconds, and why Whisper's text was not taken
(`short`, `far`, `same`, `empty`, `mt`, `error`).

Whisper runs in its own process on its own Python, loaded once. All sessions share one queue, so the GPU hears one
phrase at a time. The zipformer's text is the draft for speculative decoding: the result is the same as greedy decoding,
only faster. Measured on a real call (Apple M5): 0.37–0.39 s a phrase (median), about 2.1 GB on the GPU and 2.5 GB in
all. WER 2 % against 12 % without it.

Setup, once (about 1.1 GB of packages and 1.6 GB of model):

```sh
cd core
uv venv -p python3.12 mlx-venv && VIRTUAL_ENV=$PWD/mlx-venv uv pip install -r requirements-mlx.txt
mlx-venv/bin/hf download mlx-community/ivrit-ai-whisper-large-v3-turbo-mlx \
    --revision 53ad8c6cd8b32eb0303f093a404ae13c1b1d567f --local-dir models/whisper-turbo-mlx
```

| Variable | Default | What |
| --- | --- | --- |
| `TIRGUM_FINAL_ASR` | off | `whisper` turns the final pass on |
| `TIRGUM_FINAL_PY` | `core/mlx-venv/bin/python` | the Python with MLX (`requirements-mlx.txt`) |
| `TIRGUM_FINAL_MODEL` | `core/models/whisper-turbo-mlx` | the model folder (or a Hugging Face repo id) |
| `TIRGUM_FINAL_MIN_SPEECH` | `0.5` | seconds of speech a phrase needs to be heard again |
| `TIRGUM_FINAL_MAX_CER` | `0.5` | how far Whisper's text may be from the zipformer's |
| `TIRGUM_FINAL_PROMPT` | a phone-call prompt (`DEFAULT_PROMPT` in `final_asr.py`) | Whisper's decoder prompt on calls (not in meetings); empty turns it off |
| `TIRGUM_FINAL_MIN_FREE_MB` | `3000` | below this much free memory at start Whisper is not loaded |

For the server started at login (launchd), put the variables into `core/server.env` (not committed), one per line,
for example `TIRGUM_FINAL_ASR=whisper`. `run-server.sh` reads that file. Then restart the server with
`launchctl kickstart -k gui/$(id -u)/com.markin.tirgum-core`.

### Hy-MT3: the final translation

With `TIRGUM_FINAL_MT=hymt` every settled phrase is translated again by Hy-MT3 1.8B (Tencent, 6-bit MLX, `final_mt.py`)
in the background, with the dictionary's terms said in the phrase as reference translations, and its text replaces
Bergamot's when its numbers agree with the Hebrew and the usual checks pass; the drafts stay Bergamot. It replaced
MiLMMT-46 4B on 18.12: chrF 66.5 against 64.3 on the eval set, about the same meaning, all numbers right, 1.6 GB against
about 3 GB. `milmmt`, the earlier value, also turns it on. It runs in its own Python (`core/mt-venv`,
`requirements-mt.txt`) with the model in `core/models/hy-mt3-1.8b-6bit` (`translate-studio/Hunyuan-MT3-1.8B-6bit-MLX`,
Apache-2.0):

    uv venv -p 3.12 mt-venv && VIRTUAL_ENV=$PWD/mt-venv uv pip install -r requirements-mt.txt
    hf download translate-studio/Hunyuan-MT3-1.8B-6bit-MLX --revision a01dd0c0bf2478e3cdb7b5edc7936648f529209e --local-dir models/hy-mt3-1.8b-6bit

| Variable | Default | What |
|---|---|---|
| `TIRGUM_FINAL_MT` | off | `hymt` turns the final translation on with Hy-MT3, `gemma` with Gemma 4 E4B on LiteRT |
| `TIRGUM_FINAL_MT_PY` | `core/mt-venv/bin/python` (`gemma`: `core/litert-venv/bin/python`) | the Python with mlx-lm (litert-lm) |
| `TIRGUM_FINAL_MT_MODEL` | `core/models/hy-mt3-1.8b-6bit` (`gemma`: `core/models/gemma-4-E4B-it.litertlm`) | the model folder or file (or a Hugging Face repo id) |
| `TIRGUM_FINAL_MT_CACHE` | the model's folder | `gemma`: where LiteRT keeps its compiled GPU cache (~2.2 GB) |
| `TIRGUM_FINAL_MT_MIN_FREE_MB` | `3000` | below this much free memory at start the final translator is not loaded |

`/health` says `final_mt`; the session log has a `final_mt` line for every phrase (taken, or why not).

**Gemma 4 E4B on LiteRT** (`TIRGUM_FINAL_MT=gemma`): the same worker, prompt, dictionary terms and checks, with Gemma 4
E4B (`litert-community/gemma-4-E4B-it-litert-lm`, Apache-2.0, 3.5 GB) on LiteRT-LM's GPU engine, greedy and with
thinking off. Measured 18.12 on the same eval set: chrF 64.6 against 66.5 for Hy-MT3, meaning a tie (22:22 of 100
phrases; smoother Russian, more invented meaning), all 31 numbers right, 0.39 s a phrase (median); the first start
compiles for ~11 s, later ones ~1 s.

    uv venv -p 3.12 litert-venv && VIRTUAL_ENV=$PWD/litert-venv uv pip install --prerelease=allow -r requirements-litert.txt
    hf download litert-community/gemma-4-E4B-it-litert-lm gemma-4-E4B-it.litertlm --local-dir models

The server's log says `final asr on (…)` or `final asr off (why)`, and `/health` says it in `final_asr`. If the worker
stops or does not answer in 15 s, the pass turns itself off until the server restarts, and the phrases keep the
zipformer's text. To turn the pass off, remove the variable and restart the server.

Replay: `TIRGUM_FINAL_ASR=whisper ./venv/bin/python replay.py recordings/<name>.wav` prints how many phrases took
Whisper's text and how long it took.

## Admin page

`https://<mac>.<tailnet>.ts.net:8770/admin` (the same port and Tailscale Serve as the phones; no new port). In Russian,
for a phone screen too:

- **Состояние**: four tiles first (calls now, free memory, recognition, translation; a sign and a word with each), then up since, the git commit (and whether the code on disk is newer), live calls (device, mode, how long,
  the other side's gender), free memory, the models (recognizer, translator, Whisper and Hy-MT3 on/off and why, the language
  check; a warning when the free memory is below what a restart needs to load them), the dictionary's size, the last 50 lines of the log with errors marked. It refreshes every 3 s.
- **Управление**: pause new calls (they get `busy` with a message; live calls go on; a restart opens again), restart
  (live calls are closed after a confirm, their recordings finished; the process exits and launchd starts it again in
  about 10 s; the page waits for the new process), stop (asks for the word «СТОП»: the server closes and runs
  `launchctl bootout`, so it stays down until `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.markin.tirgum-core.plist`
  or `./install-autostart.sh` on the Mac; the page shows the exact command). Restart and stop need the server started
  by launchd (`install-autostart.sh`); started by hand, restart is refused.
- **Настройки**: the variables the code reads (Whisper's pass and its checks, the translator, the pause, the session
  and memory limits), with their defaults and the values running now. Saving validates them and writes
  `core/server.env`, keeping its other lines; «Применить и перезапустить» saves and restarts.
- **Звонки**: the recordings (time, device, length, phrases, Whisper taken), one call's phrases in Hebrew and Russian
  with the zipformer's and Whisper's texts and why Whisper's was not taken, Bergamot's and the final
  translations and why the final one was not taken, the gender changes, the audio (seek to a
  phrase), and delete (WAV and JSONL, after a confirm; not a call still going).

Access: every `/admin` request needs a `Tailscale-User-Login` from the allowlist, also with `--dev`. Changes are POST
only, with JSON and the page's per-process token (`X-Tirgum-Csrf`); cross-site requests are refused. `admin.py` answers
`/admin` itself on the server's connection (websockets alone takes only GET) and hands everything else to websockets.
`TIRGUM_LOG` (default `~/Library/Logs/tirgum-core.log`) is the log the page shows; `TIRGUM_LAUNCHD_LABEL` (default
`com.markin.tirgum-core`) is the launchd job it restarts and stops.

Tests (synthetic files only): `./venv/bin/python -m unittest test_admin` from `core/`.
