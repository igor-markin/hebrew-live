"""Direction A worker (T-734): caller Hebrew speech -> Hebrew text -> Russian text -> Russian speech (macOS say).

Runs as a child process of panel3.py so the audio callbacks never wait for it.
stdin : frames: 1 byte kind (A = caller after AEC/NS, B = my mic after NS, C = JSON settings) + uint32 LE length + payload
        (A/B: float32 mono 48 kHz).
stdout: one JSON object per line:
  {"t":"ready", "mt_device":...}
  {"t":"partial", "he":...}
  {"t":"final", "id":n, "he":..., "ru":..., "t_voice_end":epoch, "t_text":epoch, "t_ru":epoch}
  {"t":"tts", "id":n, "path":wav, "t_tts_ready":epoch}
  {"t":"err", "msg":...}
"""
import json, os, re, sys, threading, queue, time, subprocess, tempfile, collections
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import sherpa_onnx, ctranslate2
from tokenizers import Tokenizer
from resamp import Down

M = os.path.join(HERE, "models")
OUT_LOCK = threading.Lock()
TTS_DIR = tempfile.mkdtemp(prefix="xl-tts-")
VOICE_DB = -50.0                               # a 100 ms chunk louder than this (and 8 dB over the noise floor) is speech
MIN_SPEECH_S = 0.35                             # Direction B: less loud speech than this is not a phrase
PAUSE_S = 0.5                                  # this much silence after speech ends the phrase
# The ivrit-ai zipformer decodes in fixed 1.28 s chunks, so its own endpoint comes 1.5-2 s after speech ends.
# On a pause we flush the stream with 1.3 s of zeros (decoded at once, faster than real time) and finalize.


def emit(**d):
    with OUT_LOCK:
        sys.stdout.write(json.dumps(d, ensure_ascii=False) + "\n"); sys.stdout.flush()


def usage_loop(emit_fn):
    """CPU % and peak memory of this process every 2 s, reported by the process itself (the panel spawning `ps`
    every 2 s caused phone-buffer underruns: measured 15.12, 27 -> 5 per 20 s)."""
    import resource
    last = time.process_time(); t = time.time()
    while True:
        time.sleep(2)
        c = time.process_time(); now = time.time()
        emit_fn(round(100 * (c - last) / (now - t), 1), resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // (1024 * 1024))
        last, t = c, now


def he_recognizer(**endpoint):
    """`endpoint`: other endpoint rules (the core server uses the phone's: phrases.recognizer)."""
    d = os.path.join(M, "he-zipformer", "sherpa-onnx")
    rules = dict(rule1_min_trailing_silence=2.0, rule2_min_trailing_silence=0.6, rule3_min_utterance_length=20)
    rules.update(endpoint)
    return sherpa_onnx.OnlineRecognizer.from_transducer(
        tokens=f"{d}/tokens.txt", encoder=f"{d}/encoder.int8.onnx", decoder=f"{d}/decoder.int8.onnx",
        joiner=f"{d}/joiner.int8.onnx", num_threads=2, sample_rate=16000, feature_dim=80,
        decoding_method="modified_beam_search", max_active_paths=4, enable_endpoint_detection=True, **rules)


class MT:
    CODES = {"he": "heb_Hebr", "ru": "rus_Cyrl"}

    def __init__(self):
        d = os.path.join(M, "nllb"); self.tok = Tokenizer.from_file(os.path.join(d, "tokenizer.json"))
        try:                                       # measured 15.12: MPS float16 0.32 s/phrase vs CPU int8 0.49 s (beam 2)
            self.tr = ctranslate2.Translator(d, device="mps", compute_type="float16"); self.device = "mps"
            self("שלום", "he", "ru")
        except Exception as e:
            emit(t="err", msg=f"MPS unavailable, CPU: {e}")
            self.tr = ctranslate2.Translator(d, device="cpu", compute_type="int8", intra_threads=4); self.device = "cpu"

    def __call__(self, text, src, dst):
        if not text.strip():
            return ""
        toks = [self.CODES[src]] + [t for t in self.tok.encode(text).tokens if t != "eng_Latn"]
        r = self.tr.translate_batch([toks], target_prefix=[[self.CODES[dst]]], beam_size=2, max_decoding_length=200)
        out = [t for t in r[0].hypotheses[0] if t != self.CODES[dst]]
        return self.tok.decode([i for i in (self.tok.token_to_id(t) for t in out) if i is not None]).strip()


def ru_recognizer():
    d = os.path.join(M, "parakeet")
    return sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=f"{d}/encoder.int8.onnx", decoder=f"{d}/decoder.int8.onnx", joiner=f"{d}/joiner.int8.onnx",
        tokens=f"{d}/tokens.txt", num_threads=2, model_type="nemo_transducer")


