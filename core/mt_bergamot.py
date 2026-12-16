"""Firefox's translator (bergamot-translator) for the core server, as Hebrew Live for Android 0.35 runs it.

Mozilla's tiny he→en 1.0 model, then en→ru 3.0, in one call of the engine (pivot through English: Mozilla trains only
pairs with English). The settings are the ones Firefox runs these models with (beam 1, int8 shiftAlphaAll, shortlist),
with max-length-factor 3 (2 cuts a one-word source: «שלום» → «Здравству»). It is not a language model: no prompt, no
forced prefix, no context.

The engine is libbergamot_c.dylib next to this file (bergamot/CMakeLists.txt builds it), the models are in
models/bergamot/heen and models/bergamot/enru (model.bin, lex.bin, vocab.spm; setup-translator.sh builds the engine and downloads
them from Mozilla's CDN with their SHA-256). One translator for the process; calls are serialized by a lock.
"""
import ctypes, os, threading

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.environ.get("TIRGUM_BERGAMOT_LIB", os.path.join(HERE, "libbergamot_c.dylib"))
MODELS = os.environ.get("TIRGUM_BERGAMOT_MODELS", os.path.join(HERE, "models", "bergamot"))

SETTINGS = {
    "beam-size": "1", "normalize": "1.0", "word-penalty": "0", "max-length-break": "128", "mini-batch-words": "1024",
    "workspace": "128", "max-length-factor": "3.0", "skip-cost": "true", "cpu-threads": "0", "quiet": "true",
    "quiet-translation": "true", "gemm-precision": "int8shiftAlphaAll", "alignment": "soft",
}


def config(d):
    vocabs = f"[{d}/srcvocab.spm, {d}/trgvocab.spm]" if os.path.isfile(f"{d}/srcvocab.spm") else f"[{d}/vocab.spm, {d}/vocab.spm]"
    lines = [f"models: [{d}/model.bin]", f"vocabs: {vocabs}"]
    if os.path.isfile(f"{d}/lex.bin"): lines.append(f"shortlist: [{d}/lex.bin, false]")
    return "\n".join(lines + [f"{k}: {v}" for k, v in SETTINGS.items()])


def available():
    return os.path.isfile(LIB) and all(os.path.isfile(os.path.join(MODELS, p, "model.bin")) for p in ("heen", "enru"))


class Bergamot:
    # One core: 12 ms for a short phrase, 64 ms for a long one on the Mac (16.12). 2 and 4 cores (the phone's ruy patch)
    # stop the process now and then with «RUY_CHECK ... !task_» in ruy's thread pool, so more are not used.
    def __init__(self, threads=int(os.environ.get("TIRGUM_MT_THREADS", "1"))):
        lib = ctypes.CDLL(LIB)
        lib.bg_load.restype = ctypes.c_void_p; lib.bg_load.argtypes = [ctypes.c_char_p]
        lib.bg_translate.restype = ctypes.POINTER(ctypes.c_void_p)
        lib.bg_translate.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_char_p), ctypes.c_int]
        lib.bg_free_str.argtypes = [ctypes.c_void_p]; lib.bg_free_list.argtypes = [ctypes.c_void_p]
        lib.bg_error.restype = ctypes.c_char_p; lib.bg_set_threads.argtypes = [ctypes.c_int]
        self.lib = lib; self.lock = threading.Lock(); self.models = {}
        for pair in ("heen", "enru"):
            m = lib.bg_load(config(os.path.join(MODELS, pair)).encode())
            if not m: raise RuntimeError(f"bergamot {pair}: {lib.bg_error().decode(errors='replace')}")
            self.models[pair] = m
        lib.bg_set_threads(threads)

    def translate_batch(self, texts, src="he", dst="ru"):
        """Texts from `src` to `dst` ("he", "en", "ru"; Hebrew to Russian goes through English)."""
        if not texts: return []
        if src == dst: return list(texts)
        if src == "he" and dst == "ru": a, b = self.models["heen"], self.models["enru"]
        elif src == "he" and dst == "en": a, b = self.models["heen"], None
        elif src == "en" and dst == "ru": a, b = self.models["enru"], None
        else: raise ValueError(f"no route {src}->{dst}")
        arr = (ctypes.c_char_p * len(texts))(*[t.encode() for t in texts])
        with self.lock:
            r = self.lib.bg_translate(a, b, arr, len(texts))
            if not r: raise RuntimeError(f"bergamot: {self.lib.bg_error().decode(errors='replace')}")
            out = []
            for i in range(len(texts)):
                out.append(ctypes.cast(r[i], ctypes.c_char_p).value.decode("utf-8", "replace")); self.lib.bg_free_str(r[i])
            self.lib.bg_free_list(r)
        return out

    def __call__(self, text, src="he", dst="ru"):
        return self.translate_batch([text], src, dst)[0] if text.strip() else ""
