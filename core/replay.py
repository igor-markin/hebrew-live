#!/usr/bin/env python3
"""Play a WAV through the server's phrase logic offline, as fast as the Mac computes, on a simulated clock: each 100 ms
chunk "arrives" when its audio ends, and the time the Mac spends on it is added to the clock. Prints each phrase with its
lag (from the end of its last word to its Russian) and a summary.

  ./venv/bin/python replay.py some.wav [more.wav …] [--mt bergamot|nllb] [--json out.jsonl] [--old]

--old plays the WAV through the server's previous logic (one phrase per pause, NLLB), for a before/after comparison.
With TIRGUM_FINAL_ASR=whisper (as for the server) every closed phrase is heard again by Whisper (final_asr.py); the
summary then says how many phrases took Whisper's text and why the others did not.
Nothing is written next to the WAV; --json writes the phrases where it is told to.
"""
import argparse, json, os, sys, threading, time, wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)


def load16k(path):
    with wave.open(path) as w:
        sr, ch, n = w.getframerate(), w.getnchannels(), w.getnframes()
        x = np.frombuffer(w.readframes(n), "<i2").astype(np.float32) / 32768.0
    if ch > 1: x = x.reshape(-1, ch).mean(1)
    if sr != 16000:
        t = np.arange(0, len(x) / sr, 1 / 16000)
        x = np.interp(t, np.arange(len(x)) / sr, x).astype(np.float32)
    return x


class SimClock:
    def __init__(self): self.base = 0.0; self.t0 = None
    def start(self, audio_s): self.base = audio_s; self.t0 = time.perf_counter()
    def __call__(self): return self.base + (time.perf_counter() - self.t0 if self.t0 else 0.0)


FOREIGN = None
FINAL = None


def make_foreign():
    import foreign, xl_worker
    lex = foreign.Lexicon.load()
    return foreign.Check(xl_worker.ru_recognizer(), lex, threading.Lock()) if lex else None


def make_translator(kind):
    import clause_mt, terms
    if kind == "bergamot":
        import mt_bergamot
        b = mt_bergamot.Bergamot(); fin = None
        if os.environ.get("TIRGUM_FINAL_MT", "").strip().lower() in ("hymt", "milmmt"):
            import final_mt
            fin = final_mt.FinalMt(); print(f"final mt: hy-mt3, loaded in {fin.load_s}s")
        return clause_mt.Translator(b.translate_batch, terms.Terms.load(), "bergamot", final=fin)
    import xl_worker
    m = xl_worker.MT()
    return clause_mt.Translator(lambda texts, s, d: [m(t, s, d) for t in texts], terms.Terms.load(), "nllb")


def replay_new(path, rec, translator, out):
    import phrases
    clock = SimClock(); finals = []; lock = threading.Lock()

    def emit(ev):
        if ev["t"] == "final": finals.append(ev)
    p = phrases.Phrases(rec, lock, translator, emit, lambda **d: out.append(d), mode="call", wall=clock, foreign=FOREIGN, final=FINAL)
    x = load16k(path)
    for i in range(0, len(x), 1600):
        clock.start((i + len(x[i:i + 1600])) / 16000)
        p.audio(x[i:i + 1600])
    for k in range(20):                                  # 2 s of silence closes the last phrase
        clock.start(len(x) / 16000 + (k + 1) * .1); p.audio(np.zeros(1600, np.float32))
    clock.start(len(x) / 16000 + 2.0); p.finish()
    return finals


