"""Огласованный иврит со знаком ударения → русские буквы, ударная гласная заглавной.

Вход — разметка Phonikud: огласовка, ударение U+05AB (ole) на букве ударного слога, звучащий шва U+05BD (meteg),
граница приставки «|». Если в слове нет знака ударения, ударный — последний слог (так же считает сам Phonikud).
Конвертер детерминированный: только таблицы и правила, без модели.

Правила записи:
- /e/ без ударения: «е» после согласной, «э» в начале слова и после гласной; под ударением всегда «Э»;
- в односложном слове ударение не показываем («тор», «шеш»);
- ח, כ без дагеша и ה пишем «х»; א и ע не пишем; ה в конце слова без огласовки не пишем;
- голая י (без огласовки) после хирика и внутри слова не читается, в конце слова и в אֵי… это «й» (правило Phonikud);
- י с огласовкой — согласная «й»: שְׁתַּ֫יִם → штАйим, בַּ֫יִת → бАйит.
"""
import re
import unicodedata

SHVA, HSEGOL, HPATAH, HQAMATS, HIRIQ, TSERE, SEGOL, PATAH, QAMATS, HOLAM, HOLAM_HASER, QUBUTS = (
    "ְ", "ֱ", "ֲ", "ֳ", "ִ", "ֵ", "ֶ", "ַ", "ָ", "ֹ", "ֺ", "ֻ")
DAGESH, METEG, RAFE, SHIN_DOT, SIN_DOT, QAMATS_QATAN, STRESS = "ּ", "ֽ", "ֿ", "ׁ", "ׂ", "ׇ", "֫"
GERESH = ("׳", "'", "’")
MAQAF = "־"

VOWEL = {PATAH: "а", QAMATS: "а", HPATAH: "а", HQAMATS: "о", QAMATS_QATAN: "о", SEGOL: "е", TSERE: "е", HSEGOL: "е",
         HIRIQ: "и", HOLAM: "о", HOLAM_HASER: "о", QUBUTS: "у"}
FULL_VOWELS = set(VOWEL)
CONS = {"ב": ("б", "в"), "ג": ("г", "г"), "ד": ("д", "д"), "ז": ("з", "з"), "ח": ("х", "х"), "ט": ("т", "т"),
        "כ": ("к", "х"), "ך": ("к", "х"), "ל": ("л", "л"), "מ": ("м", "м"), "ם": ("м", "м"), "נ": ("н", "н"),
        "ן": ("н", "н"), "ס": ("с", "с"), "פ": ("п", "ф"), "ף": ("п", "ф"), "צ": ("ц", "ц"), "ץ": ("ц", "ц"),
        "ק": ("к", "к"), "ר": ("р", "р"), "ת": ("т", "т")}
GERESH_CONS = {"ג": "дж", "ז": "ж", "צ": "ч", "ץ": "ч", "ת": "т", "ד": "д"}
RU_VOWELS = set("аеэиоуАЕЭИОУ")
HEB_WORD = re.compile(r"[א-ת֑-ׇ|'׳’־]+")


def _letters(word):
    """Разбить слово на буквы с их знаками: [(буква, {знаки}, есть_гереш)]."""
    out = []
    for ch in word:
        if "א" <= ch <= "ת":
            out.append([ch, set(), False])
        elif ch in GERESH and out:
            out[-1][2] = True
        elif "֑" <= ch <= "ׇ" and out:
            out[-1][1].add(ch)
    return out


def _vowel_of(marks):
    for m in marks:
        if m in VOWEL:
            return VOWEL[m]
    if SHVA in marks and METEG in marks:  # звучащий шва
        return "е"
    return None


def _has_full_vowel(marks):
    return bool(marks & FULL_VOWELS)


