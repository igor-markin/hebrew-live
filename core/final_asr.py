"""The final pass of a phrase with Whisper: a closed card's audio is heard again by ivrit-ai whisper-large-v3-turbo (MLX,
on the Mac's GPU) and its text replaces the zipformer's when two checks pass.

Why: on real calls most translation errors came from the streaming zipformer (names, rare words). On a real call of
16.12 (20 phrases) Whisper turbo had 3 % WER against 12 % for the zipformer as heard live.

How, measured on that call (Apple M5):
- the encoder always reads a 30 s window (about 0.33 s whatever the phrase's length; a shorter window breaks this
  model: repeated and made-up words), the decoder about 4 ms a token;
- the zipformer's text is the draft for speculative decoding: tokens of the draft that follow the last two decoded
  tokens are checked in one decoder pass and kept while they match greedy decoding, so the text is exactly the greedy
  one; about 60 % of the tokens came from the draft, 0.37 s a phrase (median; 0.42 s at most) instead of 0.42 s;
- the checks: less than `min_speech` seconds of speech (0.5) is not sent to Whisper (it makes up «תודה רבה» from
  a breath), and a Whisper text farther than `max_cer` (0.5, character error rate) from the draft is not taken
  (correct phrases of that call were at most 0.26 from the draft, made-up ones 0.57-1.0).

Whisper runs in its own process on its own Python with MLX (`TIRGUM_FINAL_PY`, see README.md), loaded once; every
session's phrases go through one queue (`FinalAsr.hear` holds a lock), so the GPU does one phrase at a time.

As a worker (FinalAsr starts it):  python final_asr.py --worker MODEL_DIR
  stdin : 4-byte little-endian length + JSON {"id":..., "n": samples, "draft": "...", "prompt": "..."} + n float32 samples (16 kHz)
  stdout: {"t":"ready", "load_s":...} then one JSON line per request: {"id":..., "text":..., "ms":..., ...} or {"id":..., "err":...}
"""
import json, os, re, select, struct, subprocess, sys, threading, time, unicodedata

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
RATE = 16000
MODEL_REPO = "mlx-community/ivrit-ai-whisper-large-v3-turbo-mlx"
DEFAULT_PY = os.path.join(HERE, "mlx-venv", "bin", "python")
DEFAULT_MODEL = os.path.join(HERE, "models", "whisper-turbo-mlx")
TOLERANCE = .05                     # s: a Whisper word may start this long after the zipformer's last word and still count
TIMEOUT_S = 15.0                    # one phrase; past this the worker is taken for stuck, stopped, and the pass is off
# The decoder's prompt on calls (Whisper's previous-text slot): «a phone call with a service centre. Please press the
# number.» Measured 17.12 with this engine on 169 call phrases (150 IVR, 19 live speech; the max_cer check applied): IVR WER
# 17.0 % instead of 23.8 %, a menu's «press N» right in 91 % of the phrases instead of 43 %, live speech 10.2 % instead
# of 9.5 %, 0.40 s a phrase instead of 0.42 s (median); Common Voice at 8 kHz (mlx_whisper.transcribe, same model) WER
# 12.1 % instead of 11.9 %. Not in meetings: on the meetup of 14.12 (1189 cards of the talk, against large-v3's text)
# WER 46.6 % instead of 45.4 %, the first words of a card dropped, and the prompt itself written out in 26 cards.
# TIRGUM_FINAL_PROMPT sets another call prompt, "" none.
DEFAULT_PROMPT = "שיחת טלפון עם מוקד שירות. אנא הקישו את המספר."


# ------------------------------------------------------------------ the checks (plain Python, the server's side)
_MARKS = re.compile(r"[^\w\s]|_")


def norm(text):
    """Letters and digits only, for comparing two hearings: no niqqud, punctuation or bidi marks."""
    s = ''.join(ch for ch in unicodedata.normalize("NFD", text or "") if not unicodedata.combining(ch))
    s = s.replace('‎', ' ').replace('‏', ' ').replace('‫', ' ').replace('‬', ' ')
    return ' '.join(_MARKS.sub(' ', s).split())


def cer(ref, hyp):
    """Character error rate of `hyp` against `ref` (Levenshtein over characters / len(ref)); 1.0 when one is empty."""
    a, b = norm(ref), norm(hyp)
    if not a or not b: return 0.0 if a == b else 1.0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] / len(a)


