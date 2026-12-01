"""Собирает report.md (в репозиторий) и report-private.md (реальные реплики звонков, только локально) из out/*.json."""
import json
import os
import statistics as st

HERE = os.path.dirname(os.path.abspath(__file__))
J = lambda p: json.load(open(HERE + "/" + p))  # noqa: E731
s1, s1t, s2, s3, s4, bench = J("out/step1.json"), J("out/step1_terms.json"), J("out/step2.json"), J("out/step3.json"), J("out/step4.json"), J("out/bench_phonikud.json")
PH = J("data/phrases_ru.json")

# Явные ошибки, которые я вижу сам; остальное — «нужно проверить».
ERR = {
    ("1b", 2): "«прийти к врачу», а не «записаться»", ("1b", 3): "הקלטה — аудиозапись", ("4b", 3): "הקלטה — аудиозапись",
    ("1b", 4): "הזמנה — заказ, не приём", ("4b", 6): "«после обеда» как еда (ארוחת הצהריים)",
    ("4b", 10): "канцелярит «вас просят повторить»", ("1b", 11): "דיבורים — «разговоры», фраза неграмматична",
    ("gemma", 11): "תאמר — «скажешь», нужен глагол «говорить»", ("1b", 13): "«по-русски или на английском» несогласовано",
    ("1b", 15): "דרכון — паспорт; метка стала {TZ}", ("1b", 16): "הקלטה — аудиозапись", ("4b", 16): "הקלטה — аудиозапись",
    ("gemma", 20): "WhatsApp вместо SMS", ("1b", 21): "על אילו כתובת — неграмматично", ("4b", 21): "באילו כתובת — неграмматично",
    ("4b", 25): "добавлено «вечера»", ("1b", 27): "женский род (מתקשרת) и «ארנו»", ("4b", 27): "«הארנון» вместо ארנונה",
    ("gemma", 30): "להתראה — «к предупреждению», нужно להתראות",
}


def step1_table():
    rows = ["| № | Русский | MiLMMT-1B | MiLMMT-4B | Gemma 4 E4B |", "|---|---|---|---|---|"]
    for i, ru in enumerate(PH):
        cells = []
        for m in ("1b", "4b", "gemma"):
            he = s1[m]["rows"][i]["he"]
            e = ERR.get((m, i + 1))
            cells.append(f"{he}<br>⚠ {e}" if e else f"{he}<br>нужно проверить")
        rows.append(f"| {i + 1} | {ru} | " + " | ".join(cells) + " |")
    return "\n".join(rows)


def step1_speed():
    rows = ["| Модель | Загрузка, с | с/фраза: среднее | медиана | макс | ток. на выходе (ср.) | ток/с Мак | Явных ошибок из 30 |",
            "|---|---|---|---|---|---|---|---|"]
    names = {"1b": "MiLMMT-1B Q8_0", "4b": "MiLMMT-4B Q4_K_M", "gemma": "Gemma 4 E4B Q4_K_M"}
    for m in ("1b", "4b", "gemma"):
        r = s1[m]["rows"]
        secs = [x["sec"] for x in r]
        rows.append(f"| {names[m]} | {s1[m]['load_sec']} | {st.mean(secs):.2f} | {st.median(secs):.2f} | {max(secs):.2f} | "
                    f"{st.mean(x['n_out'] for x in r):.1f} | {st.median(x['gen_tps'] for x in r):.0f} | {sum(1 for k in ERR if k[0] == m)} |")
    return "\n".join(rows)


def step1_terms():
    rows = ["| Русский | 1B со словарём | 4B со словарём |", "|---|---|---|"]
    for a, b in zip(s1t["1b"], s1t["4b"]):
        rows.append(f"| {a['ru']} | {a['he']} | {b['he']} |")
    return "\n".join(rows)


def step2_table():
    g = {"dent": "Маккаби Дент", "delivery": "доставка", "arnona": "арнона"}
    rows = ["| Промпт | Вариант | Цель | JSON | Фраз | Вход, ток. | Выход, ток. | Мак, с | ток/с | Телефон, с (оценка) |",
            "|---|---|---|---|---|---|---|---|---|---|"]
    for k, v in s2.items():
        if k.startswith("_"):
            continue
        ver, var, goal = k.split("-")
        rows.append(f"| {ver} | {'обычный' if var == 'free' else 'JSON-схема'} | {g[goal]} | {'парсится' if v['status'] == 'ok' else v['status']} | "
                    f"{v['n']} | {v['n_in']} | {v['n_out']} | {v['sec']:.0f} | {v['gen_tps']:.0f} | {v['phone_sec']:.0f} |")
    return "\n".join(rows)


