"""Шаг A: Gemma 4 E4B до звонка готовит 20–30 фраз {he, ru, when}. Результат: out/step2.json.

Два варианта: free — обычный ответ, schema — ответ, ограниченный JSON-схемой (грамматика llama.cpp).
"""
import json
import os
import re

import llm

HERE = os.path.dirname(os.path.abspath(__file__))
GOALS = {
    "dent": "Позвонить в Маккаби Дент и записаться на проверку к стоматологу, лучше утром.",
    "delivery": "Позвонить в службу доставки и перенести доставку посылки на другой день: меня не будет дома.",
    "arnona": "Позвонить в муниципалитет и спросить про счёт за арнону: почему выросла сумма и положена ли мне скидка.",
}
SYSTEM = """You prepare a cheat sheet for a phone call in Hebrew. The caller is a Russian-speaking {gender_en} who speaks little Hebrew.
Write 20 to 30 short phrases the caller may need to SAY during this call, in the order they are likely needed:
greeting and purpose of the call, details of the request, answers to the questions the clerk will probably ask
(ID number, name, date of birth, phone, preferred day and time), reacting to offered options (agree, refuse, ask for another time),
asking to repeat or speak slower, checking the price or the address, confirming and saying goodbye.
Rules:
- "he": natural spoken Israeli Hebrew, without nikud, at most 10 words, first person {gender_en} forms for the caller, polite.
- Never write real numbers. Where the caller must say his ID number write {{ТЗ}}, phone number {{ТЕЛ}}, date of birth {{ДР}}, name {{ИМЯ}}.
- "ru": Russian translation of "he".
- "when": in Russian, 3-8 words: in which moment of the call the phrase is needed (for example «если спросят номер удостоверения»).
Output ONLY a JSON array of objects with keys "he", "ru", "when". No markdown, no comments."""
# v2: в v1 поле "when" во всех 125 фразах вышло по-английски (модель скопировала названия разделов из правил),
# фраз — ровно минимум (20–23), а в списке Маккаби Дент появилось выдуманное «завтра в 10». v2 даёт пример на русском.
SYSTEM_V2 = SYSTEM.replace("Write 20 to 30 short phrases", "Write 25 to 30 short phrases").replace(
    '- "when": in Russian, 3-8 words: in which moment of the call the phrase is needed (for example «если спросят номер удостоверения»).',
    '- "when": WRITE IT IN RUSSIAN, 3-8 words: the moment of the call when the phrase is needed, from the caller\'s point of view.\n'
    '- Make the phrases specific to this call goal and to what this kind of clerk usually asks. Do not invent concrete dates, times or prices.\n'
    'Example of two items (another call):\n'
    '[{{"he": "אני רוצה לבטל את המנוי", "ru": "Я хочу отменить подписку", "when": "в начале, объяснить цель звонка"}},\n'
    ' {{"he": "מספר תעודת הזהות שלי {{ТЗ}}", "ru": "Мой номер удостоверения {{ТЗ}}", "when": "если спросят номер удостоверения"}}]')
# v3 (после проверки иврита Игорем 01.12): в v2 Gemma всё равно выдумала «в среду в 10», не дала коротких «да»/«нет»,
# написала «אני צריך להגיע מתי?» (вопросительное слово в конце). v3: метка {ВРЕМЯ}, обязательные короткие фразы,
# вопросительное слово в начале.
SYSTEM_V3 = SYSTEM_V2.replace(
    "Do not invent concrete dates, times or prices.",
    "Never name a concrete day, date, hour or price (no \"tomorrow\", \"Tuesday\", \"at 10\"): where the caller names a day "
    "or time, write the placeholder {{ВРЕМЯ}}, for example \"אפשר ב{{ВРЕМЯ}}?\".\n"
    "- Always include these short phrases exactly, each as a separate item: \"כן\" (Да), \"לא, תודה\" (Нет, спасибо), "
    "\"רגע, בבקשה\" (Минутку), \"אפשר לחזור על זה?\" (Повторите), "
    "\"אני דובר רוסית, אני לא מדבר עברית טוב\" (Я говорю по-русски, плохо говорю на иврите).\n"
    "- Use natural Hebrew word order: in a question the question word goes first, for example \"מתי אני צריך להגיע?\", "
    "\"איפה המרפאה?\", \"כמה זה עולה?\".")