def word_to_cyr(word):
    """Одно огласованное слово (без пробелов) → кириллица с заглавной ударной гласной."""
    word = unicodedata.normalize("NFC", word).replace("|", "")
    letters = _letters(word)
    if not letters:
        return word
    units = []  # (текст, это_гласная, индекс_буквы)
    gnuva = set()  # номера гласных «патах гнува»: без знака ударения на них ударение не ставим
    n = len(letters)
    stress_letter = next((i for i, (_, m, _g) in enumerate(letters) if STRESS in m), None)

    for i, (ch, marks, ger) in enumerate(letters):
        prev = letters[i - 1] if i else None
        last = i == n - 1
        v = _vowel_of(marks)
        # ו: холам-мале, шурук или согласная
        if ch == "ו":
            prev_bare = prev is None or not (prev[1] & (FULL_VOWELS | {SHVA}))
            if HOLAM in marks or HOLAM_HASER in marks:
                if prev_bare and prev is not None:
                    units.append(("о", True, i))
                elif prev is None:
                    units.append(("о", True, i))
                else:
                    units += [("в", False, i), ("о", True, i)]
                continue
            if DAGESH in marks and not _has_full_vowel(marks) and not (SHVA in marks):
                if prev is None or not _has_full_vowel(prev[1]):
                    units.append(("у", True, i))
                else:
                    units += [("в", False, i), ("у", True, i)]
                continue
            # ו без огласовки после другой ו (וו) — одна «в»
            if prev is not None and prev[0] == "ו" and not marks:
                continue
            # Phonikud ставит холам/кубуц на букву перед ו (בֹּוקֶר, מְכֻוסֶּה): такая ו не читается
            if prev is not None and not marks and prev[1] & {HOLAM, HOLAM_HASER, QUBUTS}:
                continue
            # окончание ָיו → «ав»: ו после немой י
            units.append(("в", False, i))
            if v:
                units.append((v, True, i))
            continue
        if ch == "י":
            if marks - {STRESS, METEG, RAFE}:  # י с огласовкой (и со шва) — согласная
                units.append(("й", False, i))
                if v:
                    units.append((v, True, i))
                continue
            if prev is not None and HIRIQ in prev[1]:
                continue  # хирик мале: שֶׁלִּי → шелИ
            # голая י внутри слова не читается (как в Phonikud: הַלֵּידָה → халедА, אוֹקֵיי → окЭй),
            # кроме אֵי… (אֵיפֹה → эйфо) и י перед огласованной ו
            nxt = letters[i + 1] if not last else None
            if (not last and i and not (prev[0] == "א" and TSERE in prev[1])
                    and not (nxt[0] == "ו" and nxt[1] and SHVA not in nxt[1])):
                continue
            units.append(("й", False, i))
            continue
        if ch in "אע":
            if v:
                if last and PATAH in marks and ch == "ע" and i and not (letters[i - 1][1] & {PATAH, QAMATS}):
                    gnuva.add(len(units))
                    units.append(("а", True, i))  # патах гнува: ликбОа
                else:
                    units.append((v, True, i))
            continue
        if ch == "ה":
            if v:
                if last and PATAH in marks and DAGESH in marks:
                    gnuva.add(len(units))
                    units += [("а", True, i), ("х", False, i)]
                else:
                    units += [("х", False, i), (v, True, i)]
            elif DAGESH in marks or not last:
                units.append(("х", False, i))
            continue
        if ch == "ש":
            c = "с" if SIN_DOT in marks else "ш"
        elif ger and ch in GERESH_CONS:
            c = GERESH_CONS[ch]
        else:
            hard, soft = CONS.get(ch, (ch, ch))
            c = hard if DAGESH in marks else soft
        if last and ch == "ח" and PATAH in marks and not (letters[i - 1][1] & {PATAH, QAMATS}):
            gnuva.add(len(units))
            units += [("а", True, i), (c, False, i)]  # патах гнува: руах
            continue
        units.append((c, False, i))
        if v:
            units.append((v, True, i))

    vowel_pos = [k for k, u in enumerate(units) if u[1]]
    if not vowel_pos:
        return "".join(u[0] for u in units)
    if stress_letter is not None:
        stressed = next((k for k in vowel_pos if units[k][2] >= stress_letter), vowel_pos[-1])
    else:
        plain = [k for k in vowel_pos if k not in gnuva] or vowel_pos
        stressed = plain[-1]
        # ַיִם / ַיִים (штАйим, шинАйим, цохорАйим): ударение всегда на «а»
        tail = "".join(c for c in word if "\u05d0" <= c <= "\u05ea")
        if tail.endswith(("יים", "יִם")) or re.search("\u05b7[\u0591-\u05c7]*י\u05b4[\u0591-\u05c7]*י?[\u0591-\u05c7]*ם$", word):
            if len(plain) >= 2 and units[plain[-2]][0] == "а" and units[plain[-1]][0] == "и" and units[plain[-1]][2] == units[plain[-2]][2] + 1 \
                    and DAGESH not in letters[units[plain[-1]][2]][1]:  # חַיִּים — хайИм
                stressed = plain[-2]
    out = []
    for k, (t, is_v, _i) in enumerate(units):
        if is_v and t == "е":
            after_vowel = k == 0 or units[k - 1][1]
            t = "э" if after_vowel else "е"
        if is_v and k == stressed and len(vowel_pos) > 1:
            t = "Э" if t in "еэ" else t.upper()
        out.append(t)
    return "".join(out)


