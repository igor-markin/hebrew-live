"""BlueTTS / BlueV3 Hebrew speech (T-734), ported from tirgum-live-mobile (formerly hebrew-live-mobile) blue/BlueTts.kt, BlueG2P.kt, BlueText.kt
(removed in fe62e30; upstream maxmelichov/BlueTTS `blue_onnx`, MIT; weights notmax123/BlueV3-onnx, RenikudPlus G2P).

Runs with $BLUE_PY (default ~/Dev/assistant/.venv) (Python 3.14: numpy + onnxruntime), NOT the panel venv.
Models: ~/.cache/hebrew-live/bluev3 (onnx/, voices/, frontend/renikud/).

As a worker (panel3.py starts it):  python blue_tts.py --serve
  stdin : {"id":..., "text":"...", "voice":"igor"|"noa"|..., "speaker":0|1|2, "target":0|1|2, "out":"/path.wav"}
  stdout: {"t":"ready"} then {"id":..., "path":..., "g2p_ms":..., "model_ms":..., "secs":...} or {"id":..., "err":...}
Output WAV: mono int16 48 kHz (resampled from the model's 44.1 kHz).
"""
import json, os, re, sys, time, unicodedata, wave
import numpy as np
import onnxruntime as ort

DIR = os.path.expanduser("~/.cache/hebrew-live/bluev3")
HERE = os.path.dirname(os.path.abspath(__file__))
VOICES_LOCAL = os.path.join(HERE, "voices")

# ------------------------------------------------------------------ text (BlueText.kt)
EMOJI = re.compile("[\U0001f600-\U0001f64f\U0001f300-\U0001f5ff\U0001f680-\U0001f6ff\U0001f700-\U0001f77f\U0001f780-\U0001f7ff"
                   "\U0001f800-\U0001f8ff\U0001f900-\U0001f9ff\U0001fa00-\U0001fa6f\U0001fa70-\U0001faff☀-⛿✀-➿"
                   "\U0001f1e6-\U0001f1ff]+")
AFFRICATES = [(re.compile(r"t͡s|t͡s|ts(?=\W|$)", re.I), "ʦ"), (re.compile(r"t͡ʃ|t͡ʃ|tʃ", re.I), "ʧ"),
              (re.compile(r"d͡ʒ|d͡ʒ|dʒ", re.I), "ʤ"), (re.compile(r"d͡z|d͡z|dz", re.I), "ʣ")]
REPLACE = [("“", '"'), ("”", '"'), ("‘", "'"), ("’", "'"), ("´", "'"), ("`", "'"), ("–", "-"), ("‑", "-"), ("—", "-"),
           ("_", " "), ("[", " "), ("]", " "), ("|", " "), ("^", " "), ("$", " ")]
TERMINAL = re.compile(r"[.!?;:,'\")\]}…。\\』】〉》›»]$")
TAG = re.compile(r"</?\w+>")
PUNCT = [",", ".", "!", "?", ";", ":", "'"]


def normalize_ipa(src, lang, final_period=True):
    t = unicodedata.normalize("NFD", src.strip()); t = EMOJI.sub("", t)
    for k, v in REPLACE: t = t.replace(k, v)
    t = re.sub("[♥☆♡©]", "", t)
    for p in PUNCT: t = t.replace(" " + p, p)
    for q in ('""', "''", "``"):
        while q in t: t = t.replace(q, q[0])
    if lang == "he": t = t.replace("r", "ʁ").replace("g", "ɡ")
    for pat, lig in AFFRICATES: t = pat.sub(lig, t)
    if lang == "he": t = t.replace("ʦ", "ts")
    t = re.sub(r"\s+", " ", t).strip()
    if final_period and not TERMINAL.search(t): t += "."
    return t


def encode_tagged(ipa, lang, c2i, pad, o="<", c=">", s="/"):
    text = normalize_ipa(TAG.sub("", ipa), lang); code = [ch for ch in lang.lower().split("-")[0] if "a" <= ch <= "z"]
    out = [c2i[o]] + [c2i[ch] for ch in code] + [c2i[c]]
    out += [c2i.get(ch, pad) for ch in text]
    out += [c2i[o], c2i[s]] + [c2i[ch] for ch in code] + [c2i[c]]
    return out


