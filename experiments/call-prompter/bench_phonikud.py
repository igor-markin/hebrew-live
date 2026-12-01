"""Скорость Phonikud (ONNX int8) на CPU Мака: все уникальные фразы шагов 1–2, 1 и 4 потока, 3 прохода."""
import json
import os
import sys
import time

import onnxruntime as ort
from phonikud_onnx import Phonikud

HERE = os.path.dirname(os.path.abspath(__file__))
texts = sorted({it["he"] for it in json.load(open(HERE + "/out/step4.json"))["items"]})
res = {}
for threads in (1, 4):
    so = ort.SessionOptions()
    so.intra_op_num_threads = threads
    m = Phonikud(HERE + "/models/phonikud/phonikud-1.0.int8.onnx")
    m.session = ort.InferenceSession(HERE + "/models/phonikud/phonikud-1.0.int8.onnx", so, providers=["CPUExecutionProvider"])
    for p in range(3):
        secs = []
        for t in texts:
            t0 = time.time()
            m.add_diacritics(t)
            secs.append(time.time() - t0)
        secs.sort()
        res[f"t{threads}-pass{p + 1}"] = dict(median=round(secs[len(secs) // 2], 4), p90=round(secs[int(len(secs) * .9)], 4), max=round(secs[-1], 4))
        print(threads, p, res[f"t{threads}-pass{p + 1}"], flush=True)
json.dump(dict(n=len(texts), res=res), open(HERE + "/out/bench_phonikud.json", "w"), indent=1)