def to_cyr(text):
    """Огласованный текст → кириллица. Не-ивритские куски (знаки, цифры, латиница, {ТЗ}) остаются как есть."""
    text = unicodedata.normalize("NFC", text).replace(MAQAF, "-")
    parts = re.split(r"(\{[^}]*\})", text)  # метки {ТЗ}, {יום} оставляем как есть
    return "".join(p if p.startswith("{") else HEB_WORD.sub(lambda m: word_to_cyr(m.group(0)), p) for p in parts)


# ---------- род говорящего ----------
_SKIP = {"לא", "גם", "כבר", "רק", "עדיין", "מאוד", "ממש", "פשוט"}


def _plain(w):
    return "".join(c for c in w if "א" <= c <= "ת")


def set_gender(vocalized, gender):
    """Причастия ל"ה пишутся одинаково в мужском и женском роде (רוצה: роцЭ / роцА), огласовщик выбирает наугад.
    После «אני» (с пропуском «לא», «גם» и т. п.) ставим окончание по роду говорящего: m → ֶה, f → ָה."""
    if gender not in ("m", "f"):
        return vocalized
    words = vocalized.split(" ")
    after_ani = False
    for k, w in enumerate(words):
        p = _plain(w)
        if after_ani and p.endswith("ה") and len(p) >= 3:
            # огласовка буквы перед конечной ה (без мапика): сегол/цере/камац → нужный род
            m = re.search(r"([א-ת])([֑-ׇ]*)ה(?![ּ])([^א-ת]*)$", w)
            if m and re.search("[ֵֶָ]", m.group(2)):
                marks = re.sub("[ֵֶָ]", "ֶ" if gender == "m" else "ָ", m.group(2))
                words[k] = w[:m.start(2)] + marks + w[m.end(2):]
            after_ani = False
            continue
        if p == "אני":
            after_ani = True
        elif p not in _SKIP:
            after_ani = False
    return " ".join(words)


# ---------- числа ----------
DIGITS_HE = ["אֶ֫פֶס", "אַחַת", "שְׁתַּ֫יִם", "שָׁלוֹשׁ", "אַ֫רְבַּע", "חָמֵשׁ", "שֵׁשׁ", "שֶׁ֫בַע", "שְׁמ֫וֹנֶה", "תֵּ֫שַׁע"]


def digit_words(digits):
    """Цифры по одной в женском роде (так диктуют номера): [(иврит с огласовкой, кириллица)]."""
    return [(DIGITS_HE[int(d)], word_to_cyr(DIGITS_HE[int(d)])) for d in digits if d.isdigit()]


def dictate(number, group=3):
    """Диктовка номера группами по 3 цифры: (иврит, кириллица). Группы разделены запятой."""
    ds = [d for d in number if d.isdigit()]
    groups = [ds[k:k + group] for k in range(0, len(ds), group)]
    he = ", ".join(" ".join(DIGITS_HE[int(d)] for d in g) for g in groups)
    ru = ", ".join(" ".join(word_to_cyr(DIGITS_HE[int(d)]) for d in g) for g in groups)
    return he, ru


def strip_nikud(text):
    return re.sub(r"[֑-ׇ|]", "", text)


class Vocalizer:
    """Phonikud (ONNX) → огласовка с ударением. Модель грузится один раз."""

    def __init__(self, path=None):
        import os
        from phonikud_onnx import Phonikud
        path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "models/phonikud/phonikud-1.0.int8.onnx")
        self.m = Phonikud(path)

    def vocalize(self, text, gender="m"):
        # метку {ТЗ} и латиницу Phonikud не трогает, но на всякий случай прячем метки
        parts = re.split(r"(\{[^}]*\})", text)
        out = "".join(p if p.startswith("{") else self.m.add_diacritics(p) for p in parts)
        out = _mark_vocal_shva(out)
        return set_gender(out, gender)

    def he_to_cyr(self, text, gender="m"):
        v = self.vocalize(text, gender)
        return v, to_cyr(v)


def _mark_vocal_shva(text):
    """Правило Phonikud для звучащего шва в начале слова (mark_vocal_shva). В phonikud 0.4.1 phonemize() вызывает
    его, но теряет результат, поэтому применяем сами: לְ|הַנָחָה → леханахА."""
    from phonikud.utils import mark_vocal_shva

    def fix_one(w):
        letters = _letters(w)
        if not letters or SHVA not in letters[0][1] or METEG in letters[0][1]:
            return w
        return unicodedata.normalize("NFC", mark_vocal_shva(w))

    def fix(m):
        # то же правило для основы после приставки: הַ|מְּחִיר → хамехИр (Phonikud смотрит только на первую букву слова)
        w = m.group(0)
        if "|" in w:
            head, stem = w.rsplit("|", 1)
            return fix_one(head) + "|" + fix_one(stem)
        return fix_one(w)
    return HEB_WORD.sub(fix, text)
