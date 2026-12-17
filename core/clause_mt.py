"""Translation of a growing sentence for the append-only screen: a port of Hebrew Live for Android's live/ClauseMt.kt and
BergamotEngine.chunk / translateText (0.35.0).

`Translator` is shared by every session (one engine, models loaded once): it turns one Hebrew text into Russian with the
app's pre- and post-processing: numbers and menus said in words as digits (translator_text.hebrew), the dictionary of
terms as marks (terms), Bergamot he→en→ru, then translator_text.russian.

`ClauseMt` is per session: it remembers how far the open sentence was translated (as BergamotEngine does on the phone,
where there is one session), the genders of the call, and gives the screen the new words of each call.
Stops: 'end' (the sentence is translated to its end), 'frontier' (up to `upto`), 'cap' (cut at `max_new`), 'error',
'cancel'.
"""
import concurrent.futures, time

import regex as re

import gender, live_text as lt, number_guard, translator_text as tt

GENDER = True          # LiveSettings.gender
# Words a piece of a sentence often starts with, lowercased when they continue it.
COMMON_STARTS = set("Если И А Но Что Потому Когда Чтобы Или Так Это Как Где Который Которая Которые Которое Мы Вы Ты Он Она Они Там "
                    "Тогда Поэтому Даже Только Еще Ещё Уже Для В На С По От До Из К У О За Не Нет Да Все Всё Потом После Перед "
                    "Между Через Без При".split())


class Result:
    def __init__(self, words, stop, end_mark=None, tokens=0):
        self.words, self.stop, self.end_mark, self.tokens = list(words), stop, end_mark, tokens


def words_of(text):
    return [w for w in re.split(r'\s+', text) if w]


class Translator:
    """The engine and the dictionary, shared by all sessions. `engine(texts, src, dst)` translates a batch.
    `final` (final_mt.FinalMt or None): the settled phrases' translation, in the background (`final_submit`)."""

    def __init__(self, engine, terms, name="bergamot", final=None):
        self.engine, self.terms, self.name, self.final = engine, terms, name, final
        self.last_ms = 0.0; self.terms_lost = False
        self._bg = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="final-mt") if final else None

    def final_submit(self, text):
        """MiLMMT's translation of a settled Hebrew phrase, off the session's thread: a Future of
        {"ru": the text (translator_text.russian applied) or None, "why": why not taken, "ms", "wait_ms"}; None when off."""
        if self.final is None or self.final.dead: return None
        return self._bg.submit(self._final, text)

    def _final(self, text):
        """MiLMMT's translation of `text`. MiLMMT writes «Макби» for מכבי and «Асата» for אסותא by itself (the call of 17.12):
        when a name of the dictionary (a capitalized word of a term's Russian, shared index places included) is not in its text, it translates again with the terms
        as marks (9301, …), as for Bergamot. Only then: a mark keeps a name undeclined («в Хайфа»), and common terms come out
        in the nominative («о службе запись к врачу»). A mark lost, doubled or read as a year («в 9301 году»): not used
        ("names"), Bergamot's stays."""
        import final_mt
        source = tt.hebrew(text)                 # numbers and menus said in words as digits, as for Bergamot
        try: r = self.final.translate(source)
        except Exception as e: return {"ru": None, "why": "error", "err": str(e)[:200]}
        raw = ru = r["ru"]
        out = {"raw": raw, "ms": r.get("wall_ms"), "wait_ms": r.get("wait_ms")}
        marked, terms = self.terms.mark(source) if self.terms else (source, [])
        lost = [n for t in terms for n in _names(self.terms._resolve(t, "")) if not _has_name(raw, n) and _garbled(raw, n)]
        if lost:
            out["names_lost"] = lost
            fixed = _respell(raw, lost)
            if fixed is not None:            # only the misspelt word changes, the rest of MiLMMT's text stays (17.12 17:27:
                out["respelt"] = True        # the second pass said «Приветствую тебя и приветствую на … Маккаби»)
                ru = fixed; lost = []
        if lost:
            try: r = self.final.translate(marked)
            except Exception as e: return dict(out, ru=None, why="error", err=str(e)[:200])
            out["raw_marked"] = r["ru"]
            out["ms"] = (out["ms"] or 0) + (r.get("wall_ms") or 0)
            ru = None if _as_year(r["ru"], len(terms)) else self.terms.unmark(r["ru"], terms)
            if ru is None: return dict(out, ru=None, why="names")
        why = final_mt.usable(source, ru, number_guard.check(source, ru, "he", "ru"))
        return dict(out, ru=None if why else tt.russian(ru), why=why or None)

    def translate_text(self, text, src="he", dst="ru"):
        if src == dst: return text
        if not text.strip(): return ""
        t0 = time.time()
        source = tt.hebrew(text) if src == "he" else text
        marked, ru = self.terms.mark(source) if (src == "he" and dst == "ru" and self.terms) else (source, [])
        out = self.engine([marked], src, dst)[0].strip()
        self.terms_lost = False
        if ru:
            back = self.terms.unmark(out, ru)
            if back is None:
                out = self.engine([source], src, dst)[0].strip(); self.terms_lost = True
            else:
                out = back
        if dst == "ru": out = tt.russian(out)
        self.last_ms = (time.time() - t0) * 1000
        return out


