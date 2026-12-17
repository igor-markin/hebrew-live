"""English and Russian in a Hebrew call: a port of the check of Hebrew Live for Android's live/Foreign.kt (0.35.0; Igor
28.11: «У меня либо иврит в трубке, либо английский, либо русский»).

Phone menus say «для обслуживания на русском языке нажмите 9» in Russian; the Hebrew recognizer writes that as Hebrew
nonsense («גלאבסלורי מרוסקי»), and the translator makes it «Глабслори Руски». When a phrase's Hebrew does not look like
Hebrew (fewer than HEBREW_BELOW of its words are real Hebrew words), its audio goes to the English/Russian recognizer
(NeMo Parakeet TDT v3, models/parakeet). On Hebrew audio that one writes the Hebrew in Latin or Cyrillic letters or makes
up a phrase, and most of its words are in no dictionary; a piece counts as English or Russian when it has MIN_WORDS
words and MIN_KNOWN of them are real words of that language (the phone also asks for a sure model, a mean token
log-probability of -0.4; sherpa-onnx's Python API gives none for this model, so that test is not made here).

A phrase is Russian or English when such pieces cover CARD_SHARE of its time (the phone also when its Hebrew scores below
0.5; without the log-probabilities that took Hebrew phrases here, so not on the Mac): its text
is then the Russian as heard, or the English translated. Otherwise the Hebrew is translated and the foreign pieces
follow it as «(по-русски: …)», «(по-английски: … → …)».

A phrase whose Hebrew scores below NOT_HEBREW is not Hebrew whatever the pieces cover (*3555, 16.12: an Arabic and
Russian prompt scored 0.23 and its Russian covered 0.49; the Hebrew recognizer's text translated as nonsense came first,
«Чтобы объединить их в Лорате аль-Арабия…»): the translation of that text is not shown, only what was heard in Russian or
English, after OTHER when the pieces cover less than CARD_SHARE, or OTHER alone when nothing was heard. On the 80
phrases of 16.12 the real Hebrew ones scored 0.5 and up, the foreign ones 0.0–0.36.

The word lists (the most frequent words of each language, FrequencyWords by Hermit Dave, CC BY-SA 4.0) are Hebrew Live
for Android's assets/lex/{he,ru,en}.txt, read from TIRGUM_LEX (default core/lex/, not in the repository:
setup-translator.sh). Without them the check is off.
"""
import os

import numpy as np
import regex as re

HERE = os.path.dirname(os.path.abspath(__file__))
MIN_WORDS = 3
MIN_KNOWN = 0.7
HEBREW_BELOW = 0.8
CARD_SHARE = 0.5
NOT_HEBREW = 0.4
RATE = 16000
PAUSE_S = 0.2        # stretches for heard_between_pauses
QUIET_DB = 30
MIN_STRETCH_S = 1.0
ALL_HEBREW = 0.99   # a phrase this Hebrew is never taken for another language (phrases._languages)
MENU_HEBREW = 0.6    # below this a phrase is not taken for a Hebrew menu item waiting for its button (append_live)
OTHER = "[другой язык]"
PREFIXES = "ובלמהשכ"
WORD = re.compile(r"[\p{L}\p{Nd}]+(?:['’][\p{L}]+)?")
CYRILLIC = re.compile("[а-яёА-ЯЁ]")
LATIN = re.compile("[a-zA-Z]")
END = {".", "?", "!"}


class Lexicon:
    def __init__(self, words):
        self.words = words

    @staticmethod
    def load(folder=None):
        folder = folder or os.environ.get("TIRGUM_LEX") or os.path.join(HERE, "lex")
        words = {}
        for lang in ("he", "ru", "en"):
            p = os.path.join(folder, f"{lang}.txt")
            if os.path.isfile(p):
                with open(p, encoding="utf-8") as f: words[lang] = {l.strip().lower() for l in f if l.strip()}
        return Lexicon(words) if len(words) == 3 else None

    def known(self, lang, word):
        w = word.lower(); s = self.words.get(lang)
        if not s: return False
        if w in s: return True
        if lang == "he":
            for i in (1, 2):
                if len(w) - i >= 2 and all(c in PREFIXES for c in w[:i]) and w[i:] in s: return True
        return False

    def share(self, lang, text):
        ws = WORD.findall(text)
        if not ws: return None
        return sum(1 for w in ws if w.isdigit() or self.known(lang, w)) / len(ws)

    def hebrew(self, text):
        """How much the Hebrew recognizer's text looks like Hebrew: the share of real Hebrew words (1 with none)."""
        ws = [w for w in WORD.findall(text) if not w.isdigit()]
        if not ws: return 1.0
        return sum(1 for w in ws if self.known("he", w)) / len(ws)


