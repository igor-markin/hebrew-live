#!/usr/bin/env python3
"""DeepFilterNet3 streaming worker (runs in tools/dfn-venv).

Protocol on stdin: repeated [float32 atten_lim_db][HOP float32 samples, 48 kHz mono].
On stdout: HOP float32 samples per request. Output sample n == denoised input n - L.
Processes a sliding context so the model's recurrent state warms up each call.
"""
import sys, os, numpy as np, torch
from df.enhance import init_df, enhance

HOP = 1920     # 40 ms per request
L = 960        # 20 ms held back: model lookahead needs future samples
CTX = 19200    # 400 ms context per call
G = 10.0       # measured: at the line level (speech ~-44 dBFS) DFN treats speech as noise; +20 dB fixes it

torch.set_num_threads(2)
model, st, _ = init_df(os.environ.get("DFN_MODEL"), log_level="ERROR")
ctx = np.zeros(CTX, dtype=np.float32)
inp, out = sys.stdin.buffer, sys.stdout.buffer
while True:
    head = inp.read(4)
    if len(head) < 4:
        break
    atten = float(np.frombuffer(head, dtype=np.float32)[0])
    raw = inp.read(HOP * 4)
    if len(raw) < HOP * 4:
        break
    ctx = np.concatenate([ctx[HOP:], np.frombuffer(raw, dtype=np.float32) * G])
    with torch.no_grad():
        y = enhance(model, st, torch.from_numpy(ctx[None]), atten_lim_db=atten if atten < 100 else None)
    y = y[0].numpy().astype(np.float32)
    out.write((y[-(HOP + L):-L] / G).tobytes()); out.flush()
