"""Gender and «ты» through English: a port of Hebrew Live for Android's live/Gender.kt (0.35.0).

Bergamot translates he→en→ru, and English «I» and «you» have no gender or number: «אני הולכת … עייפה» came back «я иду
… устал», «לא יודע אם סיימת» «закончили ли вы». The Hebrew shows them more often: «אני חושבת», «את», «אתה», «אתם». Igor
06.12: the speaker's gender holds for the whole call, and «в иврите нет обращения на вы». `speaker` and `addressee` read
the Hebrew; `fix` mends the Russian word for word (the count of words stays). "m", "f"; "p" is many people (אתם).
"""
import regex as re

EDGE = '.,?!…:;"\'«»()—-'
I = {"אני", "ואני", "שאני", "כשאני"}
SKIP = {"לא", "גם", "כבר", "עדיין", "פשוט", "באמת", "ממש", "רק", "עוד", "די", "מאוד", "קצת", "בדיוק", "אז"}
MALE = set("צריך יכול מוכן בטוח שמח עייף מבין גר נשוי עסוק פנוי זקוק מעוניין רגיל לחוץ מצטער מתקשר מחפש מבקש מדבר מקבל משלם "
           "הולך יודע חושב זוכר עובד שומע נמצא נוסע חוזר יושב אוהב שואל".split())
FEMALE = set("צריכה יכולה מוכנה בטוחה שמחה עייפה מבינה גרה נשואה עסוקה פנויה זקוקה מעוניינת רגילה לחוצה מצטערת מתקשרת מחפשת "
             "מבקשת מדברת מקבלת משלמת הולכת יודעת חושבת זוכרת עובדת שומעת נמצאת נוסעת חוזרת יושבת אוהבת שואלת".split())
NOT_FORM = {"מחר", "מאוד", "מכאן", "משם", "ממש", "מקווה", "מה", "מי", "מאיפה", "מתי", "מקודם"}


def _core(t): return t.strip(EDGE)


def _form(word):
    if word in MALE: return 'm'
    if word in FEMALE: return 'f'
    if len(word) < 3 or word in NOT_FORM or word[0] in 'בלכוהש': return None
    if len(word) >= 4 and word[-1] == 'ת' and not word.endswith('ות') and not word.endswith('ית'): return 'f'
    if len(word) == 4 and word[1] == 'ו' and word[-1] not in 'התםןי': return 'm'
    if len(word) >= 4 and word[0] == 'מ' and word[-1] not in 'התםןי': return 'm'
    return None


def speaker(hebrew):
    """The speaker's gender when this Hebrew shows it («אני חושבת»): "m", "f" or None."""
    words = [w for w in (_core(x) for x in re.split(r'\s+', hebrew)) if w]
    for i, w in enumerate(words):
        if w not in I: continue
        j = i + 1
        while j < len(words) and words[j] in SKIP: j += 1
        if j < len(words):
            f = _form(words[j])
            if f: return f
    return None


def addressee(hebrew):
    """Who the Hebrew talks to: "m" (אתה), "f" (את as «you»), "p" (אתם, אתן), or None. Many wins over one."""
    tokens = [t for t in re.split(r'\s+', hebrew) if t]
    found = None
    for i, t in enumerate(tokens):
        w = _core(t)
        if len(w) > 2 and w[0] in 'וש':
            bare = w[1:]
            if bare.startswith('ש'): bare = bare[1:]
        else:
            bare = w
        b = w[2:] if w.startswith('כש') else bare
        if b in ('אתם', 'אתן'): return 'p'
        if b == 'אתה': found = found or 'm'
        elif b == 'את':
            nxt = _core(tokens[i + 1]) if i + 1 < len(tokens) else ''
            start = i == 0 or tokens[i - 1][-1] in '.,?!:;' or w != 'את' or \
                _core(tokens[i - 1]) in {"אם", "כי", "האם", "גם", "אז", "ואם", "רק", "עכשיו"}
            if start and not nxt.startswith('ה') and _form(nxt) != 'm': found = found or 'f'
    return found