# Короткие фразы, которые должны быть в любом списке. Если модель их пропустила, добавляем сами (ensure_short).
MUST = [("כן", "Да", "короткий ответ «да»"), ("לא, תודה", "Нет, спасибо", "короткий отказ"),
        ("רגע, בבקשה", "Минутку, пожалуйста", "когда нужно подумать или проверить"),
        ("אפשר לחזור על זה?", "Повторите, пожалуйста", "когда не поняли"),
        ("אני דובר רוסית, אני לא מדבר עברית טוב", "Я говорю по-русски, плохо говорю на иврите", "в начале, если трудно понимать")]


def ensure_short(items):
    """Добавить в конец обязательные короткие фразы, которых нет в списке. Возвращает (список, добавленные)."""
    have = {re.sub(r"[.!?,\s]+$", "", x["he"].strip()) for x in items}
    added = [dict(he=he, ru=ru, when=w, added=True) for he, ru, w in MUST if re.sub(r"[.!?,\s]+$", "", he) not in have]
    return items + added, [a["he"] for a in added]
SCHEMA = {"type": "array", "minItems": 20, "maxItems": 30,
          "items": {"type": "object", "required": ["he", "ru", "when"], "additionalProperties": False,
                    "properties": {"he": {"type": "string"}, "ru": {"type": "string"}, "when": {"type": "string"}}}}


def parse(text):
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        data = json.loads(t)
    except Exception as e:
        return None, f"не парсится: {e}"
    if not isinstance(data, list):
        return None, "не список"
    bad = [k for k, x in enumerate(data) if not (isinstance(x, dict) and all(isinstance(x.get(f), str) and x[f].strip() for f in ("he", "ru", "when")))]
    return data, (f"битых элементов {len(bad)}" if bad else "ok")


def main():
    import sys
    ver = sys.argv[1] if len(sys.argv) > 1 else "v1"
    system = {"v1": SYSTEM, "v2": SYSTEM_V2, "v3": SYSTEM_V3}[ver]
    path = HERE + "/out/step2.json"
    allres = json.load(open(path)) if os.path.exists(path) else {}
    res = {}
    with llm.Server("gemma", ctx=8192) as s:
        llm.chat("Привет", max_tokens=8)  # прогрев
        for variant in (("free",) if ver == "v3" else ("free", "schema")):
            for key, goal in GOALS.items():
                extra = {"response_format": {"type": "json_schema", "json_schema": {"schema": SCHEMA}}} if variant == "schema" else {}
                r = llm.chat(f"Цель звонка: {goal}\nГоворящий: мужчина.", system.format(gender_en="man"), max_tokens=3000, **extra)
                data, status = parse(r["text"])
                added = []
                if ver == "v3" and data:
                    data, added = ensure_short(data)
                t = r["t"]
                res[f"{ver}-{variant}-{key}"] = dict(goal=goal, status=status, added_by_code=added, n=len(data) if data else 0, items=data, raw=r["text"],
                                              sec=r["sec"], n_in=r["n_in"], n_out=r["n_out"], finish=r["finish"],
                                              prompt_ms=t.get("prompt_ms"), gen_ms=t.get("predicted_ms"),
                                              gen_tps=t.get("predicted_per_second"),
                                              phone_sec=round(2.5 + (r["n_out"] or 0) / 6.4, 1))
                print(variant, key, status, len(data or []), r["sec"], r["n_in"], r["n_out"], flush=True)
        res[f"_{ver}_load_sec"] = s.load_sec
    allres.update(res)
    json.dump(allres, open(path, "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
