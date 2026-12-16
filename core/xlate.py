"""Hebrew <-> Russian speech/text engines for the panel (local: sherpa-onnx + NLLB via CTranslate2)."""
import os, numpy as np
import sherpa_onnx, ctranslate2
from tokenizers import Tokenizer

HERE = os.path.dirname(os.path.abspath(__file__)); M = os.path.join(HERE, "models")


def he_recognizer():
    d = os.path.join(M, "he-zipformer", "sherpa-onnx")
    return sherpa_onnx.OnlineRecognizer.from_transducer(
        tokens=f"{d}/tokens.txt", encoder=f"{d}/encoder.int8.onnx", decoder=f"{d}/decoder.int8.onnx",
        joiner=f"{d}/joiner.int8.onnx", num_threads=2, sample_rate=16000, feature_dim=80,
        decoding_method="modified_beam_search", max_active_paths=4,
        enable_endpoint_detection=True, rule1_min_trailing_silence=2.0, rule2_min_trailing_silence=0.8, rule3_min_utterance_length=20)


def ru_recognizer():
    d = os.path.join(M, "parakeet")
    return sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=f"{d}/encoder.int8.onnx", decoder=f"{d}/decoder.int8.onnx", joiner=f"{d}/joiner.int8.onnx",
        tokens=f"{d}/tokens.txt", num_threads=2, model_type="nemo_transducer")


class Translator:
    CODES = {"he": "heb_Hebr", "ru": "rus_Cyrl"}

    def __init__(self):
        d = os.path.join(M, "nllb")
        self.tr = ctranslate2.Translator(d, device="cpu", compute_type="int8", inter_threads=1, intra_threads=4)
        self.tok = Tokenizer.from_file(os.path.join(d, "tokenizer.json"))

    def __call__(self, text, src, dst):
        if not text.strip():
            return ""
        ids = self.tok.encode(text).tokens                     # tokenizer.json adds the source tag of eng_Latn: replace it
        toks = [self.CODES[src]] + [t for t in ids if t not in ("eng_Latn",)]
        res = self.tr.translate_batch([toks], target_prefix=[[self.CODES[dst]]], beam_size=4, max_decoding_length=256)
        out = [t for t in res[0].hypotheses[0] if t != self.CODES[dst]]
        return self.tok.decode([self.tok.token_to_id(t) for t in out if self.tok.token_to_id(t) is not None]).strip()