NOT_PLURAL = {"אותם", "סתם", "בתם", "לכן"}
NOT_YOU_MANY = {"תיקו", "תורו", "תוכנו", "תפקידו", "תחומו", "תקציבו", "תוקפו", "תורמו"}
IMPERATIVE_MANY = {"הקישו", "לחצו", "בחרו", "המתינו", "השאירו", "פנו", "היכנסו", "הכנסו", "הזינו", "חייגו", "שימו"}


def plural(hebrew):
    """The Hebrew speaks to many: «אתם», «סיימתם», «לכם», the future «תוכלו», a menu's «הקישו»."""
    for w in (_core(x) for x in re.split(r'\s+', hebrew)):
        bare = w[1:] if len(w) >= 5 and w[0] in 'וש' else w
        if w in NOT_PLURAL: continue
        if w in ("אתם", "אתן", "ואתם", "שאתם") or len(w) >= 4 and w.endswith('תם') or len(w) >= 3 and w.endswith('כם') or \
                len(bare) >= 4 and bare[0] == 'ת' and bare[-1] == 'ו' and not bare.endswith('תו') and not bare.endswith('יו') and bare not in NOT_YOU_MANY or \
                bare in IMPERATIVE_MANY:
            return True
    return False


SHORT = {"уверен": "уверена", "рад": "рада", "готов": "готова", "должен": "должна", "занят": "занята", "свободен": "свободна",
         "согласен": "согласна", "болен": "больна", "доволен": "довольна", "обязан": "обязана", "способен": "способна",
         "знаком": "знакома", "счастлив": "счастлива", "благодарен": "благодарна", "жив": "жива", "прав": "права",
         "виноват": "виновата", "сам": "сама", "один": "одна", "здоров": "здорова", "голоден": "голодна", "нужен": "нужна",
         "заинтересован": "заинтересована"}
SHORT_BACK = {f: m for m, f in SHORT.items()}
PLURAL_SHORT = {"уверены": "уверен", "рады": "рад", "готовы": "готов", "должны": "должен", "заняты": "занят", "свободны": "свободен",
                "согласны": "согласен", "больны": "болен", "довольны": "доволен", "обязаны": "обязан", "способны": "способен",
                "знакомы": "знаком", "счастливы": "счастлив", "благодарны": "благодарен", "живы": "жив", "правы": "прав",
                "виноваты": "виноват", "сами": "сам", "здоровы": "здоров", "голодны": "голоден", "заинтересованы": "заинтересован"}
PREPOSITIONS = set("в во на с со к ко по из за у о об от до для через без при про над под перед между".split())
NOT_VERB = set("стол пол зал гол футбол вокзал сигнал канал журнал финал капитал генерал идеал материал персонал посол орел орёл "
               "осел осёл котел котёл угол узел дятел пепел уровень сила школа дела тела села пила мила".split())
YOU_PLURAL = {"вы": "ты", "вас": "тебя", "вам": "тебе", "вами": "тобой", "ваш": "твой", "ваша": "твоя", "ваше": "твоё", "ваши": "твои",
              "вашего": "твоего", "вашей": "твоей", "вашему": "твоему", "вашим": "твоим", "вашу": "твою", "ваших": "твоих",
              "вашими": "твоими", "вашем": "твоём"}
PRESENT_IRREGULAR = {"хотите": "хочешь", "дадите": "дашь", "едите": "ешь", "даёте": "даёшь", "даете": "даешь", "бежите": "бежишь"}
VOWELS = 'аеиоуыя'


def _split(token):
    s = next((i for i, c in enumerate(token) if c not in EDGE), len(token))
    e = max((i for i, c in enumerate(token) if c not in EDGE), default=-1) + 1
    return (token, '', '') if s >= e else (token[:s], token[s:e], token[e:])


def _same_case(model, word):
    return word[:1].upper() + word[1:] if model[:1].isupper() else word


