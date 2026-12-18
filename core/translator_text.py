"""What Bergamot is given and what it gives back, for numbers and phone menus: a port of Hebrew Live for Android's
live/TranslatorText.kt (0.35.0; Igor 06.12: «числа словами превращать в цифры, а «להקיש/הקישו N» в «нажмите N»»).

Bergamot translates through English with small models: «יש להקיש ארבעה» came back «должно быть оправдано четырьмя»,
«בין שמונה לשתם עשרה» «между восемью и девятым из десяти дней»; with «לחצו 4», «בין 8 ל-12» it gives «нажмите 4», «между 8
и 12». `hebrew` rewrites only the text the translator gets: the shown Hebrew and the word counts stay. `russian` mends
what comes back.
"""
import regex as re

EDGE = '.,?!…:;"\'״׳()'
PREFIXES = 'ובלמהשכ'
UNITS = {w: v for v, ws in enumerate(["אפס", "אחד אחת", "שניים שתיים שתים", "שלוש שלושה שלושת", "ארבע ארבעה ארבעת",
                                       "חמש חמישה חמשת חמישת", "שש שישה ששת", "שבע שבעה שבעת", "שמונה שמונת", "תשע תשעה תשעת"])
         for w in ws.split()}
TWO_BEFORE = {"שני", "שתי", "שנים"}       # two only before «עשר/עשרה»: alone they are also Monday, «second», «years»
TEN = {"עשר", "עשרה"}
TENS = {"עשרים": 20, "שלושים": 30, "ארבעים": 40, "חמישים": 50, "שישים": 60, "ששים": 60, "שבעים": 70, "שמונים": 80, "תשעים": 90}
HUNDREDS = {"מאה": 100, "מאתיים": 200}
HUNDREDS_OF = "מאות"
THOUSAND = {"אלף", "אלפים"}
TWO_THOUSAND = "אלפיים"
# a single number word is turned into digits only after these: a time, a range, a button
CONTEXT = {"שעה", "השעה", "בשעה", "לשעה", "משעה", "עד", "בין", "השעות", "בשעות", "משעות", "לחצו", "שלוחה", "שלוחת", "קומה", "בקומה",
           "חדר", "בחדר", "עמדה", "לעמדה", "מספר"}
NOT_AFTER = {"יום", "ביום", "ליום", "מיום", "היום", "ימי", "בימי", "באר", "מבאר", "לבאר"}   # «יום שני» is Monday, «באר שבע» a town
PRESS = {"הקישו", "להקיש", "הקישי", "הקש"}
PRESS_LEAD = {"יש", "נא", "אנא"}
# a menu key: «כוכבית אחת» is star-1 (18.12 14:39: left in words, the final translation dropped the 1 and no guard saw it)
KEYS = {"כוכבית", "סולמית"}
TWELVE = re.compile(r'(?<![\p{L}])([ובלמהשכ]{0,2})(שת|שנ)ם(?=\s+עשרה?(?![\p{L}]))')
SAID_PLAINER = [(re.compile(r'(?<![\p{L}])([ו]?)למעבר לנציג(?![\p{L}])'), r'\1לשיחה עם נציג'),
                (re.compile(r'(?<![\p{L}])מבית מכבי(?![\p{L}])(?!\s+שירותי)'), 'של מכבי')]


def _split(token):
    s = next((i for i, c in enumerate(token) if c not in EDGE), len(token))
    e = max((i for i, c in enumerate(token) if c not in EDGE), default=-1) + 1
    return (token, '', '') if s >= e else (token[:s], token[s:e], token[e:])


def _number(core, allow_two_before):
    """(prefix letters, kind, value) or None: «ולשתים» → («ול», 'u', 2)."""
    for strip in range(3):
        if strip >= len(core): break
        prefix = core[:strip]
        if not all(c in PREFIXES for c in prefix): break
        rest = core[strip:]
        kind = None
        if rest in UNITS: kind = ('u', UNITS[rest])
        elif allow_two_before and rest in TWO_BEFORE: kind = ('u', 2)
        elif rest in TEN: kind = ('x', 10)
        elif rest in TENS: kind = ('t', TENS[rest])
        elif rest in HUNDREDS: kind = ('h', HUNDREDS[rest])
        elif rest == HUNDREDS_OF: kind = ('H', 100)
        elif rest in THOUSAND: kind = ('T', 1000)
        elif rest == TWO_THOUSAND: kind = ('A', 2000)
        if kind: return prefix, kind[0], kind[1]
    return None


