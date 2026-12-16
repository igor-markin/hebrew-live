"""Text rules of the append-only screen: a port of Hebrew Live for Android's live/LiveText.kt (0.35.0), itself a port of
the desktop's append_live.py, clause_mt.py and cli.py. Each comment keeps the reason, with the recording it was found
on (the recordings themselves are never in a repository)."""
import difflib

import regex as re

import number_guard, weekday_guard

CLAUSE = re.compile(r'[.,?!…:;]["»”)]*$')
SENTENCE = re.compile(r'[.?!…]["»”)]*$')
PUNCTUATION = re.compile(r'[.,?!…:;]+')
PUNCTUATION_WORD = re.compile(r'[.,?!…:;»"”)\]]+')     # not a dash: «— 80» starts a word group
QUOTE_DOT = re.compile(r'(?<!\.)\.(»+)(\.?)$')
EDGE = '.,?!…:;«»"”()[]—–-'
WORD = re.compile(r'[\p{L}\p{N}_]+')
NON_WORD = re.compile(r'[^\p{L}\p{N}_]')
HEBREW = re.compile(r'[֐-׿]')
GREETING_AT = 4


def words_of(text):
    return [w for w in re.split(r'\s+', text) if w]


def has_words(text):
    """False for Hebrew with no word to translate: only single letters and marks («ת», «ם.»), the tail of a word cut at
    a pause. A number alone («2») is a word."""
    return any(sum(c.isalpha() for c in w) >= 2 or any(c.isdigit() for c in w) for w in words_of(text))


def new_words_cap(hebrew_words):
    """New translation words allowed when nothing heard follows: too few to finish the speaker's sentence for them."""
    return 2 * hebrew_words + 2


def as_ended(text):
    t = text.rstrip()
    return t if not t or SENTENCE.search(t) else t.rstrip(',;:—–- ') + '.'


def says_something(text):
    return any(c.isalnum() for c in text)


def ended_early(added, hebrew_words):
    """The model ended its sentence with far fewer words than the Hebrew it would cover."""
    return hebrew_words >= 3 and 2 * len(added) < hebrew_words


def speech(text):
    """Two words or more, one of them of three letters or a number: words the speaker said, not a fragment."""
    ws = words_of(text)
    return len(ws) >= 2 and any(sum(c.isalpha() for c in w) >= 3 or any(c.isdigit() for c in w) for w in ws)


def opening(word):
    """A shown word that only opens something («, „, ", ( or a dash): the sentence cannot end right after it."""
    return bool(word) and not any(c.isalnum() for c in word) and word[-1] in '«„"“(—–-'


def balance_quotes(words_in):
    """A closed card's translation with its «» paired; a sentence's full stop goes after its closing quote."""
    depth = 0; words = []
    for word in words_in:
        kept = []
        for ch in word:
            if ch == '«': depth += 1
            elif ch == '»':
                if depth == 0: continue
                depth -= 1
            kept.append(ch)
        if kept: words.append(''.join(kept))
    if depth > 0 and words:
        last = words[-1]; body = last.rstrip('.?!…')
        words[-1] = body + '»' * depth + last[len(body):]
    for i, word in enumerate(words):
        m = QUOTE_DOT.search(word)
        if not m: continue
        if m.group(2) or i == len(words) - 1 or (words[i + 1][:1] and words[i + 1][0].isupper()):
            words[i] = word[:m.start()] + m.group(1) + '.'
    return words