def decide(draft, heard, max_cer):
    """(take Whisper's text?, reason when not, cer)."""
    if not norm(heard): return False, "empty", None
    d = cer(draft, heard)
    if d > max_cer: return False, "far", d
    return True, "", d


def trim(words, own_start, own_end, prev_tail="", next_head="", draft=""):
    """Whisper's words of one card without the neighbours' words its audio margin let in. `words`: [text, start, end]
    (seconds in the card's audio; text with its leading space, punctuation as its own items). Dropped from the end: words
    that start after `own_end` (the zipformer's last word of this card, + TOLERANCE), and words that repeat the first words
    of the next card (`next_head`) and are not where the draft ends, and words after the one that ends the draft (when the
    draft's last word is among Whisper's last three): speech after it belongs to the next card, which the zipformer may
    not have heard yet when this one closes, and the zipformer's last word comes 0.05-0.5 s late, so time alone lets the
    next word in. From the start, the same against `own_start` (the previous card's last word) and its last words
    (`prev_tail`); words before the draft's first one stay (the zipformer may have lost them). Returns (text, dropped)."""
    ws = [list(w) for w in words]
    is_word = lambda w: bool(norm(w[0]))
    dropped = []
    dw = norm(draft).split(); nh = norm(next_head).split(); pt = norm(prev_tail).split()

    def last_word():
        for i in range(len(ws) - 1, -1, -1):
            if is_word(ws[i]): return i
        return None
    ends_draft = None                              # Whisper's word that ends the draft, among its last three words
    if dw:
        idx = [k for k, x in enumerate(ws) if is_word(x)][-3:]
        ends_draft = next((k for k in reversed(idx) if norm(ws[k][0]) == dw[-1]), None)
    while True:                                   # the end
        i = last_word()
        if i is None: break
        w = norm(ws[i][0])
        late = ws[i][1] > own_end + TOLERANCE
        tail = [norm(x[0]) for x in ws[:i + 1] if is_word(x)]
        echo = bool(nh) and w in nh[:2] and (not dw or dw[-1] != w) and len(tail) > 1
        after = ends_draft is not None and i > ends_draft
        if not (late or echo or after): break
        dropped += [x[0].strip() for x in ws[i:] if is_word(x)]; ws = ws[:i]
        while ws and not is_word(ws[-1]) and ws[-1][0].strip() not in ".?!": ws = ws[:-1]
    while True:                                   # the start
        i = next((k for k, x in enumerate(ws) if is_word(x)), None)
        if i is None: break
        w = norm(ws[i][0])
        early = ws[i][2] < own_start + TOLERANCE
        echo = bool(pt) and w in pt[-2:] and (not dw or dw[0] != w) and sum(is_word(x) for x in ws) > 1
        if not (early or echo): break
        dropped.append(ws[i][0].strip()); ws = ws[i + 1:]
        while ws and not is_word(ws[0]): ws = ws[1:]
    return ''.join(w[0] for w in ws).strip(), dropped


