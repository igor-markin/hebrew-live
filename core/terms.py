"""Words the translator gets wrong even when they are heard right: a port of Hebrew Live for Android's live/Terms.kt,
live/SharedTerms.kt, live/Vocabulary.kt and the shared dictionary reader of igor-markin/tirgum-core (kotlin/TirgumCore.kt,
spec/MATCHING.md, version 1).

Each term goes to the translator as a mark it keeps as it is (9301, 9302, …), and the mark becomes the Russian after
it, in the case the Russian word before the mark asks for. A mark lost on the way: the phrase is translated as it was.

The data is not in this repository: the shared dictionary (tirgum-core's dict/terms.tsv) and the owner's word list
(the desktop app's vocabulary.json) hold names, the word list family names. They are read from
  TIRGUM_CORE      a tirgum-core checkout, or a folder with terms.tsv        (default: core/tirgum-core, gitignored)
  TIRGUM_VOCABULARY the vocabulary.json                                        (default: core/vocabulary.json, gitignored)
Without them the built-in entries below are used, as the app does.
"""
import json, os

import regex as re

HERE = os.path.dirname(os.path.abspath(__file__))
MARK_BASE = 9301


def mark_of(i):
    return str(MARK_BASE + i)


# ---- tirgum-core: dictionary term matching, version 1 ---------------------------------------------------------------

def normalize(t):
    o = []
    for ch in t:
        c = ord(ch)
        if 0x591 <= c <= 0x5bd or c in (0x5bf, 0x5c1, 0x5c2, 0x5c4, 0x5c5, 0x5c7): continue
        if c in (0x5f4, 0x201c, 0x201d): o.append('"')
        elif c in (0x5f3, 0x2018, 0x2019): o.append("'")
        elif c in (0x5be, 0x2013, 0x2014): o.append('-')
        elif 65 <= c <= 90: o.append(chr(c + 32))
        else: o.append(ch)
    return ''.join(o)


CORE_PREFIXES = ["ו", "ה", "ב", "כ", "ל", "מ", "ש", "וה", "וב", "ול", "ומ", "וכ", "וש", "שה", "שב", "של", "שמ", "שכ", "כש", "בה", "לה",
                 "מה", "כה", "ושה", "וכש", "ובה", "ולה", "ומה", "וכה", "ושב", "ושל", "ושמ"]


def _letter(c): return 0x5d0 <= c <= 0x5ea or 97 <= c <= 122 or 48 <= c <= 57
def _inner(c): return c in (34, 39, 45)
def _space(c): return c in (32, 9, 10, 13, 11, 12, 0xa0)


def tokenize(n):
    r = []; i = 0
    while i < len(n):
        if not _letter(ord(n[i])): i += 1; continue
        j = i + 1
        while j < len(n):
            c = ord(n[j])
            if _letter(c): j += 1
            elif _inner(c) and j + 1 < len(n) and _letter(ord(n[j + 1])): j += 2
            else: break
        r.append((i, j, n[i:j])); i = j
    return r


def _space_only(n, a, b):
    return all(_space(ord(n[k])) for k in range(a, b))


class Term:
    def __init__(self, he, ru, en, scope, register, prefix, forms, key):
        self.he, self.ru, self.en, self.scope, self.register, self.prefix, self.forms, self.key = he, ru, en, scope, register, prefix, forms, key


