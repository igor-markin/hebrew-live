"""Попробовать прототип руками.

  try.py he "שלום, אני רוצה להזמין תור" [--f]   иврит → огласовка и кириллица (--f: говорит женщина)
  try.py ru "Мне нужно перенести запись"         своя фраза: перевод MiLMMT-1B и Gemma + кириллица
  try.py goal "Записаться в Маккаби Дент, утром" [--f]   Gemma готовит карточки (30–60 с), сохраняет out/try_cards.json
  try.py match "מה מספר תעודת הזהות?" [--gemma] 3 карточки к реплике собеседника из последнего goal
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CARDS = HERE + "/out/try_cards.json"


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in ("he", "ru", "goal", "match"):
        print(__doc__)
        return
    cmd, text = sys.argv[1], sys.argv[2]
    gender = "f" if "--f" in sys.argv else "m"
    import cyr
    if cmd == "he":
        v = cyr.Vocalizer()
        voc, ru = v.he_to_cyr(text, gender)
        print(ru, "\n", voc, sep="")
        return
    import llm
    if cmd == "ru":
        v = cyr.Vocalizer()
        from step1_translate import SYS_GEMMA
        for key in ("1b", "gemma"):
            with llm.Server(key):
                r = llm.chat(text, SYS_GEMMA, max_tokens=120) if key == "gemma" else llm.milmmt(text)
            back = ""
            with llm.Server("1b"):
                back = llm.milmmt(r["text"], "Hebrew", "Russian")["text"]
            print(f"{llm.MODELS[key]} ({r['sec']} с): {r['text']}\n  {v.he_to_cyr(r['text'], gender)[1]}\n  обратно: {back}")
        return
    if cmd == "goal":
        import step2_prepare as s2
        with llm.Server("gemma"):
            g = "женщина" if gender == "f" else "мужчина"
            r = llm.chat(f"Цель звонка: {text}\nГоворящий: {g}.", s2.SYSTEM_V3.format(gender_en="woman" if gender == "f" else "man"),
                         max_tokens=3000)
        data, status = s2.parse(r["text"])
        if not data:
            print("Gemma вернула не JSON:", status, "\n", r["text"][:500])
            return
        data, added = s2.ensure_short(data)
        v = cyr.Vocalizer()
        for c in data:
            c["cyr"] = v.he_to_cyr(c["he"], gender)[1]
        json.dump(data, open(CARDS, "w"), ensure_ascii=False, indent=1)
        for k, c in enumerate(data, 1):
            print(f"{k}. {c['cyr']}\n   {c['he']} — {c['ru']} ({c['when']})")
        print(f"\n{len(data)} карточек за {r['sec']} с, добавил код: {added or 'ничего'}; сохранено в {CARDS}")
        return
    if cmd == "match":
        if not os.path.exists(CARDS):
            print("Сначала: try.py goal \"…\"")
            return
        cards = json.load(open(CARDS))
        from emb import Embedder
        with llm.Server("1b"):
            ru = llm.milmmt(text, "Hebrew", "Russian")["text"]
        print("Черновик 1B:", ru)
        e = Embedder("e5-small")
        cv = e.encode([f"{c['when']}. {c['ru']}" for c in cards], "query")
        t0 = time.time()
        sim = (e.encode([ru]) @ cv.T)[0]
        top = [int(i) for i in sim.argsort()[::-1][:3]]
        print(f"e5-small ({(time.time() - t0) * 1000:.0f} мс):")
        for i in top:
            print(f"  {i + 1}. {cards[i]['cyr']} — {cards[i]['ru']}")
        if "--gemma" in sys.argv:
            import re
            lst = "\n".join(f"{k + 1}. {c['ru']} (когда: {c['when']})" for k, c in enumerate(cards))
            sys_ = ("Ты помогаешь русскоязычному человеку вести телефонный разговор на иврите. Карточки с готовыми ответами:\n" + lst +
                    "\n\nВыбери 3 карточки, которые он скорее всего захочет сказать в ответ на реплику, лучшую первой. "
                    "Ответь только JSON-массивом из трёх номеров, например [4, 7, 1].")
            with llm.Server("gemma"):
                r = llm.chat(f"Реплика на иврите: {text}\nЧерновой перевод: {ru}", sys_, max_tokens=20)
            nums = [int(x) for x in re.findall(r"\d+", r["text"]) if 1 <= int(x) <= len(cards)][:3]
            print(f"Gemma ({r['sec']} с):")
            for n in nums:
                print(f"  {n}. {cards[n - 1]['cyr']} — {cards[n - 1]['ru']}")


if __name__ == "__main__":
    main()