# ------------------------------------------------------------------ the client (the server's Python)
class FinalAsr:
    """The worker process and its queue. `hear(audio, draft, call)` -> {"text", "ms", ...}; raises when the worker is
    gone. A call's phrase is decoded after `prompt`, a meeting's after none."""

    def __init__(self, python=None, model=None, min_speech=None, max_cer=None, log=print):
        self.python = python or os.environ.get("TIRGUM_FINAL_PY") or DEFAULT_PY
        self.model = model or os.environ.get("TIRGUM_FINAL_MODEL") or DEFAULT_MODEL
        self.min_speech = float(os.environ.get("TIRGUM_FINAL_MIN_SPEECH", "0.5")) if min_speech is None else min_speech
        self.max_cer = float(os.environ.get("TIRGUM_FINAL_MAX_CER", "0.5")) if max_cer is None else max_cer
        self.prompt = os.environ.get("TIRGUM_FINAL_PROMPT", DEFAULT_PROMPT).strip()
        self.log = log; self.lock = threading.Lock(); self.n = 0; self.dead = ""
        if not os.path.isfile(self.python): raise RuntimeError(f"no MLX Python at {self.python} (TIRGUM_FINAL_PY)")
        err = open(os.path.join(HERE, "final_asr.log"), "a")
        self.p = subprocess.Popen([self.python, "-I", os.path.abspath(__file__), "--worker", self.model], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=err, bufsize=0)
        line = self._read_line(300.0)                    # loading and the warm-up
        if not line or json.loads(line).get("t") != "ready":
            self.close(); raise RuntimeError(f"the Whisper worker did not start (see final_asr.log): {line!r}")
        self.load_s = json.loads(line).get("load_s")

    def _read_line(self, timeout):
        buf = b""; end = time.time() + timeout
        while not buf.endswith(b"\n"):
            left = end - time.time()
            if left <= 0 or not select.select([self.p.stdout], [], [], left)[0]: return None
            ch = self.p.stdout.read(1)
            if not ch: return None
            buf += ch
        return buf.decode()

    def hear(self, audio, draft="", call=True):
        asked = time.time()
        with self.lock:
            wait_ms = round((time.time() - asked) * 1000, 1)
            if self.dead: raise RuntimeError(self.dead)
            self.n += 1
            x = np.ascontiguousarray(audio, np.float32)
            head = json.dumps({"id": self.n, "n": len(x), "draft": draft or "", "prompt": self.prompt if call else ""},
                              ensure_ascii=False).encode()
            t0 = time.time()
            try:
                self.p.stdin.write(struct.pack("<I", len(head)) + head + x.tobytes()); self.p.stdin.flush()
                line = self._read_line(TIMEOUT_S)
            except (BrokenPipeError, OSError) as e:
                line = None; self.dead = f"worker: {e}"
            if line is None:
                self.dead = self.dead or ("worker stopped" if self.p.poll() is not None else f"no answer in {TIMEOUT_S:.0f} s")
                self.close(); raise RuntimeError(self.dead)
            r = json.loads(line)
            if "err" in r: raise RuntimeError(r["err"])
            r["wall_ms"] = round((time.time() - t0) * 1000, 1); r["wait_ms"] = wait_ms
            return r

    def close(self):
        try:
            if self.p.poll() is None: self.p.kill()
        except Exception:
            pass