class Index:
    def __init__(self, tsv):
        self.terms = []; self.whole = {}; self.inline = {}; self.unindexable = 0
        lines = tsv.split('\n'); head = lines[0].split('\t')
        col = {k: (head.index(k) if k in head else -1) for k in ('he', 'ru', 'en', 'scope', 'register', 'prefix', 'forms')}
        for line in lines[1:]:
            if not line.strip(): continue
            f = line.split('\t')
            def get(k): return f[col[k]] if 0 <= col[k] < len(f) else ''
            he = normalize(get('he')); toks = tokenize(he)
            ok = bool(toks) and toks[0][0] == 0 and toks[-1][1] == len(he)
            ok = ok and all(_space_only(he, toks[k - 1][1], toks[k][0]) for k in range(1, len(toks)))
            if not ok: self.unindexable += 1; continue
            forms = get('forms').split('|') if col['forms'] >= 0 and get('forms') else []
            t = Term(get('he'), get('ru'), get('en'), get('scope'), get('register'), col['prefix'] < 0 or get('prefix') != 'no', forms,
                     [x[2] for x in toks])
            self.terms.append(t)
            if t.scope in ('whole', 'whole+hint'): self.whole.setdefault(' '.join(t.key), []).append(t)
            if t.scope != 'whole': self.inline.setdefault(t.key[0], []).append(t)
        for l in self.inline.values(): l.sort(key=lambda t: -len(t.key))      # stable: the first row stays first

    @staticmethod
    def _pick(c, register):
        for want in (register, 'any'):
            for t in c:
                if t.register == want: return t
        return c[0]

    def _find(self, n, toks, i, first, prefixed):
        cands = self.inline.get(first)
        if not cands: return None
        hit = None; length = 0
        for t in cands:
            L = len(t.key)
            if hit is not None and L < length: break
            if prefixed and not t.prefix: continue
            if i + L > len(toks): continue
            if all(toks[i + k][2] == t.key[k] and _space_only(n, toks[i + k - 1][1], toks[i + k][0]) for k in range(1, L)):
                if hit is None: hit = []; length = L
                hit.append(t)
        return (hit, length) if hit is not None else None

    def term_for(self, he, register):
        toks = tokenize(normalize(he))
        if not toks: return None
        c = self.inline.get(toks[0][2])
        if not c: return None
        key = ' '.join(x[2] for x in toks)
        same = [t for t in c if ' '.join(t.key) == key]
        return self._pick(same, register) if same else None

    def plan(self, text, register):
        """(normalized text, whole-text Russian or None, [(s, e, pre, he, ru, en, scope)])."""
        n = normalize(text); toks = tokenize(n); whole = None
        if toks and all(_space_only(n, toks[k - 1][1], toks[k][0]) for k in range(1, len(toks))):
            c = self.whole.get(' '.join(x[2] for x in toks))
            if c: whole = self._pick(c, register).ru
        matches = []; i = 0
        while i < len(toks):
            hit = self._find(n, toks, i, toks[i][2], False); pre = ''
            if hit is None:
                w = toks[i][2]
                for p in CORE_PREFIXES:
                    if len(w) >= len(p) + 2 and w.startswith(p):
                        hit = self._find(n, toks, i, w[len(p):], True)
                        if hit is not None: pre = p; break
            if hit is not None:
                t = self._pick(hit[0], register)
                matches.append((toks[i][0] + len(pre), toks[i + hit[1] - 1][1], pre, t.he, t.ru, t.en, t.scope))
                i += hit[1]
            else:
                i += 1
        return n, whole, matches


_CASE_OF = {}
for _w in "без для до из из-за из-под кроме около от после против ради вместо возле вокруг у среди мимо внутри вне помимо насчёт относительно путём посредством вследствие ввиду".split(): _CASE_OF[_w] = 0
for _w in "к ко по согласно благодаря вопреки навстречу".split(): _CASE_OF[_w] = 1
for _w in "через про сквозь за".split(): _CASE_OF[_w] = 2
for _w in "с со над надо перед передо между под".split(): _CASE_OF[_w] = 3
for _w in "о об обо при".split(): _CASE_OF[_w] = 4
_DATIVE_VERB = set("звоню звонил звонила звонит звонят позвонил позвонила позвоню позвонит позвонить звонить помогаю помогает помогла помог помочь отвечает ответил ответила ответить".split())
_MOTION = set("пошёл пошел пошла пошли иду идём идем идти идут ходил ходила ходили еду едем едут ехать поеду поедем поехал поехала поехали приехал приехала приехали приеду приедем приехать ездил ездила езжу отправил отправила отправили отправлю отправляю отправлен отправлена отправить направил направила направлен направлена направляюсь обратился обратилась обратился обращусь обратиться подал подала подали подам подать подаю записал записала записали записан записана записаться запишусь вернулся вернулась вернусь вернуться возвращаюсь прийти придти пришёл пришел пришла пришли приду зашёл зашел зашла зайду заеду звоню звонил звонила позвонил позвонила позвоню позвонить звонить поступил поступила поступить попасть попал попала лечу летел летела полетел вошёл вошел войти вступил вступить перейти перешёл перевёл перевела перевести сдал сдала сдать положить войди войдите зайди зайдите иди идите приезжай приезжайте позвони позвоните отправь отправьте подай подайте повезли повёз повез повезла везу везём привёз привез привезли отвёз отвез отвезли".split())
_DROP = set('«»"\'“”„()[]{}.,;:!?…—–')


def case_before(before):
    ws = []
    for w in re.split('[ \t\n\r ]+', before):
        x = ''.join(c for c in w if c not in _DROP)
        if x: ws.append(x.lower())
    ws = ws[-4:]
    if not ws: return -1
    last = ws[-1]
    if last in ('в', 'во', 'на'):
        return 2 if any(w in _MOTION for w in ws[:-1]) else 4
    if last in _DATIVE_VERB: return 1
    return _CASE_OF.get(last, -1)