def hebrew(text):
    """The Hebrew a translator call gets."""
    if not text.strip(): return text
    said = text
    for rx, to in SAID_PLAINER: said = rx.sub(to, said)
    tokens = TWELVE.sub(lambda m: m.group(1) + 'שתים', said).split(' ')
    out = []; i = 0
    while i < len(tokens):
        w = _split(tokens[i])
        if w[1] in PRESS_LEAD and i + 1 < len(tokens) and _split(tokens[i + 1])[1] in PRESS:
            out.append(w[0] + 'לחצו' + _split(tokens[i + 1])[2]); i += 2; continue
        if w[1] in PRESS:
            out.append(w[0] + 'לחצו' + w[2]); i += 1; continue
        dash = w[1].find('-')
        if dash > 0 and w[1][:dash] in PRESS:
            out.append(w[0] + 'לחצו'); out.append(w[1][dash + 1:] + w[2]); i += 1; continue
        prev = _split(out[-1]) if out else None
        r = _run(tokens, i, prev[1] if prev else None, bool(prev) and prev[2].startswith(','))
        if r is not None:
            out.append(r[0]); i = r[1]; continue
        out.append(tokens[i]); i += 1
    # one menu item a sentence: «לחצו 2, להגשת תביעה … לחצו 3» lost its «нажмите 3» as one sentence (06.12)
    for k in range(1, len(out)):
        w = _split(out[k])
        if _split(out[k - 1])[1] == 'לחצו' and w[1].isdigit() and w[2].startswith(','):
            out[k] = w[0] + w[1] + '.' + w[2][1:]
    return ' '.join(out)


def _run(tokens, at, before, after_comma=False):
    first = _split(tokens[at])
    if before is not None and before in NOT_AFTER: return None
    nxt = _number(_split(tokens[at + 1])[1], False) if at + 1 < len(tokens) else None
    head = _number(first[1], allow_two_before=nxt is not None and nxt[0] == '' and nxt[1] == 'x')
    if head is None: return None
    if 'ה' in head[0]: return None        # «השלושה» the three, «המאה ה-20» the century
    total = current = 0; words = 0; tail = first[2]; j = at; last = ' '
    while j < len(tokens):
        w = _split(tokens[j])
        if j == at: n = head
        else:
            n = _number(w[1], False)
            if n is not None and not (n[0] == '' or n[0] == 'ו'): n = None
        if n is None: break
        if j > at and (tail or w[0]): break      # a comma ends the number
        v = n[2]; k = n[1]
        if k == 'u':
            if last in 'ux' and last != ' ': break
            current += v
        elif k == 'x':
            if last == 'u' and 1 <= current <= 9: current += 10
            elif last == ' ': current += 10
            else: break
        elif k == 't':
            if last in ('u', 't'): break
            current += v
        elif k == 'h':
            if last not in (' ', 'T'): break
            current += v
        elif k == 'H':
            if last != 'u': break
            current *= 100
        elif k == 'T':
            total += (1 if current == 0 else current) * 1000; current = 0
        elif k == 'A':
            if last != ' ': break
            total += 2000
        last = k; tail = w[2]; words += 1; j += 1
    if words == 0: return None
    value = total + current; prefix = head[0]; single = words == 1
    clock = None
    if j < len(tokens) and not tail and 0 <= value <= 24:
        nx = _split(tokens[j])
        if not nx[0] and nx[1] == 'וחצי': clock = f'{value}:30'
        if not nx[0] and nx[1] == 'ורבע': clock = f'{value}:15'
        if clock is not None: tail = nx[2]; j += 1
    if clock is None and single:
        kind = head[1]
        nn = _number(_split(tokens[j])[1], False) if j < len(tokens) else None
        lst = (after_comma and bool(before) and before.isdigit()) or \
            (tail.startswith(',') and nn is not None and (nn[0] == '' or nn[0] == 'ו') and nn[1] in 'uxt')
        contextual = lst or before is not None and (before in CONTEXT or before in KEYS or prefix.endswith('ל') or prefix.endswith('מ'))
        if first[1] == 'אלף' or kind == 'H' or kind == 'T' and value == 1000: return None
        if kind == 'u' and not contextual: return None
        if kind == 'u' and value == 1 and not lst and before != 'לחצו' and before not in KEYS and before not in ('שעה', 'בשעה', 'השעה'): return None
    digits = clock or str(value)
    lead = first[0] + (prefix + '-' if prefix else '')
    return lead + digits + tail, j