# ------------------------------------------------------------------ the worker (its own Python, with MLX)
def _engine(model_dir):
    import mlx.core as mx
    from mlx_whisper import load_models, whisper as W
    from mlx_whisper.audio import log_mel_spectrogram, N_FRAMES, N_SAMPLES
    from mlx_whisper.decoding import DecodingTask, DecodingOptions
    from mlx_whisper import timing

    def qkv(self, q, k, v, mask=None):
        # mlx_whisper's causal mask assumes one new token after the cache; speculation feeds several at once
        n_batch, n_ctx, n_state = q.shape; n_k = k.shape[1]
        scale = (n_state // self.n_head) ** -0.25
        q = q.reshape(*q.shape[:2], self.n_head, -1).transpose(0, 2, 1, 3) * scale
        k = k.reshape(*k.shape[:2], self.n_head, -1).transpose(0, 2, 3, 1) * scale
        v = v.reshape(*v.shape[:2], self.n_head, -1).transpose(0, 2, 1, 3)
        qk = q @ k
        if mask is not None: qk = qk + mask[n_k - n_ctx:n_k, :n_k]
        w = mx.softmax(qk, axis=-1, precise=True)
        return (w @ v).transpose(0, 2, 1, 3).reshape(n_batch, n_ctx, n_state), qk
    W.MultiHeadAttention.qkv_attention = qkv

    model = load_models.load_model(model_dir, dtype=mx.float16)
    tasks = {}

    def task_for(prompt):           # the prompt moves the first sampled token: its own initial tokens and logit filters
        if prompt not in tasks:
            tasks[prompt] = DecodingTask(model, DecodingOptions(language="he", task="transcribe", temperature=0.0, fp16=True,
                                                                without_timestamps=False, prompt=prompt or None))
        return tasks[prompt]
    task = task_for(""); tok = task.tokenizer; eot = tok.eot
    max_tokens = model.dims.n_text_ctx // 2

    def next_token(task, prefix, row):
        t = mx.array([prefix])
        for f in task.logit_filters: row = f.apply(row, t)
        return int(mx.argmax(row, axis=-1).item())

    def run(audio, draft="", prompt="", ngram=2, max_prop=16):
        t0 = time.perf_counter()
        task = task_for(prompt.strip()); init = list(task.initial_tokens); sb = task.sample_begin
        x = np.zeros(N_SAMPLES, np.float32); x[:min(len(audio), N_SAMPLES)] = audio[:N_SAMPLES]   # the 30 s window, as trained
        mel = log_mel_spectrogram(x, n_mels=model.dims.n_mels)[:N_FRAMES]
        mx.eval(mel); tm = time.perf_counter()
        xa = model.encoder(mel.astype(mx.float16)[None]); mx.eval(xa)
        t1 = time.perf_counter()
        dt = tok.encode(" " + draft.strip()) if draft and draft.strip() else []
        toks = list(init); inp = toks; kv = None; n_prop = 0; steps = acc = prop = 0
        while len(toks) - sb < max_tokens:
            logits, kv, _ = model.decoder(mx.array([inp]), xa, kv_cache=kv); steps += 1
            logits = logits.astype(mx.float32)[0]
            keep = len(toks) - n_prop; k = 0; nxt = eot
            for j in range(len(inp) - 1 - n_prop, len(inp)):     # row j predicts the token after toks[:keep + k]
                g = next_token(task, toks[:keep + k], logits[j:j + 1])
                if k < n_prop and g == toks[keep + k]: k += 1; continue
                nxt = g; break
            acc += k; prop += n_prop
            if k < n_prop:                                       # the rejected proposals leave the tokens and the cache
                cut = n_prop - k; toks = toks[:-cut]
                kv = [((a[:, :-cut], b[:, :-cut]), c) for (a, b), c in kv]
            if nxt == eot: break
            toks.append(nxt); inp = [nxt]; n_prop = 0
            if dt and len(toks) - sb + max_prop < max_tokens:   # prompt lookup: the last tokens found in the draft
                tail = toks[-ngram:]
                for i in range(len(dt) - ngram, -1, -1):
                    if dt[i:i + ngram] == tail:
                        p = dt[i + ngram:i + ngram + max_prop]
                        if p: toks += p; inp = [nxt] + p; n_prop = len(p)
                        break
        t2 = time.perf_counter()
        text_tokens = [t for t in toks[sb:] if t < eot]
        text = tok.decode(text_tokens).strip()
        words = []
        if text_tokens:     # each word's time in the audio: cross-attention alignment (DTW), as mlx_whisper's word timestamps
            model.forward_with_cross_qk = lambda _mel, tokens: model.decoder(tokens, xa)[0::2]
            for w in timing.find_alignment(model, tok, text_tokens, mel, min(len(audio) // 160, N_FRAMES)):
                if w.word.strip(): words.append([w.word, round(float(w.start), 2), round(float(w.end), 2)])
        t3 = time.perf_counter()
        return {"text": text, "words": words, "ms": round((t3 - t0) * 1000, 1), "mel_ms": round((tm - t0) * 1000, 1),
                "enc_ms": round((t1 - tm) * 1000, 1), "dec_ms": round((t2 - t1) * 1000, 1), "align_ms": round((t3 - t2) * 1000, 1),
                "tokens": len(toks) - sb, "steps": steps, "accepted": acc, "proposed": prop,
                "peak_mb": round(mx.get_peak_memory() / 1048576)}
    return run


def worker(model_dir):
    t = time.time()
    run = _engine(model_dir)
    for _ in range(2): run(np.zeros(RATE, np.float32) + np.float32(1e-4) * np.random.randn(RATE).astype(np.float32))
    out = sys.stdout.buffer
    out.write((json.dumps({"t": "ready", "load_s": round(time.time() - t, 1)}) + "\n").encode()); out.flush()
    inp = sys.stdin.buffer
    while True:
        h = inp.read(4)
        if len(h) < 4: return
        head = json.loads(inp.read(struct.unpack("<I", h)[0]))
        x = np.frombuffer(inp.read(head["n"] * 4), np.float32)
        try: r = {"id": head["id"], **run(x, head.get("draft", ""), head.get("prompt", ""))}
        except Exception as e: r = {"id": head["id"], "err": f"{type(e).__name__}: {e}"[:300]}
        out.write((json.dumps(r, ensure_ascii=False) + "\n").encode()); out.flush()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--worker": worker(sys.argv[2])
    else: sys.exit(__doc__)