def form_after(t, before):
    c = case_before(before)
    return t.ru if c < 0 or len(t.forms) != 5 else t.forms[c]


# ---- the owner's word list (Vocabulary.kt) ---------------------------------------------------------------------------

V_PREFIXES = 'ובלהמכש'
TRANSLATOR_TERMS = 8
V_SPLIT = 4
# Names that come up in the calls, so that they are spelled the same every time; the owner's list goes first.
BUILT_IN = [("מכבי דנט", "Маккаби Дент"), ("מכבי פארם", "Маккаби Фарм"), ("מכבי", "Маккаби"), ("אסותא", "Ассута"),
            ("בשפה העברית", "на иврите"), ("זימון תורים", "запись к врачу"), ("התפתחות הילד", "развитие ребёнка"),
            ("אישורי מחלה", "больничные"), ("חידוש מרשם", "продление рецепта"), ("רפואה דחופה", "неотложная помощь"),
            ("כללית", "Клалит"), ("מאוחדת", "Меухедет"), ("לאומית", "Леумит"), ("רמת גן", "Рамат-Ган"), ("באר שבע", "Беэр-Шева"),
            ("כרמיאל", "Кармиэль"), ("חיפה", "Хайфа"), ("תל אביב", "Тель-Авив"), ("ירושלים", "Иерусалим"),
            ("פתח תקווה", "Петах-Тиква"), ("ראשון לציון", "Ришон-ле-Цион")]
# Built-in names that are also everyday words: a mark would turn «רפואה כללית» into «медицина Клалит».
AMBIGUOUS = {"כללית", "מאוחדת", "לאומית"}


def _v_bare(w): return w.strip('.,?!…:;"\'()[]-–—')
def _squeeze(w): return w.replace('-', '').replace('־', '').replace('"', '').replace('״', '')


def _glued(word, goal, first):
    if not word.endswith(goal): return False
    prefix = word[:len(word) - len(goal)]
    return len(prefix) <= 2 and len(prefix) < len(first) and all(c in V_PREFIXES for c in prefix)


class Vocabulary:
    def __init__(self, entries):
        self.entries = entries

    @staticmethod
    def parse(text):
        """Entries in priority order; an unreadable list is an empty vocabulary."""
        try:
            entries = []; seen = set()
            for item in json.loads(text)['entries']:
                he = ' '.join(str(item.get('he', '')).split()); ru = ' '.join(str(item.get('ru', '')).split())
                if he and he not in seen: entries.append((he, ru)); seen.add(he)
            return Vocabulary(entries)
        except Exception:
            return Vocabulary([])

    def with_built_in(self):
        have = {he for he, _ in self.entries}
        return Vocabulary(self.entries + [e for e in BUILT_IN if e[0] not in have])

    def heard(self, text, limit=TRANSLATOR_TERMS):
        """(Hebrew as it stands in text, translation) of the entries in text. «מכבי דנט», «מכבי-דנט» and «מכבידנט» are one
        entry, and a word said once serves one entry: the one higher in the list."""
        words = [_v_bare(w) for w in re.split(r'\s+', text) if w]
        solid = [_squeeze(w) for w in words]
        used = set(); found = []
        for he, ru in self.entries:
            goal = _squeeze(he.replace(' ', ''))
            if not ru or not goal or len(found) == limit: continue
            for start in range(len(words)):
                span = None
                for end in range(start + 1, min(start + V_SPLIT, len(words)) + 1):
                    if _glued(''.join(solid[start:end]), goal, solid[start]): span = range(start, end); break
                if span is not None and not any(k in used for k in span):
                    used.update(span)
                    prefix = len(''.join(solid[start:span[-1] + 1])) - len(goal)
                    found.append((' '.join(words[start:span[-1] + 1])[prefix:], ru))
                    break
        return found


# ---- Terms.kt and SharedTerms.kt -------------------------------------------------------------------------------------

# Whole phrases from mistakes seen in calls, each with Igor's yes (Maccabi Dent, 06–07.12)
ENTRIES = [(re.compile(a), b) for a, b in [
    (r'(?:(?<=(?:^|\s)ל)|(?<=(?:^|\s)בנושא\s))אורתודונטיה(?!\p{L})', 'ортодонтии'),
    (r'(?<=(?:^|\s))להשמעה וביטול מועד תור קיים(?!\p{L})', 'Чтобы прослушать или отменить существующую запись'),
    (r'(?<=(?:^|\s))לא הוקש מספר(?!\p{L})', 'Номер не набран'),
    (r'(?<=(?:^|\s))כניסה לתיק רפואי(?!\p{L})', 'войти в медицинскую карту'),
]]
PLACE = '\u0002'