def replay_old(path, rec, mt):
    """The server before 16.12: one phrase per pause (energy 0.5 s or the model's endpoint), translated whole by NLLB."""
    import xl_worker
    clock = SimClock(); finals = []
    s = rec.create_stream(); pz = xl_worker.Pause(); n = 0; start = 0.0
    x = np.concatenate([load16k(path), np.zeros(32000, np.float32)])

    def word_ends():
        r = rec.get_result_all(s); ends = []
        for tok, t in zip(r.tokens, r.timestamps):
            if tok.startswith("▁") or tok.startswith(" ") or not ends: ends.append(start + t + .04)
            else: ends[-1] = start + t + .04
        return ends

    def finalize(he):
        nonlocal n
        enough, pz.voiced_s = pz.voiced_s >= xl_worker.MIN_SPEECH_S, 0.0
        ends = word_ends()
        if he and enough:
            n += 1; t_voice = pz.t_voice; ru = mt(he, "he", "ru"); t_ru = clock()
            finals.append({"id": n, "he": he, "ru": ru, "t_voice_end": t_voice, "t_ru": t_ru, "word_lags": [round(t_ru - e, 3) for e in ends]})
    for i in range(0, len(x), 1600):
        y = x[i:i + 1600]; clock.start((i + len(y)) / 16000)
        pz.step(y, clock())
        s.accept_waveform(16000, y)
        while rec.is_ready(s): rec.decode_stream(s)
        txt = rec.get_result(s).strip()
        if pz.ended():
            s.accept_waveform(16000, np.zeros(int(1.3 * 16000), np.float32))
            while rec.is_ready(s): rec.decode_stream(s)
            finalize(rec.get_result(s).strip()); s = rec.create_stream(); pz.spoke = False; start = (i + len(y)) / 16000
        elif rec.is_endpoint(s):
            if pz.spoke: finalize(txt)
            else: pz.voiced_s = 0.0
            rec.reset(s); pz.spoke = False; start = (i + len(y)) / 16000
    return finals


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wav", nargs="+"); ap.add_argument("--mt", default="bergamot"); ap.add_argument("--json")
    ap.add_argument("--old", action="store_true"); ap.add_argument("--no-foreign", action="store_true")
    a = ap.parse_args()
    global FOREIGN
    if not a.old and not a.no_foreign: FOREIGN = make_foreign()
    global FINAL
    if not a.old and os.environ.get("TIRGUM_FINAL_ASR", "").strip().lower() == "whisper":
        import final_asr
        FINAL = final_asr.FinalAsr(); print(f"final asr: whisper, loaded in {FINAL.load_s}s")
    tries = []
    import xl_worker, phrases
    rec = xl_worker.he_recognizer() if a.old else phrases.recognizer()
    tr = None if a.old else make_translator(a.mt)
    mt = xl_worker.MT() if a.old else None
    lags = []; word_lags = []; out = open(a.json, "w", encoding="utf-8") if a.json else None
    for path in a.wav:
        log = []
        t0 = time.perf_counter()
        finals = replay_old(path, rec, mt) if a.old else replay_new(path, rec, tr, log)
        took = time.perf_counter() - t0
        print(f"== {os.path.basename(path)}: {len(finals)} phrases, computed in {took:.1f}s")
        for d in log:
            if d.get("t") == "append_chunk" and d.get("added"): word_lags += d.get("lags", [])
            if d.get("t") == "final_asr": tries.append(d)
        for f in finals: word_lags += f.get("word_lags", [])
        for f in finals:
            lag = f["t_ru"] - f["t_voice_end"]; lags.append(lag)
            print(f"[{f['id']}] +{lag:.2f}s {f.get('reason') or ''} {f.get('state') or ''}\n  {f['he']}\n  {f['ru']}")
            if out: out.write(json.dumps({"wav": os.path.basename(path), **f}, ensure_ascii=False) + "\n")
        if out:
            for d in log:
                if d.get("t") == "final_asr": out.write(json.dumps({"wav": os.path.basename(path), **d}, ensure_ascii=False) + "\n")
    if lags:
        s = sorted(lags)
        print(f"lag from the last word to the Russian: median {s[len(s) // 2]:.2f}s, p90 {s[int(len(s) * .9)]:.2f}s, max {s[-1]:.2f}s, {len(s)} phrases")
    if tries:
        used = [d for d in tries if d.get("used")]; ms = sorted(d["ms"] for d in tries if d.get("ms") is not None)
        why = {}
        for d in tries:
            if not d.get("used"): why[d.get("rejected")] = why.get(d.get("rejected"), 0) + 1
        print(f"whisper: {len(used)} of {len(tries)} phrases took its text; kept the zipformer's: {why or 'none'}"
              + (f"; {ms[len(ms) // 2]:.0f} ms a phrase (median), {ms[-1]:.0f} ms at most" if ms else ""))
    if word_lags:
        s = sorted(word_lags)
        print(f"lag of each word's first Russian (draft or final): median {s[len(s) // 2]:.2f}s, p90 {s[int(len(s) * .9)]:.2f}s, {len(s)} words")


if __name__ == "__main__":
    main()