def stretches(audio, rate=None):
    """[(start, end)] sample ranges of speech in `audio` split at pauses of PAUSE_S or longer: frames of 20 ms quieter than
    the loudest by QUIET_DB (and 6 dB above the quietest tenth); stretches shorter than MIN_STRETCH_S join the next."""
    rate = rate or RATE; f = rate // 50; n = len(audio) // f
    if n < 10: return [(0, len(audio))]
    db = 10 * np.log10(np.mean(np.asarray(audio[:n * f], np.float64).reshape(n, f) ** 2, axis=1) + 1e-10)
    quiet = db < max(db.max() - QUIET_DB, np.percentile(db, 10) + 6)
    cuts = []; s = None
    for i, q in enumerate(list(quiet) + [False]):
        if q and s is None: s = i
        elif not q and s is not None:
            if i - s >= PAUSE_S * 50 and s > 0 and i < n: cuts.append(((s + i) // 2) * f)
            s = None
    out = []; a = 0
    for c in cuts + [len(audio)]:
        if c - a >= MIN_STRETCH_S * rate or c == len(audio): out.append((a, c)); a = c
    if len(out) > 1 and out[-1][1] - out[-1][0] < MIN_STRETCH_S * rate: out[-2:] = [(out[-2][0], out[-1][1])]
    return out


def script(text):
    if CYRILLIC.search(text): return "ru"
    if LATIN.search(text): return "en"
    return None


def speech(tokens, times, offset, lexicon):
    """[(lang, text, start, end)]: the English and Russian pieces of what the recognizer heard (cut at sentence ends and
    where the alphabet changes), neighbours in the same language joined."""
    pieces = []; cur = None
    for i, tok in enumerate(tokens):
        t = times[i] if i < len(times) else (times[-1] if times else 0.0)
        lang = script(tok)
        if cur is not None and lang and cur["lang"] and lang != cur["lang"] and tok.startswith(" "):
            pieces.append(cur); cur = None
        if cur is None: cur = {"start": t, "last": t, "tokens": [], "lang": None}
        cur["tokens"].append(tok); cur["last"] = t
        if lang and cur["lang"] is None: cur["lang"] = lang
        if tok.strip() in END: pieces.append(cur); cur = None
    if cur is not None: pieces.append(cur)
    out = []
    for p in pieces:
        text = ''.join(p["tokens"]).strip()
        words = len(WORD.findall(text))
        known = lexicon.share(p["lang"], text) if p["lang"] else 0.0
        if not p["lang"] or words < MIN_WORDS or (known or 0.0) < MIN_KNOWN: continue
        s = [p["lang"], text, offset + p["start"], offset + p["last"] + .3]
        if out and out[-1][0] == s[0] and s[2] - out[-1][3] < 1.0:
            out[-1] = [s[0], out[-1][1] + " " + s[1], out[-1][2], s[3]]
        else:
            out.append(s)
    return [tuple(x) for x in out]


def not_hebrew(lexicon, hebrew):
    """Whether the Hebrew recognizer's text is too far from Hebrew to be translated (MIN_WORDS words at least)."""
    ws = [w for w in WORD.findall(hebrew) if not w.isdigit()]
    return len(ws) >= MIN_WORDS and lexicon.hebrew(hebrew) < NOT_HEBREW


def shown(ru, lines, share, foreign_only):
    """The Russian of a phrase with its Russian and English pieces (`lines`, as phrases.Phrases builds them)."""
    if not lines: return OTHER if foreign_only else ru
    heard = ' '.join(l["ru"] for l in lines)
    if share >= CARD_SHARE: return heard
    if foreign_only: return f"{OTHER} {heard}"
    said = {"ru": "по-русски", "en": "по-английски"}
    return ru + ' ' + ' '.join(f"({said[l['lang']]}: {l['text']}" + (f" → {l['ru']})" if l["lang"] == "en" else ")") for l in lines)


class Check:
    """The English/Russian recognizer and the word lists, shared by the sessions (`lock` guards the recognizer)."""

    def __init__(self, recognizer, lexicon, lock):
        self.rec, self.lexicon, self.lock = recognizer, lexicon, lock

    def not_menu(self, hebrew):
        """Too little Hebrew for a menu item: such a phrase does not wait for «אנא הקישו N» (16.12: a Russian prompt that
        waited took the next button's words, and its longer audio no longer gave the Russian)."""
        return self.lexicon.hebrew(hebrew) < MENU_HEBREW

    def suspect(self, hebrew):
        return len(WORD.findall(hebrew)) < 2 or self.lexicon.hebrew(hebrew) < HEBREW_BELOW

    def heard_between_pauses(self, audio, offset):
        """`heard`, again on each stretch of speech between pauses, for a phrase that is not Hebrew. A window that starts in
        a third language makes the recognizer write it in Latin letters and drop what follows (phone menu, 16.12: an Arabic
        then a Russian prompt gave no Russian; the Russian stretch alone was heard right)."""
        out = []
        for s, e in stretches(audio):
            for p in self.heard(audio[s:e], offset + s / RATE):
                if out and out[-1][0] == p[0] and p[2] - out[-1][3] < 1.0:
                    out[-1] = (p[0], out[-1][1] + " " + p[1], out[-1][2], p[3])
                else:
                    out.append(p)
        return out

    def heard(self, audio, offset):
        """English and Russian pieces in 16 kHz `audio` that starts at `offset` s."""
        with self.lock:
            st = self.rec.create_stream(); st.accept_waveform(16000, audio); self.rec.decode_stream(st)
            r = st.result
            return speech(list(r.tokens), list(r.timestamps), offset, self.lexicon)
