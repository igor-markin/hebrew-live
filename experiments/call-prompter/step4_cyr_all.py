"""Шаг D: огласовка Phonikud + кириллица для всех ивритских фраз шагов 1–2, скорость Phonikud на CPU
и сверка с собственной транскрипцией Phonikud (IPA). Результат: out/step4.json и phrases.md."""
import json
import os
import re
import time

import phonikud

import cyr

HERE = os.path.dirname(os.path.abspath(__file__))
IPA = [("dʒ", "дж"), ("tʃ", "ч"), ("ts", "ц"), ("ʃ", "ш"), ("ʒ", "ж"), ("ʁ", "р"), ("χ", "х"), ("ʔ", ""), ("ɡ", "г"),
       ("j", "й"), ("v", "в"), ("b", "б"), ("d", "д"), ("f", "ф"), ("h", "х"), ("k", "к"), ("l", "л"), ("m", "м"),
       ("n", "н"), ("p", "п"), ("s", "с"), ("t", "т"), ("z", "з"), ("a", "а"), ("e", "е"), ("i", "и"), ("o", "о"), ("u", "у")]


def ipa_to_cyr(ipa):
    """Грубая кириллица из IPA Phonikud: только для сверки ударения и гласных, не для показа."""
    out = []
    for w in ipa.split():
        s = w
        for a, b in IPA:
            s = s.replace(a, b)
        s = re.sub("ˈ([аеиоу])", lambda m: m.group(1).upper(), s).replace("ˈ", "")
        if sum(c in "аеиоуАЕИОУ" for c in s) == 1:
            s = s.lower()
        out.append(s)
    return " ".join(out)


def norm(s):
    s = s.replace("э", "е").replace("Э", "Е")
    return re.sub(r"[^а-яА-ЯёЁ ]", "", s).split()


def collect():
    s1 = json.load(open(HERE + "/out/step1.json"))
    s2 = json.load(open(HERE + "/out/step2.json"))
    items = []
    for i, ru in enumerate(json.load(open(HERE + "/data/phrases_ru.json"))):
        for m in ("1b", "4b", "gemma"):
            items.append(dict(src=f"C{i + 1}-{m}", he=s1[m]["rows"][i]["he"], ru=ru))
    for k, v in s2.items():
        if k.startswith("_"):
            continue
        for j, x in enumerate(v["items"] or []):
            items.append(dict(src=f"A-{k}-{j + 1}", he=x["he"], ru=x["ru"], when=x["when"], added=x.get("added", False)))
    return items


def main():
    t0 = time.time()
    V = cyr.Vocalizer()
    load = time.time() - t0
    items = collect()
    cache = {}
    secs = []
    for it in items:
        if it["he"] not in cache:
            t = time.time()
            voc = V.vocalize(it["he"], "m")
            secs.append(time.time() - t)
            cache[it["he"]] = voc
        voc = cache[it["he"]]
        it["vocalized"] = voc
        it["cyr"] = cyr.to_cyr(voc)
        ref = ipa_to_cyr(phonikud.phonemize(voc))
        it["ipa_cyr"] = ref
        a, b = norm(re.sub(r"\{[^}]*\}", "", it["cyr"])), norm(ref)
        it["diff_words"] = [f"{x}≠{y}" for x, y in zip(a, b) if x != y] + (["число слов"] if len(a) != len(b) else [])
    secs.sort()
    uniq = len(cache)
    words = sum(len(he.split()) for he in cache)
    stats = dict(load_sec=round(load, 2), phrases=uniq, words=words, sec_median=round(secs[len(secs) // 2], 3),
                 sec_p90=round(secs[int(len(secs) * 0.9)], 3), sec_max=round(secs[-1], 3),
                 agree_with_ipa=sum(1 for it in items if not it["diff_words"]), total=len(items))
    print(stats)
    json.dump(dict(stats=stats, items=items), open(HERE + "/out/step4.json", "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
