"""The final translation of a settled phrase with MiLMMT-46 4B (Xiaomi's translation model on Gemma 3, 4-bit MLX, on the
Mac's GPU); Bergamot keeps the live drafts and stays the fallback.

Why: measured 17.12 (my Russian references, one rater) the meaning was right in 86 of 100 Common Voice phrases with
MiLMMT against 65 with Bergamot, and in 24 of 27 phrases of real calls against 16; chrF 64.3 against 56.2.
Bergamot pivots through English and loses gender, word order and idioms.

How:
- a settled card (its final pass and Whisper's done) goes to MiLMMT once, in the background (`Translator.final_submit`):
  the session never waits for it. Run in line it held the audio up to 3 s (12 calls of 16.12 replayed in real time,
  17.12). Until it answers the card shows Bergamot's text; its `final` event goes out with MiLMMT's text, or with
  Bergamot's after `phrases.FINAL_MT_WAIT` (3 s). The drafts on the screen stay Bergamot, 0.05 s;
- the Hebrew goes as said, without the dictionary's term marks (MiLMMT copies them into the text: «на номер компания»);
  only when a dictionary name comes out garbled («Макби») it goes again with marks (clause_mt.Translator._final);
  numbers and menus said in words are digits first (translator_text.hebrew), as for Bergamot;
- MiLMMT's text is taken only when its figures agree with the Hebrew (number_guard: it dropped or changed a number in 2
  of 31 phrases with numbers), it has no Hebrew, and its length is sane; otherwise Bergamot translates as before;
- gender (gender.fix), the weekday guard and append_live's mismatch check run after it as after Bergamot
  (phrases._take_mt); every try is logged as `final_mt`.

MiLMMT runs in its own process on its own Python with mlx-lm (`TIRGUM_FINAL_MT_PY`, core/mt-venv: requirements-mt.txt),
loaded once; one queue for every session (`FinalMt.translate` holds a lock).

As a worker (FinalMt starts it):  python final_mt.py --worker MODEL_DIR
  stdin : one JSON line {"id":..., "he": "..."}
  stdout: {"t":"ready", "load_s":...} then one JSON line per request: {"id":..., "ru":..., "ms":..., ...} or {"id":..., "err":...}
"""
import json, os, re, select, subprocess, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL_REPO = "translate-studio/MiLMMT-46-4B-v1.0-4bit-MLX"
DEFAULT_PY = os.path.join(HERE, "mt-venv", "bin", "python")
DEFAULT_MODEL = os.path.join(HERE, "models", "milmmt-4b")
TIMEOUT_S = 6.0                     # one phrase; past this the worker is taken for stuck, stopped, and MiLMMT is off
PROMPT = "Translate this from Hebrew to Russian:\nHebrew: {he}\nRussian:"     # the model card's format
_HEBREW = re.compile(r"[֐-׿]")


def usable(he, ru, issues):
    """Why MiLMMT's text is not taken ('' when it is). `issues`: number_guard.check(he, ru)."""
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

    def __init__(self, python=None, model=None, log=print):
        self.python = python or os.environ.get("TIRGUM_FINAL_MT_PY") or DEFAULT_PY
        self.model = model or os.environ.get("TIRGUM_FINAL_MT_MODEL") or (DEFAULT_MODEL if os.path.isdir(DEFAULT_MODEL) else MODEL_REPO)
        self.log = log; self.lock = threading.Lock(); self.n = 0; self.dead = ""
        if not os.path.isfile(self.python): raise RuntimeError(f"no mlx-lm Python at {self.python} (TIRGUM_FINAL_MT_PY)")
        err = open(os.path.join(HERE, "final_mt.log"), "a")
        self.p = subprocess.Popen([self.python, "-I", os.path.abspath(__file__), "--worker", self.model], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=err, bufsize=0)
        line = self._read_line(300.0)                    # loading and the warm-up
        if not line or json.loads(line).get("t") != "ready":
            self.close(); raise RuntimeError(f"the MiLMMT worker did not start (see final_mt.log): {line!r}")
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

    def translate(self, he):
        if self.dead: raise RuntimeError(self.dead)
        t_wait = time.time()
        with self.lock:
            wait_ms = round((time.time() - t_wait) * 1000, 1)
            if self.dead: raise RuntimeError(self.dead)
            self.n += 1; t0 = time.time()
            try:
                self.p.stdin.write((json.dumps({"id": self.n, "he": he}, ensure_ascii=False) + "\n").encode()); self.p.stdin.flush()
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
    tok.add_eos_token("<end_of_turn>")             # the model ends a translation with Gemma's turn end
    greedy = make_sampler(temp=0.0)

    def run(he):
        t0 = time.perf_counter()
        prompt = PROMPT.format(he=he.strip())
        n_in = len(tok.encode(he))
        out = generate(model, tok, prompt=prompt, max_tokens=min(256, 3 * n_in + 24), sampler=greedy, verbose=False)
        ru = out.strip().split("\n")[0].strip()
        return {"ru": ru, "ms": round((time.perf_counter() - t0) * 1000, 1), "peak_mb": round(mx.get_peak_memory() / 1048576)}
    return run


def worker(model_dir):
    t = time.time()
    run = _engine(model_dir)
    for w in ("שלום", "אנא הקישו 2."): run(w)
    out = sys.stdout.buffer
    out.write((json.dumps({"t": "ready", "load_s": round(time.time() - t, 1)}) + "\n").encode()); out.flush()
    for line in sys.stdin.buffer:
        head = json.loads(line)
        try: r = {"id": head["id"], **run(head["he"])}
        except Exception as e: r = {"id": head["id"], "err": f"{type(e).__name__}: {e}"[:300]}
        out.write((json.dumps(r, ensure_ascii=False) + "\n").encode()); out.flush()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--worker": worker(sys.argv[2])
    else: sys.exit(__doc__)
