"""Шаг C: перевод своих фраз ру→иврит тремя моделями. Результат: out/step1.json."""
import json
import os
import sys

import llm

HERE = os.path.dirname(os.path.abspath(__file__))
PHRASES = json.load(open(HERE + "/data/phrases_ru.json"))
SYS_GEMMA = ("You translate short phrases that a Russian-speaking man says during a phone call (clinic, delivery, "
             "municipality) into natural spoken Israeli Hebrew. The speaker is male: use masculine forms for him. "
             "Address the other person politely and neutrally. Keep placeholders such as {ТЗ} unchanged. "
             "Output only the Hebrew translation, without nikud and without explanations.")


def run(key):
    rows = []
    with llm.Server(key) as s:
        warm = llm.milmmt("Привет") if key != "gemma" else llm.chat("Привет", SYS_GEMMA, 40)
        for ru in PHRASES:
            if key == "gemma":
                r = llm.chat(ru, SYS_GEMMA, max_tokens=120)
            else:
                r = llm.milmmt(ru)
            rows.append(dict(ru=ru, he=r["text"], sec=r["sec"], n_in=r["n_in"], n_out=r["n_out"],
                             prompt_ms=r["t"].get("prompt_ms"), gen_tps=r["t"].get("predicted_per_second")))
            print(key, r["sec"], r["text"], flush=True)
        return dict(model=llm.MODELS[key], load_sec=s.load_sec, warm_sec=warm["sec"], rows=rows)


if __name__ == "__main__":
    path = HERE + "/out/step1.json"
    res = json.load(open(path)) if os.path.exists(path) else {}
    for key in sys.argv[1:] or ["1b", "4b", "gemma"]:
        res[key] = run(key)
        json.dump(res, open(path, "w"), ensure_ascii=False, indent=1)