def repeat_run(text):
    """Most consecutive copies of any phrase of 1-15 words in `text`."""
    ws = WORD.findall(text.lower()); best = 1
    for size in range(1, min(15, len(ws) // 2) + 1):
        for start in range(0, len(ws) - size * 2 + 1):
            phrase = ws[start:start + size]; count = 1
            while start + size * (count + 1) <= len(ws) and ws[start + size * count:start + size * (count + 1)] == phrase:
                count += 1
            best = max(best, count)
    return best


def has_hebrew(text):
    return bool(HEBREW.search(text))


def same_text(a, b):
    """Two translations that differ only in case, spaces and marks around the words."""
    def norm(t): return [w for w in (x.strip(EDGE) for x in re.split(r'\s+', t.lower())) if w]
    return norm(a) == norm(b)


# The recognizer's known slips in names and menus, fixed for the translator (the shown Hebrew stays). From calls to
# Maccabi, Maccabi Dent and *6300 (27.11–08.12) and the log review of 07.12 (Igor's yes 07.12).
_P = r'(?<=(?:^|\s)[ובלמהשכ]{0,2})'
HEARD_AS = [(re.compile(a), b) for a, b in [
    (_P + r'מכבי פעם(?!\p{L})', 'מכבי פארם'),
    (_P + r'מכבי בן(?=,?\s+שלום(?!\p{L}))', 'מכבי דנט'),
    (_P + r'מכבי בן-(?=שלום(?!\p{L}))', 'מכבי דנט-'),
    (_P + r'מכבי דנד(?!\p{L})', 'מכבי דנט'),
    (_P + r'מכבי בידנט(?!\p{L})', 'מכבי דנט'),
    (r'(?<=ביטול\s)תואר(?!\p{L})', 'תור'),
    (r'(?<=מועד\s)תואר(?!\p{L})', 'תור'),
    (r'(?<=(?:^|\s))בתורין(?!\p{L})', 'בתורים'),
    (r'(?<=(?:^|\s))לניתוף(?=\s+שיחות(?!\p{L}))', 'לניתוב'),
    (r'(?<=(?:^|\s))לניתו[ףב] פסיחות(?!\p{L})', 'לניתוב שיחות'),
    (_P + r'מכבי (?:דן|דהיית)(?=,?\s+שלום(?!\p{L}))', 'מכבי דנט'),
    (r'(?<=(?:^|\s))בימין(?=\s+[א-ו][\'׳’](?!\p{L}))', 'בימים'),
    (r'(?<=(?:^|\s)[ו]?)חמיש(?!\p{L})', 'חמש'),
    (_P + r'אורתודנטי(?!\p{L})', 'אורתודונטי'),
    (_P + r'אורתודנטיה(?!\p{L})', 'אורתודונטיה'),
    (r'(?<=(?:^|\s))בטורין(?!\p{L})', 'בתורים'),
    (r'(?<=(?:^|\s))למיתוף(?!\p{L})', 'לניתוב'),
    (r'(?<=(?:^|\s))מרתעות השיניים(?!\p{L})', 'מרפאות השיניים'),
    (r'(?<=(?:^|\s))למכבידנט(?!\p{L})', 'למכבי דנט'),
    (r'(?<=(?:^|\s))ברוכים הבאים למכבי בידיהם(?!\p{L})', 'ברוכים הבאים למכבי דנט'),
    (_P + r'(?:מכאדי שירותי|מכדי שורטי) בריאות(?!\p{L})', 'מכבי שירותי בריאות'),
    (r'(?<=(?:^|\s))הצטרפות ענק, טורים(?!\p{L})', 'הצטרפות לרשימת המתנה, צפייה בתורים'),
    (r'(?<=(?:^|\s))לחנות מענות לי להתנצל(?!\p{L})', 'לחסוך זמן בלי להמתין על הקו'),
    (r'(?<=(?:^|\s))לבצעות במיקוד(?!\p{L})', 'לבצע מגוון פעולות במהירות'),
    (r'(?<=(?:^|\s))להמתין אל הקו(?!\p{L})', 'להמתין על הקו'),
    (r'(?<=(?:^|\s))לחסות זמן(?!\p{L})', 'לחסוך זמן'),
]]


def heard_fix(text):
    for rx, to in HEARD_AS: text = rx.sub(to, text)
    return text


PEACE = re.compile(r'^(?:[Мм]ир|[Сс][әа]л[еэа]м|[Пп]ривет|[Пп]риветствие)(\p{P}*)$')
GOOD = re.compile(r'^[Дд]о$')
BYE = re.compile(r'^свидания(\p{P}*)$')
FAREWELL = re.compile(r'(?<![\p{L}])[ול]?(?:להתראות|ביי)(?![\p{L}])')


def greeting_words(hebrew, words):
    """«מכבי שלום, אני איה» is a greeting: the small model writes «Maccabi, мир», «до свидания». When the Hebrew greets
    within its first words, the first of these becomes «здравствуйте»."""
    he = hebrew.split(' ')
    at = next((i for i, w in enumerate(he) if w.strip(EDGE) == 'שלום'), -1)
    if at < 0 or at > GREETING_AT: return words
    peace = next((i for i, w in enumerate(words) if PEACE.match(w)), -1)
    bye = -1 if FAREWELL.search(hebrew) else next((i for i in range(len(words) - 1) if GOOD.match(words[i]) and BYE.match(words[i + 1])), -1)
    found = [i for i in (peace, bye) if i >= 0]
    if not found: return words
    i = min(found)
    capital = i == 0 or SENTENCE.search(words[i - 1])
    first = 'Здравствуйте' if capital else 'здравствуйте'
    out = list(words)
    if i == bye:
        out[i] = first + BYE.match(words[i + 1]).group(1); del out[i + 1]
    else:
        out[i] = first + PEACE.match(words[i]).group(1)
    return out


def greeting_comma(text):
    """«מכבי דנט שלום, …»: a comma before the greeting tells the translator it is not part of the name."""
    ws = text.split(' ')
    at = next((i for i, w in enumerate(ws) if w.rstrip(EDGE) == 'שלום'), -1)
    if at < 1 or at > GREETING_AT: return text
    before = ws[at - 1]
    if not before or before[-1] in EDGE: return text
    ws[at - 1] = before + ','
    return ' '.join(ws)


META = re.compile(r'(?iu)(уточните,?\s+пожалуйста,?\s+что|что\s+именно\s+(вы\s+)?(хотите|нужно)\s+перевести|переводится\s+как|'
                  r'фраза\s*["«„]|\(\s*уточнение|не\s+могу\s+перевести|пожалуйста,\s+предоставьте)')


def runaway(forced, new, source):
    """How many of the `new` words to keep when the translation has run into a loop: three or more copies in a row of a
    phrase of 3-15 words, more copies than the Hebrew has. None when no loop."""
    ws = [NON_WORD.sub('', w.lower()) for w in list(forced) + list(new)]
    first = None
    for size in range(3, min(15, len(ws) // 3) + 1):
        for start in range(0, len(ws) - 3 * size + 1):
            phrase = ws[start:start + size]
            if any(phrase) and phrase == ws[start + size:start + 2 * size] and phrase == ws[start + 2 * size:start + 3 * size]:
                if first is None or start + size < first[0] + first[1]: first = (start, size)
                break
    if first is None: return None
    start, size = first; copies = 1
    while start + size * (copies + 1) <= len(ws) and ws[start + size * copies:start + size * (copies + 1)] == ws[start:start + size]:
        copies += 1
    if copies <= repeat_run(source): return None
    return max(0, start + size - len(forced))


def _facts(ws, language):
    found = []
    for word in ws:
        bare = word.strip(EDGE).lower()
        number = number_guard.classify(bare, language)
        days = weekday_guard.russian_days(bare)
        if any(c.isdigit() for c in bare) or bare in weekday_guard.RELATIVE: found.append(bare)
        elif number is not None: found.append(str(number[1]))
        elif days: found.append(days[0][0])
    return sorted(found)


def _days(ws):
    return any(w.strip(EDGE).lower() in weekday_guard.RELATIVE or weekday_guard.russian_days(w) for w in ws)


def changed_piece(shown, again, language='ru', context=2):
    """The words of `again` that changed where a number or a day is named, with `context` words around them; "" when
    the numbers and days are the same."""
    a, b = words_of(shown), words_of(again)
    ka = [w.strip(EDGE).lower() for w in a]; kb = [w.strip(EDGE).lower() for w in b]
    spans = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ka, kb, autojunk=False).get_opcodes():
        if tag == 'equal' or _facts(a[i1:i2], language) == _facts(b[j1:j2], language): continue
        if i1 == i2 == len(a) and not any(any(c.isdigit() for c in w) for w in b[j1:j2]) and not _days(b[j1:j2]): continue
        start, end = max(0, j1 - context), min(len(b), j2 + context)
        if spans and start <= spans[-1][1] + 1: spans[-1][1] = max(spans[-1][1], end)
        else: spans.append([start, end])
    pieces = [('… ' if s > 0 else '') + ' '.join(b[s:e]) + (' …' if e < len(b) else '') for s, e in spans]
    return ' '.join(pieces).replace('… …', '…')


DIGIT_WORDS = {w: str(v) for v, ws in enumerate(['אפס', 'אחד אחת', 'שתיים שניים שתים שנים', 'שלוש שלושה לוש', 'ארבע ארבעה',
                                                 'חמש חמישה חמיש', 'שש שישה', 'שבע שבעה', 'שמונה מונה', 'תשע תשעה'])
               for w in ws.split()}


def dictated_digits(text):
    """A card that is only digit words, three or more: the same digits, with the Hebrew's commas. None otherwise."""
    tokens = words_of(text.strip())
    if len(tokens) < 3: return None
    out = []
    for t in tokens:
        core = _strip_non_letters(t)
        d = DIGIT_WORDS.get(core)
        if d is None: return None
        tail = t[t.index(core) + len(core):] if core else ''
        out.append(d + ''.join(c for c in tail if c in ',.?'))
    return ' '.join(out)


def _strip_non_letters(t):
    s, e = 0, len(t)
    while s < e and not t[s].isalpha(): s += 1
    while e > s and not t[e - 1].isalpha(): e -= 1
    return t[s:e]
