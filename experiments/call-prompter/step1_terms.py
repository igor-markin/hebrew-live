"""Шаг C, доп.: словарь терминов в запросе MiLMMT (как `terms` в src/hebrew_live/translation.py) против «запись → הקלטה»."""
import json
import os
import time

import llm

HERE = os.path.dirname(os.path.abspath(__file__))
TERMS = [("запись", "תור"), ("записаться", "לקבוע תור"), ("удостоверение личности", "תעודת זהות")]
PH = json.load(open(HERE + "/data/phrases_ru.json"))
pick = [p for p in PH if any(t in p.lower() for t, _ in TERMS) or "запис" in p.lower()]
res = {}
for key in ("1b", "4b"):
    rows = []
    with llm.Server(key):
        llm.milmmt("Привет")
        for ru in pick:
            terms = [(s, t) for s, t in TERMS if s[:6] in ru.lower()]
            head = "Use these translations of names and terms:\n" + "\n".join(f"{s} = {t}" for s, t in terms) + "\n"
            prompt = head + f"Translate this from Russian to Hebrew:\nRussian: {ru}\nHebrew:"
            toks = llm.post("/tokenize", {"content": prompt, "add_special": False, "parse_special": True})["tokens"]
            t0 = time.time()
            r = llm.post("/completion", {"prompt": toks, "n_predict": 96, "temperature": 0, "top_k": 1, "stop": ["\n"]})
            rows.append(dict(ru=ru, terms=terms, he=r["content"].strip(), sec=round(time.time() - t0, 3)))
            print(key, rows[-1]["sec"], ru, "→", rows[-1]["he"], flush=True)
    res[key] = rows
json.dump(res, open(HERE + "/out/step1_terms.json", "w"), ensure_ascii=False, indent=1)