def feminine(w):
    if w in NOT_VERB: return None
    if w in SHORT: return SHORT[w]
    if w.endswith('шёл') or w.endswith('шел'): return w[:-3] + 'шла'
    if w in ('мог', 'смог', 'помог', 'лёг', 'лег'): return 'легла' if w.startswith('л') else w + 'ла'
    if w.endswith('ёс'): return w[:-2] + 'есла'
    if w.endswith('ёз'): return w[:-2] + 'езла'
    if len(w) >= 4 and w.endswith('лся') and w[-4] in VOWELS: return w[:-3] + 'лась'
    if len(w) >= 3 and w.endswith('л') and w[-2] in VOWELS + 'ё': return w + 'а'
    return None


def masculine(w):
    if w in NOT_VERB: return None
    if w in SHORT_BACK: return SHORT_BACK[w]
    if w.endswith('шла'): return w[:-3] + 'шёл'
    if w in ('могла', 'смогла', 'помогла'): return w[:-2]
    if w == 'легла': return 'лёг'
    if w.endswith('есла'): return w[:-4] + 'ёс'
    if w.endswith('лась') and len(w) >= 6 and w[-5] in VOWELS: return w[:-4] + 'лся'
    if len(w) >= 4 and w.endswith('ла') and w[-3] in VOWELS: return w[:-1]
    return None


def single(w, g):
    if w in PLURAL_SHORT:
        m = PLURAL_SHORT[w]; return SHORT.get(m, m) if g == 'f' else m
    if w.endswith('шли'): m = w[:-3] + 'шёл'
    elif w in ('могли', 'смогли', 'помогли'): m = w[:-2]
    elif w.endswith('лись') and len(w) >= 6 and w[-5] in VOWELS: m = w[:-4] + 'лся'
    elif len(w) >= 4 and w.endswith('ли') and w[-3] in VOWELS: m = w[:-1]
    elif w.endswith('ёте'): return w[:-3] + 'ёшь'
    elif w.endswith('ете') and len(w) > 4: return w[:-3] + 'ешь'
    elif w.endswith('ите') and len(w) > 4: return PRESENT_IRREGULAR.get(w, w[:-3] + 'ишь')
    else: return PRESENT_IRREGULAR.get(w)
    return (feminine(m) or m) if g == 'f' else m


def _clause(tokens, at, after=6):
    end = at
    while end + 1 < len(tokens) and end + 1 <= at + after:
        if any(c in '.?!;:,' for c in _split(tokens[end])[2]) and end > at: break
        end += 1
    return range(at + 1, end + 1)


def fix(words, spk, adr, singular):
    """The Russian of one sentence with the genders it should have; with a single addressee «вы» becomes «ты»."""
    if not words or spk is None and adr is None: return list(words)
    out = list(words)

    def change(i, f, pronoun=False):
        lead, c, tail = _split(out[i]); low = c.lower()
        if not low or not all('а' <= ch <= 'я' or ch == 'ё' for ch in low): return
        if not pronoun and i > 0 and _split(out[i - 1])[1].lower() in PREPOSITIONS: return
        r = f(low)
        if r is not None and r != low: out[i] = lead + _same_case(c, r) + tail

    for i in range(len(words)):
        w = _split(out[i])[1].lower()
        if w == 'я' and spk is not None:
            for j in _clause(out, i): change(j, feminine if spk == 'f' else masculine)
        if w == 'ты' and adr in ('m', 'f'):
            for j in _clause(out, i): change(j, feminine if adr == 'f' else masculine)
    if singular and adr in ('m', 'f'):
        for i in range(len(out)):
            low = _split(out[i])[1].lower()
            you = YOU_PLURAL.get(low)
            if you is None: continue
            change(i, lambda _w, you=you: you, pronoun=True)
            if low == 'вы':
                for j in range(max(0, i - 3), i):
                    change(j, lambda w: single(w, adr) if w.endswith('ли') or w.endswith('лись') else None)
                for j in _clause(out, i): change(j, lambda w: single(w, adr))
    return out
