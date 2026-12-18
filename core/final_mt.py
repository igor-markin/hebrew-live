"""The final translation of a settled phrase with Hy-MT3 1.8B (Tencent's translation model, 6-bit MLX, on the Mac's GPU),
given the dictionary's terms as reference translations; Bergamot keeps the live drafts and stays the fallback.

Why: measured 18.12 on the set of 17.12 (Common Voice 100 + 30 gender phrases + 27 phrases of a real call, my Russian
references, one rater): chrF 66.5 against 64.3 for MiLMMT-46 4B (the final translator before) and 56.2 for Bergamot; the
meaning about as MiLMMT's (~87 of 100, ~25 of 27), all 31 numbers right, 0.38 s a phrase (median, low priority), 1.5 GB.
Without the terms it wrote «Рашион-Латцион», «Макбей»; with them «Ришон-ле-Цион», «Маккаби», «логопед».
Report: ~/Dev/assistant/out/tirgum/mt-small-mlx-2026-12-18.md (not in the repository).

How:
- a settled card (its final pass and Whisper's done) goes to the model once, in the background (`Translator.final_submit`):
  the session never waits for it. Until it answers the card shows Bergamot's text; its `final` event goes out with the
  model's text, or with Bergamot's after `phrases.FINAL_MT_WAIT` (3 s). The drafts on the screen stay Bergamot, 0.05 s;
- the Hebrew goes as said with the dictionary's terms found in it (terms.Terms.pairs) in Tencent's terminology prompt
  («Reference the following translations: X translates to Y»); a dictionary name still garbled is respelt
  (clause_mt._respell), else the text is not used; numbers and menus said in words are digits first (translator_text.hebrew);
- the model's text is taken only when its figures agree with the Hebrew (number_guard), it has no Hebrew, and its length
  is sane; otherwise Bergamot's stays;
- gender (gender.fix), the weekday guard and append_live's mismatch check run after it as after Bergamot
  (phrases._take_mt); every try is logged as `final_mt`.

The model runs in its own process on its own Python with mlx-lm (`TIRGUM_FINAL_MT_PY`, core/mt-venv: requirements-mt.txt),
loaded once; one queue for every session (`FinalMt.translate` holds a lock).

Gemma 4 E4B on LiteRT-LM (`TIRGUM_FINAL_MT=gemma`, Google's GPU engine on Metal) is the other engine: a model path ending in
.litertlm runs in the same worker on its own Python with litert-lm-nightly (`TIRGUM_FINAL_MT_PY`), with the same prompt,
greedy and with thinking off. Measured 18.12 on the same set: chrF 64.6 against 66.5 for Hy-MT3, meaning a tie (22:22 of
100), all 31 numbers right, 0.39 s a phrase (median); report ~/Dev/assistant/out/tirgum/gemma4-litert-2026-12-18/report.md.

As a worker (FinalMt starts it):  python final_mt.py --worker MODEL_DIR
  stdin : one JSON line {"id":..., "he": "...", "terms": [["he", "ru"], ...]}
  stdout: {"t":"ready", "load_s":...} then one JSON line per request: {"id":..., "ru":..., "ms":..., ...} or {"id":..., "err":...}
"""
import json, os, re, select, subprocess, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL_REPO = "translate-studio/Hunyuan-MT3-1.8B-6bit-MLX"     # Apache-2.0; revision a01dd0c0bf2478e3cdb7b5edc7936648f529209e
DEFAULT_PY = os.path.join(HERE, "mt-venv", "bin", "python")
DEFAULT_MODEL = os.path.join(HERE, "models", "hy-mt3-1.8b-6bit")
LITERT_PY = os.path.join(HERE, "litert-venv", "bin", "python")
LITERT_MODEL = os.path.join(HERE, "models", "gemma-4-E4B-it.litertlm")    # litert-community/gemma-4-E4B-it-litert-lm, Apache-2.0
TIMEOUT_S = 6.0                     # one phrase; past this the worker is taken for stuck, stopped, and the final translation is off
# Tencent's prompts (the Hy-MT3 model card); this 6-bit build has no chat template, so its format is written out here
ASK = "Translate the following text into Russian. Note that you must ONLY output the translated result without any additional explanation:\n\n{he}"
REFER = "Reference the following translations:\n{pairs}\n"
CHAT = "<\uff5chy_begin\u2581of\u2581sentence\uff5c><\uff5chy_User\uff5c>{user}<\uff5chy_Assistant\uff5c>"
_HEBREW = re.compile(r"[֐-׿]")


def usable(he, ru, issues):
    """Why the model's text is not taken ('' when it is). `issues`: number_guard.check(he, ru)."""
    if not ru or not re.search(r"\w", ru): return "empty"
    if _HEBREW.search(ru): return "hebrew"
    n_he, n_ru = len(he.split()), len(ru.split())
    if n_ru > 3 * n_he + 4 or n_ru * 3 < n_he: return "length"
    if issues: return "numbers"
    # counted (17.12 17:27): «הקישו 8 חדש למוקד התפתחות הילד» came out «нажмите 8, для … развития ребёнка — 8»
    said, told = _figures(he), _figures(ru)
    if any(told.count(d) > said.count(d) for d in set(told)): return "numbers"
    return ""


def _figures(text):
    """The numbers written in digits, «23 000» and «23,000» as one."""
    return re.findall(r"\d+", re.sub(r"(?<=\d)[\s\u00a0\u202f,.](?=\d{3}(?!\d))", "", text))


