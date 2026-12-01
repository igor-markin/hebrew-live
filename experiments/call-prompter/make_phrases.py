"""Список всех ивритских фраз шагов 1–2 с огласовкой, кириллицей и переводом: phrases.md (для проверки иврита)."""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
d = json.load(open(HERE + "/out/step4.json"))
items = d["items"]
NAMES = {"1b": "MiLMMT-1B", "4b": "MiLMMT-4B", "gemma": "Gemma 4 E4B"}
GOALS = {"dent": "Маккаби Дент, запись на проверку", "delivery": "перенос доставки посылки", "arnona": "арнона в муниципалитете"}


def cell(s):
    return str(s).replace("|", "\\|").replace("\n", " ")


out = ["# Ивритские фразы прототипа подсказок: проверить иврит",
       "",
       "Кириллица сделана автоматически: огласовка и ударение Phonikud 1.0 → конвертер `cyr.py`. Ударная гласная заглавная, "
       "в односложных словах ударение не показано. Род говорящего — мужской. Огласовка — в столбце «с огласовкой».",
       "Метки {ТЗ}, {ТЕЛ}, {ДР}, {ИМЯ} — места для номера удостоверения, телефона, даты рождения и имени; настоящих номеров здесь нет.",
       "",
       "## 1. Шаг C: перевод своих фраз ру→иврит (30 фраз × 3 модели)",
       "",
       "| № | Русский | Модель | Иврит | Кириллица | С огласовкой |",
       "|---|---|---|---|---|---|"]
for it in items:
    if not it["src"].startswith("C"):
        continue
    n, m = it["src"][1:].split("-")
    out.append(f"| {n} | {cell(it['ru']) if m == '1b' else ''} | {NAMES[m]} | {cell(it['he'])} | {cell(it['cyr'])} | {cell(it['vocalized'])} |")

for ver, title in (("v3-free", "основной вариант (промпт v3)"), ("v2-free", "промпт v2"), ("v2-schema", "промпт v2 с JSON-схемой"),
                   ("v1-free", "промпт v1"), ("v1-schema", "промпт v1 с JSON-схемой")):
    for g, gname in GOALS.items():
        rows = [it for it in items if it["src"].startswith(f"A-{ver}-{g}-")]
        if not rows:
            continue
        out += ["", f"## Шаг A: {gname} — {title}", "",
                "| № | Иврит | Кириллица | Перевод (Gemma) | Когда | С огласовкой |", "|---|---|---|---|---|---|"]
        for it in rows:
            out.append(f"| {it['src'].rsplit('-', 1)[1]}{' (добавил код)' if it.get('added') else ''} | {cell(it['he'])} | {cell(it['cyr'])} | {cell(it['ru'])} | {cell(it['when'])} | {cell(it['vocalized'])} |")
open(HERE + "/phrases.md", "w").write("\n".join(out) + "\n")
print(len(out))
