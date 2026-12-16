#!/usr/bin/env python3
"""Send a WAV to the core server as a phone would (16 kHz s16le, 100 ms chunks in real time) and print the text.

  ./venv/bin/python test_client.py some-hebrew.wav [ws://127.0.0.1:8770/ws] [--fast]
"""
import asyncio, json, sys, time, wave

import numpy as np
import websockets


def load16k(path):
    with wave.open(path) as w:
        sr, ch = w.getframerate(), w.getnchannels()
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32)
    if ch > 1: x = x.reshape(-1, ch).mean(1)
    if sr != 16000:
        t = np.arange(0, len(x) / sr, 1 / 16000)
        x = np.interp(t, np.arange(len(x)) / sr, x)
    return np.clip(x, -32768, 32767).astype("<i2")


async def main(path, url, fast):
    pcm = load16k(path); finals = []; seen = {"partial": 0, "card": 0, "draft": 0}
    async with websockets.connect(url, additional_headers={"X-Tirgum-Device": "test"}) as ws:
        await ws.send(json.dumps({"t": "hello", "device": "test", "mode": "call"}))

        async def reader():
            async for m in ws:
                d = json.loads(m)
                if d["t"] == "final":
                    finals.append(d)
                    print(f"[{d['id']}] {d['he']}\n     {d['ru']}  (+{d['t_ru'] - d['t_voice_end']:.2f}s {d.get('reason') or ''})", flush=True)
                elif d["t"] in seen:
                    seen[d["t"]] += 1
                    if d["t"] == "partial" and d.get("ru"): seen["draft"] += 1
                elif d["t"] in ("ready", "busy", "err", "loading"):
                    print(d, flush=True)
        r = asyncio.create_task(reader())
        t0 = time.time()
        for i in range(0, len(pcm), 1600):
            await ws.send(pcm[i:i + 1600].tobytes())
            if not fast: await asyncio.sleep(max(0, t0 + (i + 1600) / 16000 - time.time()))
        await ws.send(np.zeros(16000 * 2, "<i2").tobytes())       # 2 s of silence closes the last phrase
        await asyncio.sleep(5); r.cancel()
    print(f"{len(finals)} phrase(s); {seen['partial']} partial ({seen['draft']} with a draft translation), {seen['card']} card events")


if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    asyncio.run(main(a[0], a[1] if len(a) > 1 else "ws://127.0.0.1:8770/ws", "--fast" in sys.argv))