def step3_scores():
    names = {"e5-ru": "multilingual-e5-small: перевод 1B ↔ «когда + перевод» карточки",
             "e5-he": "multilingual-e5-small: иврит ↔ «когда + иврит» карточки",
             "minilm-ru": "paraphrase-multilingual-MiniLM-L12-v2: перевод 1B ↔ «когда + перевод»",
             "e5-ru-sym": "multilingual-e5-small, симметрично (оба с «query:»)*",
             "gemma": "Gemma 4 E4B выбирает 3 номера", "1b": "MiLMMT-1B тем же запросом"}
    rows = ["| Способ | Верная в топ-3 (из 24) | выдуманные (11) | реальные (13) | Верная первой | Мак, с на реплику (медиана / макс) |",
            "|---|---|---|---|---|---|"]
    for m, s in s3["scores"].items():
        rows.append(f"| {names[m]} | **{s['top3']}** | {s['top3_inv']} | {s['top3_real']} | {s['top1']} | {s['sec_median']:.3f} / {s['sec_max']:.3f} |")
    return "\n".join(rows)


def cards_table():
    rows = ["| № | Иврит | Перевод (Gemma) | Когда |", "|---|---|---|---|"]
    for i, c in enumerate(s3["cards"]):
        rows.append(f"| {i + 1} | {c['he']} | {c['ru']} | {c['when']} |")
    return "\n".join(rows)


def cards_v3():
    rows = ["| № | Иврит | Кириллица | Перевод (Gemma) |", "|---|---|---|---|"]
    for it in s4["items"]:
        if it["src"].startswith("A-v3-free-dent-"):
            n = it["src"].rsplit("-", 1)[1] + (" (добавил код)" if it.get("added") else "")
            rows.append(f"| {n} | {it['he']} | {it['cyr']} | {it['ru']} |")
    return "\n".join(rows)


def utt_table(U, L, ru, M):
    rows = ["| id | Реплика (иврит) | Черновик 1B | Верные | e5-ru | minilm-ru | e5-ru-sym | Gemma |", "|---|---|---|---|---|---|---|---|"]
    for u in U:
        i, lab = u["id"], L[u["id"]]

        def f(m):
            t = M[m][i]["top"]
            if not lab:
                return ", ".join(map(str, t))
            return ", ".join(f"**{x}**" if x in lab else str(x) for x in t) + (" ✓" if set(t) & set(lab) else " ✗")
        rows.append(f"| {i} | {u['he']} | {ru[i]['ru']} | {', '.join(map(str, lab)) or 'нет'} | {f('e5-ru')} | {f('minilm-ru')} | {f('e5-ru-sym')} | {f('gemma')} |")
    return "\n".join(rows)


def bench_line():
    r = bench["res"]
    return (f"{bench['n']} фраз, 3 прохода: медиана {r['t1-pass2']['median'] * 1000:.0f} мс на фразу в 1 поток и "
            f"{r['t4-pass2']['median'] * 1000:.0f} мс в 4 потока, максимум {max(v['max'] for v in r.values()) * 1000:.0f} мс")


def main():
    tpl = open(HERE + "/report.tpl.md").read()
    st4 = s4["stats"]
    rep = {
        "{{STEP1_SPEED}}": step1_speed(), "{{STEP1_TABLE}}": step1_table(), "{{STEP1_TERMS}}": step1_terms(),
        "{{STEP2_TABLE}}": step2_table(), "{{STEP3_SCORES}}": step3_scores(), "{{CARDS}}": cards_table(),
        "{{UTT_INVENTED}}": utt_table(J("data/utterances_invented.json"), J("data/labels.json"), s3["ru"], s3["methods"]),
        "{{BENCH}}": bench_line(), "{{STEP4_AGREE}}": f"{st4['agree_with_ipa']} из {st4['total']}",
        "{{STEP4_N}}": str(st4["phrases"]), "{{CARDS_V3}}": cards_v3(),
    }
    for a, b in rep.items():
        tpl = tpl.replace(a, b)
    open(HERE + "/report.md", "w").write(tpl)
    real = HERE + "/out/private/step3_real.json"
    if os.path.exists(real):
        p = J("out/private/step3_real.json")
        txt = ("# Подбор карточек: реальные реплики (только локально, не в репозитории)\n\n"
               "Реплики собеседников из журналов Hebrew Live CLI (~/Library/Application Support/Hebrew Live CLI/logs): "
               "автоответчик Маккаби Дент (27.11, 26.11) и разговор с регистратурой поликлиники Маккаби (26.11). "
               "Взял только общие фразы: без имён, мест, подробностей о здоровье и номеров. Номер карточки — по таблице "
               "карточек в report.md. Жирный — верная карточка, ✓ — верная есть в топ-3.\n\n"
               + utt_table(J("data/private/utterances_real.json"), J("data/private/labels_real.json"), p["ru"], p["methods"]) + "\n")
        open(HERE + "/report-private.md", "w").write(txt)


if __name__ == "__main__":
    main()