class Pause:
    """Energy endpoint on 16 kHz chunks: speech = louder than VOICE_DB and 8 dB over a slow noise floor."""
    def __init__(self):
        self.floor = -90.0; self.sil = 0.0; self.spoke = False; self.t_voice = 0.0; self.voiced_s = 0.0

    def step(self, y, t_in):
        lvl = 20 * np.log10(np.sqrt(np.mean(y.astype(np.float64) ** 2)) + 1e-9) if len(y) else -120.0
        self.floor = lvl if lvl < self.floor else self.floor + 0.02 * (lvl - self.floor)
        voiced = lvl > max(VOICE_DB, self.floor + 8)
        if voiced: self.t_voice = t_in; self.sil = 0.0; self.spoke = True; self.voiced_s += len(y) / 16000
        else: self.sil += len(y) / 16000
        return voiced

    def ended(self):
        return self.spoke and self.sil >= PAUSE_S


def main():
    import struct
    qa, qb = queue.Queue(), queue.Queue(); cfg = {"peer_fem": 0, "me_fem": 0}

    def reader():                                  # frames: kind byte (A caller, B me, C settings) + uint32 length + payload
        f = sys.stdin.buffer
        while True:
            h = f.read(5)
            if len(h) < 5:
                qa.put(None); qb.put(None); return
            kind, n = h[:1], struct.unpack("<I", h[1:])[0]; b = f.read(n); t = time.time()
            if kind == b"A": qa.put((t, np.frombuffer(b, np.float32)))
            elif kind == b"B": qb.put((t, np.frombuffer(b, np.float32)))
            elif kind == b"C":
                try: cfg.update(json.loads(b))
                except Exception: pass
    threading.Thread(target=reader, daemon=True).start()

    rec = he_recognizer(); mt = MT(); ru = ru_recognizer(); mt_lock = threading.Lock(); jobs = queue.Queue()
    import mytext
    emit(t="ready", mt_device=mt.device)
    threading.Thread(target=usage_loop, args=(lambda c, m: emit(t="usage", cpu=c, rss_mb=m),), daemon=True).start()

    def tr(text, a, b):
        with mt_lock:
            return mt(text, a, b)

    def translator():                              # Direction A: Hebrew -> Russian text + Milena voice
        while True:
            j = jobs.get()
            try:
                j["ru"] = tr(j["he"], "he", "ru"); j["t_ru"] = time.time(); emit(t="final", **j)
                if j["ru"]:
                    p = os.path.join(TTS_DIR, f"a{j['id']}.wav")
                    subprocess.run(["say", "-v", "Milena", "-o", p, "--file-format=WAVE", "--data-format=LEI16@48000", j["ru"]],
                                   check=True, timeout=30)
                    emit(t="tts", id=j["id"], path=p, t_tts_ready=time.time())
            except Exception as e:
                emit(t="err", msg=f"translate/tts: {e}")
    threading.Thread(target=translator, daemon=True).start()

    def direction_b():                             # Direction B: my Russian -> Parakeet -> Hebrew with gender
        down = Down(3); pend = np.zeros(0, np.float32); pz = Pause(); buf = []; pre = collections.deque(maxlen=3); n = 0; voiced_s = 0.0
        while True:
            item = qb.get()
            if item is None: return
            t_in, x = item
            x = np.concatenate([pend, x]); k = len(x) // 3 * 3; pend = x[k:]
            y = down.run(x[:k].astype(np.float64))
            voiced = pz.step(y, t_in)
            if pz.spoke: buf.append(y); voiced_s += len(y) / 16000 if voiced else 0
            else: pre.append(y)
            if voiced and len(buf) == 1: buf = list(pre) + buf            # keep 0.3 s before the first loud chunk
            long_ = sum(map(len, buf)) > 16000 * 15
            if not (pz.ended() or (pz.spoke and long_)): continue
            audio = np.concatenate(buf); buf = []; pre.clear(); pz.spoke = False; t_voice = pz.t_voice
            short, voiced_s = voiced_s < MIN_SPEECH_S, 0.0
            if short: continue                       # a cough or a click: Parakeet makes «Okay.» / «Yeah.» of it
            try:
                st = ru.create_stream(); st.accept_waveform(16000, audio); ru.decode_stream(st); text = st.result.text.strip()
                t_text = time.time()
                if not text: continue
                if not re.search("[А-Яа-яЁё]", text):  # no Cyrillic: my Hebrew echo or noise, never my Russian
                    emit(t="skip_b", text=text); continue
                n += 1
                fem_peer = bool(cfg.get("peer_fem")); me_g = "f" if cfg.get("me_fem") else "m"
                he = tr(("Госпожа, " if fem_peer else "Господин, ") + text, "ru", "he")
                cut = mytext.cut_label(he)
                if cut is None: he = tr(text, "ru", "he")
                else: he = cut
                if fem_peer: he = mytext.feminine(he)
                he = mytext.me(he, me_g)
                t_he = time.time()
                emit(t="final_b", id=n, ru=text, he=he, t_voice_end=t_voice, t_text=t_text, t_he=t_he, label_cut=cut is not None)
                emit(t="back_b", id=n, back=tr(he, "he", "ru"))
            except Exception as e:
                emit(t="err", msg=f"direction B: {e}")
    threading.Thread(target=direction_b, daemon=True).start()

    down = Down(3); s = rec.create_stream(); last = ""; n = 0; pend = np.zeros(0, np.float32); pz = Pause()

    def finalize(txt):
        nonlocal n
        enough, pz.voiced_s = pz.voiced_s >= MIN_SPEECH_S, 0.0
        if txt and enough:                         # step 5: less than 0.35 s of speech is noise («תודה רבה» from a quiet room)
            n += 1; jobs.put({"id": n, "he": txt, "t_voice_end": pz.t_voice, "t_text": time.time()})
        emit(t="partial", he="")

    while True:
        item = qa.get()
        if item is None:
            return
        t_in, x = item
        x = np.concatenate([pend, x]); k = len(x) // 3 * 3; pend = x[k:]
        y = down.run(x[:k].astype(np.float64))
        pz.step(y, t_in)
        s.accept_waveform(16000, y)
        while rec.is_ready(s):
            rec.decode_stream(s)
        txt = rec.get_result(s).strip()
        if txt != last:
            last = txt; emit(t="partial", he=txt)
        if pz.ended():                             # pause: flush the 1.28 s chunk now
            s.accept_waveform(16000, np.zeros(int(1.3 * 16000), np.float32))
            while rec.is_ready(s):
                rec.decode_stream(s)
            finalize(rec.get_result(s).strip()); s = rec.create_stream(); last = ""; pz.spoke = False
        elif rec.is_endpoint(s):                   # the model's own endpoint: only after real speech (no text from silence)
            if pz.spoke: finalize(txt)
            else:
                pz.voiced_s = 0.0
                if last: emit(t="partial", he="")
            rec.reset(s); last = ""; pz.spoke = False


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        emit(t="err", msg=f"worker died: {e}")
        raise