class ClauseMt:
    def __init__(self, translator, trace=None, genders=lambda: (None, None, False), on_speaker=lambda g: None):
        self.tr = translator; self.trace = trace or (lambda d: None)
        self.genders = genders          # () -> (speaker, addressee, one_to_one)
        self.on_speaker = on_speaker
        self.cancelled = lambda: False
        self.covered = 0; self.produced = ""     # BergamotEngine.chunk's memory of the open sentence

    # ---- BergamotEngine.chunk ----
    def _chunk(self, text, forced, close, upto, src, dst):
        ws = text.split(' '); ws = [w for w in ws if w]
        n = len(ws) if close else max(0, min(upto if upto is not None else len(ws), len(ws)))
        if not forced:
            self.covered = 0; self.produced = ""
        elif forced.strip() != self.produced.strip():
            # a translation this engine did not write (dictated digits): the rest after its words
            al = self.tr.translate_text(' '.join(ws[:n]), src, dst)
            drop = len(words_of(forced))
            rest = self._keep_open(' '.join(words_of(al)[drop:]), close, ws, n)
            self.covered = n; self.produced = (forced + ' ' + rest).strip()
            return rest
        if n <= self.covered: return ""
        piece = ' '.join(ws[self.covered:n])
        out = self.tr.translate_text(piece, src, dst)
        if self.covered > 0: out = self._lower_first(out)
        out = self._keep_open(out, close, ws, n)
        self.covered = n; self.produced = (forced + ' ' + out).strip()
        return out

    @staticmethod
    def _keep_open(out, close, ws, n):
        """Within a sentence the model's own full stop of a piece is not the speaker's: dropped unless the source has one."""
        if close or n == 0: return out
        ends = bool(ws[n - 1]) and ws[n - 1][-1] in '.?!'
        return out[:-1] if not ends and out.endswith('.') else out

    @staticmethod
    def _lower_first(s):
        if len(s) < 2 or not s[0].isupper() or not s[1].islower(): return s
        first = s.split(' ', 1)[0]
        return s[0].lower() + s[1:] if first.rstrip(',.') in COMMON_STARTS else s

    # ---- ClauseMt ----
    def generate(self, text, forced, pairs=(), close=False, max_new=None, why="", upto=None, src="he", final=False):
        if src != "he": return self._run(text, forced, close, max_new, why, upto, src, "ru", final)
        digits = lt.dictated_digits(text)
        if digits is not None:
            shown = words_of(forced); al = words_of(digits)
            bare = lambda w: w.strip(''.join(c for c in w if not c.isalnum()))
            if len(shown) <= len(al) and [bare(w) for w in al[:len(shown)]] == [bare(w) for w in shown]:
                self.trace({"ev": "digits", "he": text, "out": digits, "why": why})
                return Result(al[len(shown):], "end")
        r = self._run(text, forced, close, max_new, why, upto, "he", "ru", final)
        greeted = lt.greeting_words(text, r.words)
        if greeted is not r.words: r = Result(greeted, r.stop, r.end_mark, r.tokens)
        return self._gendered(text, forced, r, why)

    def polish(self, text, words):
        """A whole phrase's translation from elsewhere (MiLMMT) through the same greeting and gender rules as `generate`."""
        r = Result(words, "end")
        greeted = lt.greeting_words(text, r.words)
        if greeted is not r.words: r = Result(greeted, "end")
        return self._gendered(text, "", r, "final-mt").words

    def _gendered(self, text, forced, r, why):
        if not GENDER or not r.words: return r
        heard = gender.speaker(text)
        if heard: self.on_speaker(heard)
        g_speaker, g_addressee, one_to_one = self.genders()
        to_whom = gender.addressee(text)
        spk = heard or g_speaker; adr = to_whom or g_addressee
        singular = to_whom in ('m', 'f') or one_to_one and to_whom is None and not gender.plural(text)
        shown = words_of(forced)
        fixed = gender.fix(shown + r.words, spk, adr, singular)[len(shown):]
        if fixed == r.words: return r
        self.trace({"ev": "gender", "why": why, "he": text, "was": ' '.join(r.words), "now": ' '.join(fixed),
                    "speaker": spk, "addressee": adr, "singular": singular})
        return Result(fixed, r.stop, r.end_mark, r.tokens)

    def translate_sentence(self, text, src="he", dst="ru"):
        """One whole sentence (the final text)."""
        if src == "he" and dst == "ru": return self.generate(text, "", close=True, why="transcript", final=True)
        return self._run(text, "", True, None, "transcript", None, src, dst, True)

    def _run(self, text, forced, close, max_new, why, upto, src, dst, final=False):
        t0 = time.time()
        if self.cancelled(): return Result([], "cancel")
        try:
            out = self._chunk(text, forced, close, upto, src, dst)
        except Exception as e:
            self.trace({"ev": "mt_error", "error": str(e)[:200]}); out = None
        if out is None: r = Result([], "error")
        elif close or upto is None: r = Result(words_of(out), "end")
        else: r = Result(words_of(out), "frontier")
        if max_new is not None and len(r.words) > max_new: r = Result(r.words[:max_new], "cap")
        self.trace({"ev": "mt", "why": why, "close": close, "he": text, "forced": forced, "out": out, "stop": r.stop, "upto": upto,
                    "max_new": max_new, "final": final, "ms": round((time.time() - t0) * 1000, 1), "terms_lost": self.tr.terms_lost})
        return r


