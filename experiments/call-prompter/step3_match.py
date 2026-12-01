"""Шаг B: к реплике собеседника подобрать 2–3 карточки из заготовок шага A (цель «Маккаби Дент»).

Способы:
  e5-ru   — multilingual-e5-small: русский перевод реплики (MiLMMT-1B) против «when + ru» карточки;
  e5-he   — multilingual-e5-small: иврит реплики против «when + he» карточки;
  minilm-ru — paraphrase-multilingual-MiniLM-L12-v2, как e5-ru;
  e5-ru-sym — как e5-ru, но карточки тоже с префиксом «query:» (симметричный поиск);
  gemma   — Gemma 4 E4B выбирает 3 номера карточек (список карточек в начале запроса, кеш промпта);
  1b      — MiLMMT-1B тем же запросом.
Разметка верных карточек: data/labels.json (выдуманные реплики) и data/private/labels_real.json (реальные).
Результат: out/step3.json (реальные реплики — в out/private/step3_real.json).
"""
import json
import os
import re
import time

import llm
from emb import Embedder

HERE = os.path.dirname(os.path.abspath(__file__))
CARDS = json.load(open(HERE + "/out/step2.json"))["v2-free-dent"]["items"]
UTT = json.load(open(HERE + "/data/utterances_invented.json"))
LABELS = json.load(open(HERE + "/data/labels.json"))
REAL_PATH = HERE + "/data/private/utterances_real.json"
if os.path.exists(REAL_PATH):
    UTT += json.load(open(REAL_PATH))
    LABELS.update(json.load(open(HERE + "/data/private/labels_real.json")))

CARD_LIST = "\n".join(f"{k + 1}. {c['ru']} (когда: {c['when']})" for k, c in enumerate(CARDS))
SYS_PICK = ("Ты помогаешь русскоязычному мужчине вести телефонный разговор на иврите: он звонит в Маккаби Дент, чтобы "
            "записаться на проверку к стоматологу, лучше утром. У него есть пронумерованные карточки с готовыми ответами:\n"
            + CARD_LIST +
            "\n\nТебе дают последнюю реплику собеседника на иврите и её черновой машинный перевод. Выбери 3 карточки, "
            "которые он скорее всего захочет сказать в ответ, лучшую первой. Ответь только JSON-массивом из трёх номеров, например [4, 7, 1].")


def topk(sim_row, k=3):
    return [int(i) + 1 for i in sim_row.argsort()[::-1][:k]]


def translate_all():
    out = {}
    with llm.Server("1b"):
        llm.milmmt("שלום", "Hebrew", "Russian")
        for u in UTT:
            r = llm.milmmt(u["he"], "Hebrew", "Russian")
            out[u["id"]] = dict(ru=r["text"], sec=r["sec"])
    return out


def run_emb(name, field_q, field_c, ru, card_kind="passage"):
    e = Embedder(name)
    t0 = time.time()
    cv = e.encode([f"{c['when']}. {c[field_c]}" for c in CARDS], card_kind)
    cards_sec = time.time() - t0
    res = {}
    for u in UTT:
        q = ru[u["id"]]["ru"] if field_q == "ru" else u["he"]
        t0 = time.time()
        qv = e.encode([q])
        sim = (qv @ cv.T)[0]
        res[u["id"]] = dict(top=topk(sim), sec=round(time.time() - t0, 4))
    return res, round(cards_sec, 2)


def run_llm(key, ru):
    res = {}
    with llm.Server(key):
        # прогрев и кеш списка карточек
        llm.post("/v1/chat/completions", {"messages": [{"role": "system", "content": SYS_PICK}, {"role": "user", "content": "שלום"}],
                                          "max_tokens": 4, "temperature": 0, "chat_template_kwargs": {"enable_thinking": False}})
        for u in UTT:
            user = f"Реплика на иврите: {u['he']}\nЧерновой перевод: {ru[u['id']]['ru']}"
            t0 = time.time()
            r = llm.post("/v1/chat/completions", {"messages": [{"role": "system", "content": SYS_PICK}, {"role": "user", "content": user}],
                                                  "max_tokens": 20, "temperature": 0, "top_k": 1, "cache_prompt": True,
                                                  "chat_template_kwargs": {"enable_thinking": False}})
            sec = time.time() - t0
            txt = r["choices"][0]["message"].get("content") or ""
            nums = [int(x) for x in re.findall(r"\d+", txt) if 1 <= int(x) <= len(CARDS)][:3]
            t = r.get("timings", {})
            res[u["id"]] = dict(top=nums, raw=txt, sec=round(sec, 3), n_new=t.get("prompt_n"), n_out=t.get("predicted_n"),
                                prompt_ms=t.get("prompt_ms"))
    return res


def score(res):
    ids = [u["id"] for u in UTT if LABELS.get(u["id"])]
    hit3 = [i for i in ids if set(res[i]["top"][:3]) & set(LABELS[i])]
    hit1 = [i for i in ids if res[i]["top"][:1] and res[i]["top"][0] in LABELS[i]]
    inv = [i for i in ids if i.startswith("I")]
    real = [i for i in ids if i.startswith("R")]
    secs = sorted(res[i]["sec"] for i in res)
    return dict(n=len(ids), top3=len(hit3), top1=len(hit1),
                top3_inv=f"{sum(1 for i in hit3 if i in inv)}/{len(inv)}", top3_real=f"{sum(1 for i in hit3 if i in real)}/{len(real)}",
                sec_median=secs[len(secs) // 2], sec_max=secs[-1])


def main():
    ru = translate_all()
    methods = {}
    extra = {}
    # e5-ru-sym: карточки кодируются тоже с префиксом «query:». Выбран после перебора 12 вариантов на этих же 24 репликах,
    # поэтому его результат завышен (подгонка под выборку).
    for name, q, c, kind in [("e5-ru", "ru", "ru", "passage"), ("e5-he", "he", "he", "passage"), ("minilm-ru", "ru", "ru", "passage"),
                             ("e5-ru-sym", "ru", "ru", "query")]:
        methods[name], extra[name + "_cards_sec"] = run_emb("e5-small" if name.startswith("e5") else "minilm", q, c, ru, kind)
    for key in ("gemma", "1b"):
        methods[key] = run_llm(key, ru)
    scores = {m: score(r) for m, r in methods.items()}
    for m, s in scores.items():
        print(m, s)
    pub = lambda d: {k: v for k, v in d.items() if k.startswith("I")}  # noqa: E731
    json.dump(dict(cards=CARDS, scores=scores, extra=extra, ru={k: v for k, v in ru.items() if k.startswith("I")},
                   methods={m: pub(r) for m, r in methods.items()}),
              open(HERE + "/out/step3.json", "w"), ensure_ascii=False, indent=1)
    os.makedirs(HERE + "/out/private", exist_ok=True)
    json.dump(dict(ru={k: v for k, v in ru.items() if k.startswith("R")},
                   methods={m: {k: v for k, v in r.items() if k.startswith("R")} for m, r in methods.items()}),
              open(HERE + "/out/private/step3_real.json", "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