# ------------------------------------------------------------------ the client (the server's Python)
class FinalMt:
    """The worker process and its queue. `translate(he)` -> {"ru", "ms", ...}; raises when the worker is gone."""

    def __init__(self, python=None, model=None, log=print, engine="hymt"):
        """engine: "hymt" (Hy-MT3 on mlx-lm) or "gemma" (Gemma 4 E4B on LiteRT-LM); TIRGUM_FINAL_MT_PY / _MODEL override either."""
        self.engine = engine
        if engine == "gemma":
            self.python = python or os.environ.get("TIRGUM_FINAL_MT_PY") or LITERT_PY
            self.model = model or os.environ.get("TIRGUM_FINAL_MT_MODEL") or LITERT_MODEL
            if not os.path.isfile(self.model): raise RuntimeError(f"no Gemma model at {self.model} (TIRGUM_FINAL_MT_MODEL)")
        else:
            self.python = python or os.environ.get("TIRGUM_FINAL_MT_PY") or DEFAULT_PY
            self.model = model or os.environ.get("TIRGUM_FINAL_MT_MODEL") or (DEFAULT_MODEL if os.path.isdir(DEFAULT_MODEL) else MODEL_REPO)
        self.name = "gemma-4-e4b" if engine == "gemma" else "hy-mt3"
        self.log = log; self.lock = threading.Lock(); self.n = 0; self.dead = ""
        if not os.path.isfile(self.python): raise RuntimeError(f"no {'litert-lm' if engine == 'gemma' else 'mlx-lm'} Python at {self.python} (TIRGUM_FINAL_MT_PY)")
        err = open(os.path.join(HERE, "final_mt.log"), "a")
        self.p = subprocess.Popen([self.python, "-I", os.path.abspath(__file__), "--worker", self.model], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=err, bufsize=0)
        line = self._read_line(300.0)                    # loading and the warm-up
        if not line or json.loads(line).get("t") != "ready":
            self.close(); raise RuntimeError(f"the final translation's worker did not start (see final_mt.log): {line!r}")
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

    def translate(self, he, terms=()):
        if self.dead: raise RuntimeError(self.dead)
        t_wait = time.time()
        with self.lock:
            wait_ms = round((time.time() - t_wait) * 1000, 1)
            if self.dead: raise RuntimeError(self.dead)
            self.n += 1; t0 = time.time()
            try:
                self.p.stdin.write((json.dumps({"id": self.n, "he": he, "terms": [list(t) for t in terms]}, ensure_ascii=False) + "\n").encode()); self.p.stdin.flush()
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


# ------------------------------------------------------------------ the worker (its own Python, with mlx-lm)
def _engine(model_dir):
    import mlx.core as mx
    from mlx_lm import load, generate
    from mlx_lm.sample_utils import make_sampler
    model, tok = load(model_dir)
    greedy = make_sampler(temp=0.0)

    def run(he, terms=()):
        t0 = time.perf_counter()
        prompt = CHAT.format(user=prompt_of(he, terms))
        n_in = len(tok.encode(he))
        out = generate(model, tok, prompt=prompt, max_tokens=min(256, 3 * n_in + 24), sampler=greedy, verbose=False)
        ru = out.strip().split("\n")[0].strip()
        return {"ru": ru, "ms": round((time.perf_counter() - t0) * 1000, 1), "peak_mb": round(mx.get_peak_memory() / 1048576)}
    return run


def _engine_litert(model_path):
    """Gemma 4 on LiteRT-LM's GPU backend: the model's own chat template, thinking off, greedy. Compiled kernels and weights
    are cached next to the model (TIRGUM_FINAL_MT_CACHE overrides), so only the first start takes ~11 s."""
    import litert_lm as L
    cache = os.environ.get("TIRGUM_FINAL_MT_CACHE") or os.path.dirname(os.path.abspath(model_path))
    eng = L.Engine(model_path, backend=L.Backend.GPU(), cache_dir=cache, max_num_tokens=1024)
    nothink = L.ThinkingConfig(enable_thinking=False, thinking_token_budget=0)
    greedy = L.SamplerConfig(top_k=1, temperature=0.0)

    def text_of(m):
        c = m.get("content") if isinstance(m, dict) else getattr(m, "content", m)
        return "".join(x.get("text", "") for x in c if isinstance(x, dict)) if isinstance(c, list) else str(c)

    def run(he, terms=()):
        t0 = time.perf_counter()
        n_out = min(256, 3 * len(eng.tokenize(he)) + 24)
        conv = eng.create_conversation(thinking_config=nothink, sampler_config=greedy, max_output_tokens=n_out)
        try: out = text_of(conv.send_message(prompt_of(he, terms), thinking_config=nothink, max_output_tokens=n_out))
        finally: conv.close()
        ru = out.strip().split("\n")[0].strip()
        return {"ru": ru, "ms": round((time.perf_counter() - t0) * 1000, 1)}
    return run


def prompt_of(he, terms=()):
    """The user turn: Tencent's terminology prompt when the dictionary has terms for this phrase, its plain one otherwise."""
    refer = REFER.format(pairs="".join(f"{a} translates to {b}\n" for a, b in terms)) if terms else ""
    return refer + ASK.format(he=he.strip())


def worker(model_dir):
    t = time.time()
    run = _engine_litert(model_dir) if model_dir.endswith(".litertlm") else _engine(model_dir)
    for w in ("שלום", "אנא הקישו 2."): run(w)
    out = sys.stdout.buffer
    out.write((json.dumps({"t": "ready", "load_s": round(time.time() - t, 1)}) + "\n").encode()); out.flush()
    for line in sys.stdin.buffer:
        head = json.loads(line)
        try: r = {"id": head["id"], **run(head["he"], head.get("terms") or ())}
        except Exception as e: r = {"id": head["id"], "err": f"{type(e).__name__}: {e}"[:300]}
        out.write((json.dumps(r, ensure_ascii=False) + "\n").encode()); out.flush()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--worker": worker(sys.argv[2])
    else: sys.exit(__doc__)