def _names(ru):
    """The names in a term's Russian: its capitalized words (Маккаби in «круглосуточная горячая линия Маккаби»; Ассута)."""
    return [w for w in re.split(r"[\s«»\"„“”()]+", ru or "") if w[:1].isupper()]


def _has_name(text, name):
    """`name` in `text` in any case form: each word's stem (Хайф- for Хайфа, Хайфе)."""
    low = (text or "").lower()
    return all(w[:-1] in low if len(w) > 4 else w in low for w in name.lower().split())


def _garbled(text, name):
    """`name` misspelt in `text` («Макби» for Маккаби, «Асата» for Ассута, «Рашон» for Ришон), not translated by its
    meaning («по страхованию» for Битуах Леуми): only then is a second pass worth it."""
    import difflib
    stem = name.lower()[:-1] if len(name) > 4 else name.lower()
    return any(difflib.SequenceMatcher(None, w[:len(stem) + 1], stem).ratio() >= .6
               for w in re.findall(r"[\p{L}-]+", (text or "").lower()) if w[:1] == stem[:1])


def _respell(text, names):
    """`text` with each misspelt name written as the dictionary's (««Макби»» → «Маккаби», «Асаты» → «Ассуты»), keeping
    the word's case ending; None when a name has no such word: one written with a capital, inside the sentence or in
    quotes (not «Мама, …» at its start), and the closest to the name."""
    import difflib
    out = text
    for name in names:
        stem = name.lower()[:-1] if len(name) > 4 else name.lower()
        best = None
        for m in re.finditer(r"[\p{L}-]+", out):
            w = m.group()
            if not w[:1].isupper() or w[:1].lower() != stem[:1] or w.lower().startswith(stem): continue   # already right
            before = out[:m.start()].rstrip()
            if not (before and (before[-1] in "«\"„“" or before[-1] not in ".!?:")): continue
            r = difflib.SequenceMatcher(None, w.lower()[:len(stem) + 1], stem).ratio()
            if r >= .6 and (best is None or r > best[0]): best = (r, m)
        if best is None: return None
        m = best[1]
        out = out[:m.start()] + _with_ending(name, m.group()) + out[m.end():]
    return out


def _with_ending(name, heard):
    """`name` in the case form `heard` has: Ассута + «Асаты» → Ассуты; Ришон-ле-Цион + «Рашон-ле-Ционе» → Ришон-ле-Ционе;
    Маккаби does not change."""
    if name[-1] in "иоуэюе": return name
    for end in ("ой", "ей", "ом", "ем", "ы", "и", "е", "у", "ю", "а", "я"):
        if heard.endswith(end) and len(heard) > len(end) + 1:
            if name[-1] in "ая": return name[:-1] + end
            if name[-1] == "ь": return name[:-1] + end
            return name + end
    return name


def _as_year(text, n):
    """A mark the model took for a year: «в 9301 году»."""
    from terms import mark_of
    return any(re.search(mark_of(i) + r"\s+(?:год|г\.)", text or "") for i in range(n))
