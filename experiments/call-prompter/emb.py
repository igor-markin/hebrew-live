"""Маленькие мультиязычные модели эмбеддингов (ONNX int8, ~118 МБ) через onnxruntime на CPU."""
import os

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

HERE = os.path.dirname(os.path.abspath(__file__))
PREFIX = {"e5-small": ("query: ", "passage: "), "minilm": ("", "")}


class Embedder:
    def __init__(self, name):
        d = f"{HERE}/models/{name}"
        so = ort.SessionOptions()
        so.intra_op_num_threads = 4
        self.s = ort.InferenceSession(f"{d}/onnx/model_int8.onnx", so, providers=["CPUExecutionProvider"])
        self.tok = Tokenizer.from_file(f"{d}/tokenizer.json")
        self.tok.enable_truncation(256)
        self.tok.enable_padding()
        self.q, self.p = PREFIX[name]

    def encode(self, texts, kind="query"):
        pre = self.q if kind == "query" else self.p
        enc = self.tok.encode_batch([pre + t for t in texts])
        ids = np.array([e.ids for e in enc], dtype=np.int64)
        mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
        out = self.s.run(None, {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)})[0]
        v = (out * mask[..., None]).sum(1) / mask.sum(1, keepdims=True)
        return v / np.linalg.norm(v, axis=1, keepdims=True)