ENGLISH = {w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}
LATIN = re.compile(r'(?<![\p{L}])[A-Za-z]+(?![\p{L}])')
NIS = re.compile(r'(?<![\p{L}])(НИШ|NIS|ILS)(?![\p{L}])')
CLICK = re.compile(r'(?<![\p{L}])([Щщ])[её]лкните(?=\s+[0-9*#])')
CLICK_TWICE = re.compile(r'(?<![\p{L}])([Нн]ажмите\s+([0-9*#]+))\s+(?:клинуть|клики)\s+\2(?![0-9*#])')
NOT_WAITING = [(re.compile(a), b) for a, b in [
    (r'(?<![\p{L}])([Нн])е дожимая(?![\p{L}])', r'\1е дожидаясь'),
    (r'(?<![\p{L}])([Нн])е дожидается на линии(?![\p{L}])', r'\1е дожидаясь на линии'),
    (r'(?<![\p{L}])([Нн])е дожим(?![\p{L}])', r'\1е дожидаясь'),
    (r'(?<![\p{L}])существующую запись клик\s+(?=[0-9*#])', 'существующую запись, нажмите '),
    (r'(?<![\p{L}])в клинику войти в медицинскую карту(?![\p{L}])', 'в клинику, войти в медицинскую карту'),
]]
PRESS_RU = re.compile(r'(?<![\p{L}])(?:([Пп])ресс[аеуы]?|([Нн])ажат[оаы]?|[Pp]ress)(?=\s+[0-9*#]+\s*(?:[.,;!?]|$))')
AT_YOUR_SERVICE = re.compile(r'(?<![\p{L}])([Нн])а вашем сервисе(?![\p{L}])')
DENT = [(re.compile(r'(?<![\p{L}])(?:Dennett?|Dant|Dent|Деннет\p{L}*|Дант\p{L}*|Дент\p{L}*)\s+(?:Maccab(?:i|ee)|Маккаби)(?![\p{L}])'), 'Maccabi Dent'),
        (re.compile(r'(?<![\p{L}])(?:Maccabee|Маккаби)\s+(?:Dent|Dant|Дент)(?![\p{L}])'), 'Maccabi Dent')]
YOU_MID = re.compile(r'(?<=[\p{L}\d,;:»)\-] )В(?:ы|ас|ам|ами|аш|аша|аше|аши|ашего|ашей|ашему|ашим|ашими|ашу|аших)(?!\p{L})')


def russian(text):
    """The Russian a translator call gives back."""
    if not text.strip(): return text
    out = NIS.sub('шекелей', text)
    out = CLICK.sub(lambda m: 'Нажмите' if m.group(1) == 'Щ' else 'нажмите', out)

    def press(m, s):
        before = s[:m.start()].rstrip()
        return 'Нажмите' if not before or before[-1] in '.!?' else 'нажмите'
    s0 = out; out = PRESS_RU.sub(lambda m: press(m, s0), out)
    out = CLICK_TWICE.sub(lambda m: m.group(1), out)
    for rx, to in DENT: out = rx.sub(to, out)
    out = AT_YOUR_SERVICE.sub(lambda m: 'К вашим услугам' if m.group(1) == 'Н' else 'к вашим услугам', out)
    for rx, to in NOT_WAITING: out = rx.sub(to, out)
    out = YOU_MID.sub(lambda m: m.group(0).lower(), out)
    if any('а' <= c <= 'я' or 'А' <= c <= 'Я' for c in out):
        out = LATIN.sub(lambda m: ENGLISH.get(m.group(0).lower(), m.group(0)), out)
    return out