class Terms:
    def __init__(self, vocabulary=None, index=None):
        voc = vocabulary or Vocabulary(list(BUILT_IN))
        self.vocabulary = Vocabulary([e for e in voc.entries if e[0] not in AMBIGUOUS])
        self.index = index

    @staticmethod
    def load(core_dir=None, vocabulary_path=None):
        core_dir = core_dir or os.environ.get('TIRGUM_CORE') or os.path.join(HERE, 'tirgum-core')
        vocabulary_path = vocabulary_path or os.environ.get('TIRGUM_VOCABULARY') or os.path.join(HERE, 'vocabulary.json')
        index = None
        for p in (os.path.join(core_dir, 'dict', 'terms.tsv'), os.path.join(core_dir, 'terms.tsv')):
            if os.path.isfile(p):
                with open(p, encoding='utf-8') as f: index = Index(f.read())
                break
        voc = Vocabulary(list(BUILT_IN))
        if os.path.isfile(vocabulary_path):
            with open(vocabulary_path, encoding='utf-8') as f: voc = Vocabulary.parse(f.read()).with_built_in()
        return Terms(voc, index)

    def info(self):
        return {"vocabulary": len(self.vocabulary.entries), "shared_terms": len(self.index.terms) if self.index else 0}

    def for_text(self, text):
        words = [(re.compile(r'(?<![\p{L}])([' + V_PREFIXES + r']{0,2})' + re.escape(he) + r'(?![\p{L}])'), ru)
                 for he, ru in self.vocabulary.heard(text)]
        return words

    def _shared(self, text, ru, first):
        idx = self.index
        if idx is None or len(normalize(text)) != len(text): return text
        _, _, matches = idx.plan(text, 'speech')
        if not matches: return text
        out = []; at = 0
        for s, e, pre, he, t_ru, en, scope in matches:
            keep = pre[:-1] if pre.endswith('ה') else pre
            frm = s - len(pre)
            if scope == 'inline-forced':
                initial = not keep and not text[:frm].strip()
                ru.append(PLACE + ('q' if initial else 'p') + he)
                mark = mark_of(first + len(ru) - 1)
                body = f'"{mark}"' if initial else mark
            elif scope == 'inline-english':
                body = en
            else:
                continue
            out.append(text[at:frm])
            if keep: out.append(keep + ' ')
            out.append(body); at = e
        out.append(text[at:])
        return ''.join(out)

    def pairs(self, text):
        """The terms said in `text` as (Hebrew, Russian) pairs, for a translator that takes reference translations
        (final_mt): the owner's word list, then the shared index, then the built-in phrases; each pair once."""
        out = list(self.vocabulary.heard(text))
        if self.index is not None and len(normalize(text)) == len(text):
            for _s, _e, _pre, he, ru, _en, _scope in self.index.plan(text, 'speech')[2]:
                if ru: out.append((he, ru))
        for rx, ru in ENTRIES:
            out += [(m.group(0).strip(), ru) for m in rx.finditer(text)]
        seen = set()
        return [p for p in out if not (p in seen or seen.add(p))]

    def mark(self, text):
        """`text` with its terms as marks, and the Russian of each mark in order."""
        ru = []

        def apply(lst, s):
            for rx, r in lst:
                def rep(m, r=r):
                    ru.append(r)
                    prefix = (m.group(1) or '') if m.re.groups >= 1 else ''
                    return (prefix + '-' if prefix else '') + mark_of(len(ru) - 1)
                s = rx.sub(rep, s)
            return s
        out = apply(ENTRIES, text)
        out = self._shared(out, ru, 0)
        out = apply(self.for_text(text), out)
        return out, ru

    def _resolve(self, entry, before):
        if not entry or entry[0] != PLACE: return entry
        he = entry[2:]
        t = self.index.term_for(he, 'speech') if self.index else None
        return form_after(t, before) if t else he

    def unmark(self, out, ru):
        """The translation with each mark as its Russian; None when a mark is missing or doubled."""
        s = out
        for i, r in enumerate(ru):
            m = re.compile(r'(?<![A-Za-z0-9])' + mark_of(i) + r'(?![A-Za-z0-9])')
            if len(m.findall(s)) != 1: return None
            if len(r) > 1 and r[0] == PLACE and r[1] == 'q':
                q = re.search('["«“„”]' + mark_of(i) + '["»”“„]', s)
                if q:
                    s = s[:q.start()] + self._resolve(r, s[:q.start()]) + s[q.end():]; continue
            at = m.search(s)
            s = s[:at.start()] + self._resolve(r, s[:at.start()]) + s[at.end():]
        return s