ONES = ["אפס", "אחת", "שתיים", "שלוש", "ארבע", "חמש", "שש", "שבע", "שמונה", "תשע"]
TEENS = ["עשר", "אחת עשרה", "שתים עשרה", "שלוש עשרה", "ארבע עשרה", "חמש עשרה", "שש עשרה", "שבע עשרה", "שמונה עשרה", "תשע עשרה"]
TENS = ["", "", "עשרים", "שלושים", "ארבעים", "חמישים", "שישים", "שבעים", "שמונים", "תשעים"]
HUNDREDS = ["", "מאה", "מאתיים", "שלוש מאות", "ארבע מאות", "חמש מאות", "שש מאות", "שבע מאות", "שמונה מאות", "תשע מאות"]
THOUSANDS = ["", "אלף", "אלפיים", "שלושת אלפים", "ארבעת אלפים", "חמשת אלפים", "ששת אלפים", "שבעת אלפים", "שמונת אלפים", "תשעת אלפים"]


def _join(parts):
    return " ".join(parts) if len(parts) < 2 else " ".join(parts[:-1]) + " ו" + parts[-1]


def _below1000(n):
    if n < 10: return ONES[n]
    parts = []
    if n >= 100: parts.append(HUNDREDS[n // 100])
    r = n % 100
    if 0 < r < 10: parts.append(ONES[r])
    elif 10 <= r < 20: parts.append(TEENS[r - 10])
    elif r >= 20:
        parts.append(TENS[r // 10])
        if r % 10: parts.append(ONES[r % 10])
    return _join(parts)


def number(n):
    if n < 0: return "מינוס " + number(-n)
    if n >= 1_000_000: return " ".join(ONES[int(d)] for d in str(n))
    parts = []; th, rest = n // 1000, n % 1000
    if th: parts.append(THOUSANDS[th] if th < 10 else _below1000(th) + " אלף")
    if rest or not parts: parts.append(_below1000(rest))
    return _join(parts)


PREFIXED = re.compile(r"(?<![^\W\d_])(?<!\d)([בלוהמשכ]{1,3})-?(\d+)(?::(\d\d))?")
PLAIN = re.compile(r"(?<![^\W\d_])(?<!\d)(\d+)(?::(\d\d))?(?!\d)")


def spell_numbers(src):
    t = re.sub(r"ש[\"״]ח", "שקלים", src); t = re.sub(r"\s*₪", " שקלים", t); t = re.sub(r"\s*%", " אחוז", t)
    def clock(h, m):
        return number(int(h)) + ("" if not m or int(m) == 0 else " ו" + number(int(m)))
    t = PREFIXED.sub(lambda m: m.group(1) + clock(m.group(2), m.group(3)), t)
    return PLAIN.sub(lambda m: clock(m.group(1), m.group(2)), t)


# ------------------------------------------------------------------ G2P (BlueG2P.kt)
def is_hebrew(c): return "א" <= c <= "ת"


class G2P:
    STRESS = "ˈ"

    def __init__(self, path, opts):
        self.s = ort.InferenceSession(path, opts, providers=["CPUExecutionProvider"])
        m = self.s.get_modelmeta().custom_metadata_map
        self.vocab = json.loads(m["vocab"])
        self.cons = {int(k): v for k, v in json.loads(m["consonant_vocab"]).items()}
        self.vow = {int(k): v for k, v in json.loads(m["vowel_vocab"]).items()}
        self.cls, self.sep = int(m["cls_token_id"]), int(m["sep_token_id"])
        self.constraints = json.loads(m["letter_consonant_constraints"])
        self.geresh = json.loads(m.get("geresh_map", "{}"))
        names = {i.name for i in self.s.get_inputs()}; self.gendered = {"speaker", "target_speaker"} <= names

    def phonemize(self, src, speaker=0, target=0):
        text = re.sub("[׳'`´]", "'", src); text = re.sub("[״\"\"]", '"', text)
        text = unicodedata.normalize("NFD", text); unk = self.vocab.get("[UNK]", 0)
        ids = np.array([[self.cls] + [self.vocab.get(ch, unk) for ch in text] + [self.sep]], np.int64)
        feed = {"input_ids": ids, "attention_mask": np.ones_like(ids)}
        if self.gendered:
            feed["speaker"] = np.array([speaker], np.int64); feed["target_speaker"] = np.array([target], np.int64)
        cl, vl, sl = [r[0] for r in self.s.run(["consonant_logits", "vowel_logits", "stress_logits"], feed)]
        vp = vl.argmax(-1)
        stressed = set()
        for m in re.finditer(r"\S+", text):
            toks = [i + 1 for i in range(m.start(), m.end()) if self.vow.get(int(vp[i + 1]), "∅") != "∅"]
            if toks: stressed.add(max(toks, key=lambda t: sl[t][1]))
        out = []
        for i, ch in enumerate(text):
            tok = i + 1
            if not is_hebrew(ch):
                if ch not in "'\"": out.append(ch)
                continue
            cid = int(cl[tok].argmax()); allowed = self.constraints.get(ch)
            if allowed is not None and cid not in allowed: cid = max(allowed, key=lambda a: cl[tok][a])
            cons = self.cons.get(cid, "∅")
            if ch in self.geresh and i + 1 < len(text) and text[i + 1] == "'": cons = self.geresh[ch]
            vow = self.vow.get(int(vp[tok]), "∅"); st = tok in stressed
            final = i + 1 >= len(text) or not text[i + 1].isalpha()
            if ch == "ח" and final and vow == "a":
                out.append((self.STRESS if st else "") + "aχ"); continue
            if cons != "∅": out.append(cons)
            if st and vow != "∅": out.append(self.STRESS)
            if vow != "∅": out.append(vow)
        return "".join(out)


# ------------------------------------------------------------------ TTS (BlueTts.kt)
class Voice:
    def __init__(self, ttl, dp, speed_scale):
        self.ttl = np.asarray(ttl, np.float32); self.dp = np.asarray(dp, np.float32); self.speed_scale = speed_scale or {}

    @staticmethod
    def from_json(o):
        t = lambda k: np.asarray(o[k]["data"], np.float32).reshape(o[k]["dims"])
        return Voice(t("style_ttl"), t("style_dp"), o.get("speed_scale"))

    def to_json(self, meta=None):
        return {"style_ttl": {"dims": list(self.ttl.shape), "data": self.ttl.tolist()},
                "style_dp": {"dims": list(self.dp.shape), "data": self.dp.tolist()},
                "speed_scale": self.speed_scale, "metadata": meta or {}}


class BlueTts:
    def __init__(self, d=DIR, threads=4, provider="cpu"):
        self.dir = d; on = os.path.join(d, "onnx")
        self.opts = ort.SessionOptions(); self.opts.intra_op_num_threads = threads
        self.opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        prov = ["CoreMLExecutionProvider", "CPUExecutionProvider"] if provider == "coreml" else ["CPUExecutionProvider"]
        S = lambda n: ort.InferenceSession(os.path.join(on, n), self.opts, providers=prov)
        self.duration = S("duration_predictor_style.onnx"); self.text_enc = S("text_encoder.onnx")
        vf = "vector_estimator.int8.onnx" if os.path.isfile(os.path.join(on, "vector_estimator.int8.onnx")) else "vector_estimator.onnx"
        self.vf = S(vf); self.vocoder = S("vocoder.onnx"); self.ref = None; self._S = S
        g = os.path.join(d, "frontend/renikud/model.int8.onnx")
        self.g2p = G2P(g if os.path.isfile(g) else os.path.join(d, "frontend/renikud/model.onnx"), self.opts)
        v = json.load(open(os.path.join(on, "vocab.json"))); self.pad = v.get("pad_id", 0); self.c2i = v["char_to_id"]
        lt = v["lang_tag"]; self.tag = (lt["open"], lt["close"], lt["slash"])
        cfg = json.load(open(os.path.join(on, "tts.json"))); ae, ttl = cfg["ae"], cfg["ttl"]
        self.sr = ae["sample_rate"]; f = ttl["chunk_compress_factor"]
        self.frame = ae["base_chunk_size"] * f; self.lat_ch = ttl["latent_dim"] * f
        inf = cfg["blue_release"]["inference"]
        self.steps = inf.get("steps", 8); self.cfg = inf.get("cfg_scale", 4.0); self.max_tok = inf.get("max_chunk_tokens", 300)
        self.join = inf.get("join_silence_s", 0.1); self.peak = inf.get("peak_limit", 0.95)
        self.ref_pad = cfg["blue_release"].get("reference", {}).get("pad_to_multiple", 3072)

    def stock(self, name):
        for d in (VOICES_LOCAL, os.path.join(self.dir, "voices")):
            p = os.path.join(d, name + ".json")
            if os.path.isfile(p): return Voice.from_json(json.load(open(p)))
        raise FileNotFoundError(name)

    def voice_from_wav(self, wav44):
        if len(wav44) < self.sr: raise ValueError("need at least 1 s")
        if self.ref is None: self.ref = self._S("reference_encoder.onnx")
        x = np.concatenate([wav44, np.zeros((self.ref_pad - len(wav44) % self.ref_pad) % self.ref_pad)]).astype(np.float32)
        ttl, dp = self.ref.run(None, {"wav": x[None]})[:2]
        return Voice(ttl, dp, {})

    def chunks(self, text):
        out, cur = [], ""
        for s in [s for s in re.split(r"(?<=[.!?…])\s+", text) if s.strip()]:
            if cur and (len(cur) + len(s) + 1) * 2 + 8 > self.max_tok: out.append(cur); cur = s
            else: cur = s if not cur else cur + " " + s
        if cur: out.append(cur)
        return out

    def synthesize(self, text, voice, speed=1.0, speaker=0, target=0, seed=None):
        t0 = time.perf_counter()
        ipa = [p for p in (self.g2p.phonemize(c, speaker, target) for c in self.chunks(spell_numbers(text))) if p.strip()]
        t1 = time.perf_counter(); rng = np.random.default_rng(seed)
        parts = [self.infer(encode_tagged(p, "he", self.c2i, self.pad, *self.tag), voice, speed, rng) for p in ipa]
        gap = np.zeros(int(self.join * self.sr), np.float32); wav = []
        for i, w in enumerate(parts):
            if i: wav.append(gap)
            wav.append(w)
        wav = np.concatenate(wav) if wav else np.zeros(0, np.float32)
        pk = float(np.max(np.abs(wav))) if len(wav) else 0
        if pk > self.peak: wav = wav * (self.peak / pk)
        return wav, ipa, (t1 - t0) * 1000, (time.perf_counter() - t1) * 1000

    def infer(self, ids, voice, speed, rng):
        n = len(ids); tid = np.array([ids], np.int64); tm = np.ones((1, 1, n), np.float32)
        raw = float(self.duration.run(None, {"text_ids": tid, "style_dp": voice.dp, "text_mask": tm})[0].reshape(-1)[0])
        secs = raw / max(speed * voice.speed_scale.get("he", 1.0), 1e-6)
        emb = self.text_enc.run(None, {"text_ids": tid, "style_ttl": voice.ttl, "text_mask": tm})[0]
        frames = max(1, -(-int(secs * self.sr) // self.frame))
        x = rng.standard_normal((1, self.lat_ch, frames)).astype(np.float32)
        lm = np.ones((1, 1, frames), np.float32); tot = np.array([self.steps], np.float32); cfg = np.array([self.cfg], np.float32)
        for st in range(self.steps):
            x = self.vf.run(None, {"noisy_latent": x, "text_emb": emb, "style_ttl": voice.ttl, "latent_mask": lm, "text_mask": tm,
                                   "current_step": np.array([st], np.float32), "total_step": tot, "cfg_scale": cfg})[0]
        return self.vocoder.run(None, {"latent": x})[0].reshape(-1).astype(np.float32)


def ru_ipa(text):
    """Russian IPA for BlueV3's «ru» (17.12, the translation read in Russian): espeak-ng's, without its tie marks."""
    import subprocess
    out = subprocess.run(["espeak-ng", "-v", "ru", "-q", "--ipa=3", text], capture_output=True, text=True, timeout=10).stdout
    return " ".join(out.replace("\u200d", "").replace("_", "").split())


def to16(w44):
    """44.1 kHz → 16 kHz through the spectrum (no aliasing), int16 bytes."""
    n = int(len(w44) * 16000 / 44100)
    if n < 2: return b""
    f = np.fft.rfft(w44)[: n // 2 + 1]
    y = np.fft.irfft(f, n) * (n / len(w44))
    return (np.clip(y, -1, 1) * 32767).astype("<i2").tobytes()


def to48(w44):
    n = int(len(w44) * 48000 / 44100)
    return np.interp(np.arange(n) * (44100 / 48000), np.arange(len(w44)), w44).astype(np.float32)


def write_wav(path, x, sr=48000):
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


def serve():
    prov = os.environ.get("BLUE_PROVIDER", "cpu")
    tts = BlueTts(threads=int(os.environ.get("BLUE_THREADS", "4")), provider=prov); cache = {}

    def voice(name):
        if name not in cache: cache[name] = tts.stock(name)
        return cache[name]
    for name in ("igor", "david", "noa"):                          # warm up: sessions compiled, voices loaded
        try: tts.synthesize("שלום", voice(name))
        except Exception: pass
    print(json.dumps({"t": "ready", "provider": prov}), flush=True)
    import threading, resource
    def usage():
        last = time.process_time(); t0 = time.time()
        while True:
            time.sleep(2); c = time.process_time(); now = time.time()
            print(json.dumps({"t": "usage", "cpu": round(100 * (c - last) / (now - t0), 1),
                              "rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // (1024 * 1024)}), flush=True)
            last, t0 = c, now
    threading.Thread(target=usage, daemon=True).start()
    for line in sys.stdin:
        try:
            j = json.loads(line)
            if j.get("lang") == "ru":                              # Russian, answered as base64 PCM 16 kHz (server.py)
                import base64
                t0 = time.perf_counter(); rng = np.random.default_rng(0); parts = []
                for c in tts.chunks(j["text"]):
                    ipa = ru_ipa(c)
                    if ipa: parts.append(tts.infer(encode_tagged(ipa, "ru", tts.c2i, tts.pad, *tts.tag), voice(j.get("voice", "adam")),
                                                   float(j.get("speed", 1.0)), rng))
                w = np.concatenate(parts) if parts else np.zeros(0, np.float32)
                pk = float(np.max(np.abs(w))) if len(w) else 0
                if pk > tts.peak: w = w * (tts.peak / pk)
                print(json.dumps({"id": j.get("id"), "pcm": base64.b64encode(to16(w)).decode(), "sr": 16000,
                                  "ms": round((time.perf_counter() - t0) * 1000), "secs": round(len(w) / tts.sr, 2)}), flush=True)
                continue
            w, ipa, g_ms, m_ms = tts.synthesize(j["text"], voice(j.get("voice", "igor")), float(j.get("speed", 1.0)),
                                                int(j.get("speaker", 0)), int(j.get("target", 0)))
            write_wav(j["out"], to48(w))
            print(json.dumps({"id": j.get("id"), "path": j["out"], "g2p_ms": round(g_ms), "model_ms": round(m_ms),
                              "secs": round(len(w) / tts.sr, 2), "ipa": ipa}, ensure_ascii=False), flush=True)
        except Exception as e:
            print(json.dumps({"id": j.get("id") if isinstance(j, dict) else None, "err": str(e)}), flush=True)


if __name__ == "__main__":
    if "--serve" in sys.argv: serve()
