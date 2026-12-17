"""Append-only phrases for the core server: a port of Hebrew Live for Android's live/AppendLive.kt (0.35.0), itself a port of
the desktop's append_live.py (AppendProcessor). Igor 16.12: «на телефоне уже всё круто работало» — the phone's logic, on
the Mac.

Hebrew comes word by word from the streaming zipformer (tokens with times). Words go into a card; a card is a phrase on
screen: its Hebrew and its Russian, only ever added to. The open sentence of a card is translated while it grows (the
draft): a call is made when a clause ends (comma, ;, :) and a word after it is heard, up to that clause; or, without a
clause end, when the first untranslated word would otherwise miss DEADLINE seconds, up to all but the last word. Each
draft call translates the whole open sentence again (draft_whole, 0.29.0), and its translation takes the place of that
sentence's draft. A sentence end or a pause closes the card with a call that translates the rest. A long phrase is cut
at a comma after SPLIT_AT seconds of speech and at SPLIT_MAX seconds anyway (Igor 08.12: «делить по паузам ~5 с»), so a
long run of speech without pauses becomes cards of 5–8 s, each with its translation while the speech goes on. A draft
call stops before a number or a day the Hebrew has not said. A closed card is translated once more as a whole (the
final pass) unless its last call already translated the whole sentence to its end; the final replaces the draft unless
it has a number or a day the Hebrew does not, is cut short or still has Hebrew letters.

Differences from the phone: the English/Russian language check (Foreign*) is not here; translation calls run in the
caller's thread (Bergamot takes 5–40 ms a call, so there is no translator thread and no pre-emption); the recognizer's
endpoint is the server's pause (see server.py).

Times are seconds on the audio clock (seconds of audio heard since the session began). `now()` gives the audio second
the session is at; a word's `shown` is when it was shown, `end` where it ends in the audio.
"""
import collections, time

import live_text as lt, menu_words, number_guard, weekday_guard

PAUSE_JOIN = .5      # a word within this many seconds of the card's last word goes on in the same card
HOLD_LAG = 2.5       # how long after that a held card waits for such a word
# The server (phrases.py, 17.12): a lecture pauses 0.8-2 s inside its sentences (the event of 18:32: 157 cards cut by a
# pause mid-sentence, the pause's median 1.5 s). A card without its full stop goes on with a word ending within
# SERVER_JOIN of its last word, and waits SERVER_JOIN + SERVER_HOLD for it at most. 17.12 19:55: 2 s made the voice
# lag too much at the event (final 2.1-4.2 s after the speech); Igor asked to try 1 s.
SERVER_JOIN = 1.0
SERVER_HOLD = 0.5
CONTEXT = 2
SAFETY = .3          # seconds kept in reserve before the deadline
QUIET = 1.0          # seconds without a newer word after which the last word may be translated
REACH = 3            # words after a call's Hebrew whose number its translation may already have
GLUE = 1.0           # seconds after a word in which a token without a space still belongs to it
FINAL_TRIES = 6
HOLD_MAX = 4.0
RECENT = 40
FIRST_WORD = .8      # a card starts where its first word ends: the word itself began about this long before
AWAIT = 3.0          # how long a menu item ended by a full stop waits for its «אנא הקישו N» (seconds after its last word)
MENU_RECENT = 3      # a card is in a menu when one of this many cards before it ended with a button

# LiveSettings of 0.35.0
DEADLINE = 3.0
SPLIT_AT = 5.0
SPLIT_MAX = 8.0
DRAFTS = True
DRAFT_WHOLE = True
FINAL_PASS = True
WEEKDAYS = True
NUMBERS = True
FINAL_DIFFERS = False      # the final pass uses the draft's model (no bigger one since 0.32.2)


class Word:
    __slots__ = ("text", "end", "shown")

    def __init__(self, text, end):
        self.text, self.end, self.shown = text, end, 0.0


class Card:
    def __init__(self, cid, start, source=""):
        self.id, self.start, self.source = cid, start, source
        self.src = "he"; self.words = []; self.out = []
        self.covered = 0; self.base = 0; self.base_out = 0
        self.refined = None; self.final_state = None; self.whole_close = False; self.final_tries = 0
        self.tried = None; self.end_mark = None
        self.closing = False; self.closed = False; self.reason = None
        self.button = False; self.held = False; self.closing_at = None
        self.awaits = None   # "button": a menu item's «אנא הקישו N» may still come; "digit": the digit after «כוכבית»
        self.lang = "he"
        self.sent_final = False

    def hebrew(self, start=0, end=None):
        """The Hebrew words from `start` to `end` as the translator and the checks get them."""
        stop = min(len(self.words) if end is None else end, len(self.words))
        heard = ' '.join(w.text for w in self.words[min(start, stop):stop])
        text = lt.heard_fix(lt.greeting_comma(heard) if start == 0 else heard)
        if not text or not menu_words.ENABLED: return text
        fixed = menu_words.fix(text)
        whole = end is None or end >= len(self.words)
        if self.button and whole and not lt.SENTENCE.search(fixed): return fixed.rstrip(',;:') + '.'
        return fixed

    def hebrew_text(self): return ' '.join(w.text for w in self.words)
    def speech_seconds(self): return (self.words[-1].end if self.words else self.start) - (self.start - FIRST_WORD)
    def russian_text(self): return self.refined if self.refined is not None else ' '.join(self.out)
    def draft_text(self): return ' '.join(self.out)
    def last_end(self): return self.words[-1].end if self.words else self.start

    @property
    def settled(self): return self.closed and self.final_state is not None


PRESS_HE = __import__('regex').compile(r'(?<!\p{L})(?:ה?קיש|הקש|לחצ)')


class AppendLive:
    """`mt`: a clause_mt.ClauseMt; `on_card(card)` is called whenever a card changes, `on_partial(text)` with the word
    the recognizer is still writing, `trace(event, fields)` for the session log. `now()`: the audio clock."""

    def __init__(self, mt, on_card, now, trace=None, on_partial=None, join=PAUSE_JOIN, hold=HOLD_LAG):
        self.mt, self.on_card, self.now, self.join, self.hold = mt, on_card, now, join, hold
        self.trace = trace or (lambda ev, d: None)
        self.on_partial = on_partial or (lambda t: None)
        self.cards = []; self.recent = collections.deque(maxlen=RECENT); self.pairs = []
        self.finals = collections.deque(); self.timings = collections.deque(maxlen=20)
        self.card = None; self.counter = 0; self.source = ""
        self.seen = 0; self.current = None; self.idle = 0; self.stream_start = 0.0; self.partial = None
        self.lags = collections.deque(maxlen=50)
        self.running = False
        self.waiting = lambda c, upto: False     # the language check of the phone: not on the server
        self.not_menu = lambda text: False       # foreign.Check.not_menu: a phrase too far from Hebrew to be a menu item

    # ---- the recognizer stream ----
    def collect(self, tokens, timestamps, stream_start, decoded, final=False, reason=None, pause=False):
        self.stream_start = stream_start
        fresh = len(tokens) > self.seen
        done = []
        for k in range(self.seen, len(tokens)):
            token = tokens[k]
            stamp = timestamps[k] if k < len(timestamps) else (timestamps[-1] if timestamps else 0.0)
            piece = token.replace('▁', ' ').strip()
            if lt.PUNCTUATION.fullmatch(piece):
                # «תור ,»: the mark ends the word before it, it is not a word of its own
                if self.current is not None: self.current.text += piece; continue
                if done: done[-1].text += piece; continue
                self._punctuate(piece); continue
            spaced = token.startswith(' ') or token.startswith('▁')
            if self.current is None and not done and not spaced and self._glue(token, stamp): continue
            if spaced and self.current is not None:
                done.append(self.current); self.current = None
            if self.current is None: self.current = Word('', 0.0)
            self.current.text += piece
            self.current.end = stream_start + stamp + .04
        self.seen = len(tokens)
        # a word is finished when the next word starts, at a pause, or after two decoded chunks that brought nothing
        self.idle = 0 if fresh else self.idle + (1 if decoded else 0)
        if self.current is not None and (final or self.idle >= 2):
            done.append(self.current); self.current = None
        ws = [w for w in done if w.text]
        if ws: self._show(ws)
        p = self.current.text if self.current is not None and self.current.text.strip() else None
        if p != self.partial:
            self.partial = p; self.on_partial(p)
        self._chunk(final, reason, pause)

    def stream_reset(self):
        self.seen = 0; self.idle = 0

    def tick(self):
        self._expire(); self._schedule()

    def open_words(self):
        """The open card's Hebrew and the word still being written: what the screen shows as heard."""
        c = self.card
        he = c.hebrew_text() if c is not None and not c.closed and not c.closing else ''
        if self.current is not None and self.current.text: he = (he + ' ' + self.current.text).strip()
        return he

    def _menu_item(self, c):
        first = c.words[0].text if c.words else None
        if first is None: return False
        return len(first) >= 3 and first.startswith('ל') and not any(PRESS_HE.search(w.text) for w in c.words)

    def _glue(self, token, stamp):
        """A token without a space right after a pause goes on the open card's last word (the quiet end of a word)."""
        c = self.card
        if c is None or c.closing or c.closed or not c.words: return False
        word = c.words[-1]; end = self.stream_start + stamp + .04
        if not (0.0 <= end - word.end <= GLUE): return False
        word.text += token.replace('▁', ' ').strip(); word.end = end
        self._publish(c); self.trace("append_glued", {"card": c.id})
        return True

    def _show(self, ws):
        t = self.now(); touched = []
        for word in ws:
            o = self.card
            if o is not None and o.awaits and not o.closing:
                if menu_words.lead(word.text) if o.awaits == "button" else menu_words.digit_word(word.text):
                    o.awaits = None; o.held = False                     # the button of this item: the same card
                else:
                    o.awaits = None; self._release(o, "sentence")
            if o is not None and o.held and not o.closing and word.end - o.words[-1].end > self.join:
                self._release(o, "silence")
            if self.card is None or self.card.closing:
                self.counter += 1
                c = Card(self.counter, word.end, self.source)
                self.card = c; self.cards.append(c); self.recent.append(c)
            c = self.card
            word.shown = t; c.words.append(word); c.held = False
            if c not in touched: touched.append(c)
            said = [w.text for w in c.words]
            c.button = menu_words.ENABLED and (menu_words.button(said) or menu_words.button_alone(said))
            if c.button and menu_words.star_open(said):
                self._await(c, "digit")
            elif c.button:
                c.closing = True; c.reason = "sentence"
            elif lt.SENTENCE.search(word.text):
                if self._in_menu(c): self._await(c, "button")
                else: c.closing = True; c.reason = "sentence"
            elif c.lang == "he":
                s = c.speech_seconds()
                if s >= SPLIT_MAX or s >= SPLIT_AT and lt.CLAUSE.search(word.text) and not self._menu_item(c):
                    c.closing = True; c.reason = "length" if s >= SPLIT_MAX else "clause"
        for c in touched:
            if not c.closed: self._publish(c)
        self.trace("append_words", {"count": len(ws), "he": ' '.join(w.text for w in ws),
                                    "lags": [round(max(0.0, t - w.end), 3) for w in ws]})

    def _punctuate(self, mark):
        c = self.card
        if c is None or c.closed or not c.words: return
        c.words[-1].text += mark
        if c.awaits == "digit" and not c.closing:
            c.awaits = None; self._release(c, "sentence")              # «הקישו כוכבית.»: the star alone
        elif lt.SENTENCE.search(mark) and not c.closing and not c.awaits:
            if self._in_menu(c): self._await(c, "button")
            else: c.closing = True; c.reason = "sentence"
        self._publish(c)

    def _in_menu(self, c):
        """A sentence of a menu that has not said its button yet: «…, לצורך הזמנת רופא לביקור בית.» and then «אנא הקישו 6»
        (*3555, 16.12: the number went to the next item's card, «Нажмите 6. Покупать страховку за рубежом…»)."""
        if not menu_words.ENABLED or c.lang != "he" or c.button: return False
        said = [w.text for w in c.words]
        # a number last is most likely its button heard as other words («ענק איש הוא 2.»): nothing to wait for
        if menu_words.has_press(said) or menu_words.number(said[-1]) or self.not_menu(c.hebrew_text()): return False
        before = [x for x in self.recent if x is not c][-MENU_RECENT:]
        return any(x.button for x in before)

    def _await(self, c, kind):
        """The card stays open for the next word: it goes on only when that word belongs to this button."""
        c.awaits = kind; c.held = True
        self.trace("append_awaits", {"card": c.id, "kind": kind})

    def _chunk(self, final, reason, pause):
        c = self.card
        if final and c is not None and not c.closing and c.awaits:
            c.awaits = None; c.closing = True; c.reason = "sentence"     # a pause: no button came
        if final and c is not None and not c.closing:
            long_ = c.speech_seconds() >= SPLIT_AT
            if pause and reason == "silence" and self.join > 0 and c.words and not long_:
                c.held = True
            else:
                c.closing = True; c.reason = reason or "pause"
        self._expire(); self._schedule()

    def _release(self, c, reason):
        c.held = False; c.closing = True; c.reason = reason

    def _expire(self):
        c = self.card
        if c is not None and c.awaits and not c.closing and c.words and self.now() - c.words[-1].end >= AWAIT:
            c.awaits = None; self._release(c, "sentence")
        if c is not None and c.held and not c.closing and c.words and self.now() - c.words[-1].end >= self.join + self.hold:
            self._release(c, "silence")

    def _estimate(self, n):
        per_word = max([.12] + [(s - .25) / max(1, k) for k, s in self.timings])
        return .25 + per_word * n

    def _due(self, c):
        ws = c.words; unc = ws[c.covered:]
        if not unc or not DRAFTS: return None
        if c.held:
            return None if self.now() - unc[0].shown < HOLD_MAX and self.waiting(c, len(ws)) else (len(ws), "pause")
        clause = next((i for i in range(len(unc) - 2, -1, -1) if lt.CLAUSE.search(unc[i].text)), None)
        t = self.now(); wait = t - unc[0].shown < HOLD_MAX
        if clause is not None:
            return None if wait and self.waiting(c, c.covered + clause + 1) else (c.covered + clause + 1, "clause")
        if t + self._estimate(len(unc)) + SAFETY >= unc[0].end + DEADLINE:
            alone = len(unc) == 1 and t - unc[0].shown >= QUIET
            upto = len(ws) - (0 if alone else 1)
            return None if wait and self.waiting(c, upto) else (upto, "deadline")
        return None

    def _next_draft(self):
        t = self.now()
        for c in list(self.cards):
            if c.closed: continue
            if c.closing:
                if c.closing_at is None: c.closing_at = t
                if self.waiting(c, len(c.words)) and t - c.closing_at < HOLD_MAX: return None
                return (c, -1, "close")
            d = self._due(c)
            if d is None: return None
            upto, why = d
            if upto <= c.covered or c.tried == (len(c.words), upto): return None
            return (c, upto, why)
        return None

    def _schedule(self):
        """Run the calls due now, drafts first, then the final passes of closed cards."""
        if self.running: return
        self.running = True
        try:
            for _ in range(64):
                job = self._next_draft()
                if job is None and self.finals: job = (self.finals.popleft(), -1, "final")
                if job is None: break
                c, upto, why = job
                try:
                    if why == "final": self._refine(c)
                    else: self._translate(c, upto, why)
                except Exception as e:   # a failed call must not stop the screen
                    self.trace("append_failed", {"error": type(e).__name__, "detail": str(e)[:200]})
                    if why == "final":
                        if c.final_state is None: c.final_state = "skipped"
                        self._publish(c)
                    elif why == "close" and not c.closed: self._close(c)
                    else: c.tried = (len(c.words), upto)
        finally:
            self.running = False

    def _publish(self, c):
        self.on_card(c)

    def _close(self, c):
        if c.closed: return
        c.closed = True
        if c in self.cards: self.cards.remove(c)
        if c is self.card: pass
        he = c.hebrew_text()
        if c.lang != "he": c.final_state = "foreign"
        elif c.whole_close and lt.speech(he):
            c.final_state = "same"
            self.trace("final_pass", {"card": c.id, "state": "same", "why": "whole_close", "seconds": 0.0})
        elif FINAL_PASS and lt.speech(he) and lt.has_words(he): self.finals.append(c)
        else: c.final_state = "skipped"
        self._publish(c)
        self.trace("card_closed", {"card": c.id, "reason": c.reason, "he": he, "ru": c.russian_text(),
                                   "start_audio_s": c.start, "end_audio_s": c.last_end()})

    def _context_for(self, c):
        return [(p[0], p[1]) for p in self.pairs if p[2] == c.source][-CONTEXT:] if CONTEXT else []

    def _split(self, c):
        c.out[-1] = c.out[-1] + c.end_mark
        hebrew = c.hebrew(c.base, c.covered)
        shown = ' '.join(c.out[c.base_out:])
        self.pairs.append((hebrew, shown, c.source, c.id))
        c.base = c.covered; c.base_out = len(c.out); c.end_mark = None

    def _translate(self, c, upto0, why):
        began = time.time(); close = why == "close"
        if c.end_mark is not None and c.out and c.covered > c.base: self._split(c)
        c.end_mark = None
        ws = list(c.words[c.base:])
        upto = len(c.words) if close else upto0
        text = c.hebrew(c.base)
        shown_forced = ' '.join(c.out[c.base_out:])
        context = self._context_for(c)
        whole = DRAFT_WHOLE
        forced = "" if whole else shown_forced
        mt = self.mt; result = None
        if text and lt.has_words(text):
            if close and c.reason != "sentence":
                # a pause is not a sentence end: the model must not finish the sentence for the speaker
                left = len(ws) - (c.covered - c.base)
                result = mt.generate(text, forced, context, close=False, max_new=None if whole else lt.new_words_cap(left),
                                     src=c.src, why="close-pause")
                if result.stop == "sentence" and lt.ended_early(result.words, left):
                    first = result.words
                    more = mt.generate(text, ' '.join([forced] + first).strip(), context, close=False,
                                       max_new=lt.new_words_cap(left), src=c.src, why="close-more")
                    result = type(result)(first + more.words, more.stop, more.end_mark)
            elif close:
                result = mt.generate(text, forced, context, close=True, src=c.src, why="close")
            else:
                result = mt.generate(text, forced, context, src=c.src, why=why, upto=upto - c.base)
            if close and not result.words and not c.out and context and lt.speech(text):
                result = mt.generate(text, forced, [], close=True, src=c.src, why="close-no-context")
        added = list(result.words) if result else []
        stop = result.stop if result else "empty"
        covered = []; replaced = None
        before = list(c.out[c.base_out:]) if whole and added and len(c.out) > c.base_out else None
        if before is not None:
            del c.out[c.base_out:]; replaced = ' '.join(before)
        # a mark the model puts first («?», «»», «.») belongs to the word before it
        while added and lt.PUNCTUATION_WORD.fullmatch(added[0]):
            mark = added.pop(0)
            if len(c.out) > (c.base_out if whole else 0): c.out[-1] += mark
        if not close and added and c.src == "he":
            hebrew_open = c.hebrew(c.base); shown_open = ' '.join(c.out[c.base_out:])
            if NUMBERS:
                cut = number_guard.unheard(hebrew_open, shown_open, added)
                if cut is not None: del added[cut:]; stop = "number"
            if WEEKDAYS:
                cut = weekday_guard.unheard(hebrew_open, shown_open, added)
                if cut is not None: del added[cut:]; stop = "day"
        new_text, days = self._weekdays(c, upto, c.draft_text(), ' '.join(added))
        added = [w for w in new_text.split() if w]
        if added and len(c.out) > (c.base_out if whole else 0) and lt.opening(c.out[-1]) and not lt.PUNCTUATION_WORD.fullmatch(added[0]):
            added[0] = c.out.pop() + added[0]
        if before is not None and not added:
            c.out.extend(before); replaced = None
        c.out.extend(added)
        t = self.now(); reach = upto
        early = stop == "sentence" and not close and lt.ended_early(added, reach - c.covered)
        if close or stop in ("sentence", "end", "repetition") and not early or added and stop == "frontier":
            if stop == "sentence" and not close: reach = self._with_its_number(c, reach, c.base + len(ws))
            covered = c.words[min(c.covered, reach):min(reach, len(c.words))]
            c.covered = reach; c.tried = None
            if stop == "sentence" and c.out and not lt.opening(c.out[-1]) and not (menu_words.ENABLED and menu_words.number_awaited(text)):
                c.end_mark = result.end_mark if result else None
        else:
            c.tried = (len(c.words), reach)
        lag_list = [round(max(0.0, t - w.end), 3) for w in covered]
        if added: self.lags.extend(lag_list)
        self.timings.append((max(1, len(covered)), time.time() - began))
        if added or close or replaced is not None: self._publish(c)
        if close:
            ended = result is not None and result.stop in ("end", "sentence") and stop in ("end", "sentence") and \
                not lt.ended_early(result.words, len(ws))
            c.whole_close = not FINAL_DIFFERS and whole and c.base == 0 and c.src == "he" and bool(c.out) and len(ws) == len(c.words) and \
                (c.reason == "sentence" and result is not None and result.stop == "end" and stop == "end" or
                 not DRAFTS and c.reason != "sentence" and ended)
            if stop == "cap" and c.out and not c.out[-1].endswith('…'): c.out[-1] += '…'
            c.out[:] = lt.balance_quotes(c.out)
            shown = ' '.join(c.out[min(c.base_out, len(c.out)):])
            if lt.says_something(shown) and stop != "cap":
                self.pairs.append((lt.as_ended(c.hebrew(c.base)), lt.as_ended(shown), c.source, c.id))
            frm = max(0, len(self.pairs) - CONTEXT)
            for i in range(frm, len(self.pairs)):
                he, ru, src, cid = self.pairs[i]
                self.pairs[i] = (he, ' '.join(lt.balance_quotes(ru.split(' '))), src, cid)
            del self.pairs[:-64]
            self._close(c)
        self.trace("append_chunk", {"card": c.id, "why": why, "stop": stop, "words": len(covered), "added": len(added),
                                    "seconds": round(time.time() - began, 3), "lags": lag_list, "he": text,
                                    "ru_added": ' '.join(added), "whole": whole, "ru_was": replaced})
        if days: self.trace("weekday_check", {"card": c.id, "issues": [str(d) for d in days]})

    def _with_its_number(self, c, upto, heard):
        def issues(end): return set(self._mismatches(c.hebrew(c.base, end), ' '.join(c.out[c.base_out:]), c.src))
        now = issues(upto)
        if any(i.startswith("extra ") for i in now):
            for end in range(upto + 1, min(upto + REACH, heard) + 1):
                then = issues(end)
                if then <= now and len(then) < len(now): return end
        return upto

    @staticmethod
    def _mismatches(hebrew, translation, src="he"):
        found = []
        if src != "he": return found
        if NUMBERS: found += [f"{i[0]} {i[1]}" for i in number_guard.check(hebrew, translation, "he", "ru")]
        if WEEKDAYS:
            _, days = weekday_guard.fix(hebrew, translation, len(translation) + 1)
            found += [f"{d.kind} {d.ru or d.he}" for d in days]
            found += [f"extra {r[1]}" for r in weekday_guard.relative_days(hebrew, translation)]
        return found

    def _refine(self, c):
        """The final pass of a closed card: its whole Hebrew translated at once."""
        if c.lang != "he": return
        began = time.time()
        text = c.hebrew(); shown = c.draft_text()
        pause = c.reason != "sentence" and not lt.SENTENCE.search(text)
        mt = self.mt

        def run(context):
            if not pause: return mt.generate(text, "", context, close=True, src=c.src, why="final", final=True)
            n = len(lt.words_of(text))
            r = mt.generate(text, "", context, close=False, max_new=lt.new_words_cap(n), src=c.src, why="final-pause", final=True)
            if r.stop == "sentence" and not lt.ended_early(r.words, n): return type(r)(r.words, "end", r.end_mark, r.tokens)
            return r
        result = run([])
        if result.stop == "cancel":
            c.final_tries += 1
            if c.final_tries < FINAL_TRIES: self.finals.appendleft(c)
            else: c.final_state = "skipped"; self._publish(c)
            return
        again = ' '.join(result.words)
        if WEEKDAYS and c.src == "he" and again: again = weekday_guard.fix(text, again)[0]
        if again: again = ' '.join(lt.balance_quotes(again.split(' ')))
        if pause and result.end_mark is not None and again and not lt.SENTENCE.search(again): again += result.end_mark
        before = self._mismatches(text, shown, c.src) if shown else []
        after = self._mismatches(text, again, c.src) if again else []
        if not again or not lt.says_something(again): why_not = "empty"
        elif result.stop != "end": why_not = "cut:" + result.stop
        elif lt.has_hebrew(again): why_not = "hebrew"
        elif shown and len(again.split(' ')) < .6 * len(shown.split(' ')): why_not = "short"
        elif not set(after) <= set(before): why_not = "mismatch"
        else: why_not = ""
        same = not why_not and lt.same_text(again, shown)
        c.final_state = "kept" if why_not else "same" if same else "replaced"
        if c.final_state == "replaced":
            c.refined = again
            at = next((i for i, p in enumerate(self.pairs) if p[3] == c.id), -1)
            if at >= 0:
                self.pairs = [p for p in self.pairs if p[3] != c.id]
                self.pairs.insert(min(at, len(self.pairs)), (lt.as_ended(text), lt.as_ended(again), c.source, c.id))
        self._publish(c)
        self.trace("final_pass", {"card": c.id, "state": c.final_state, "rejected": why_not or None, "stop": result.stop,
                                  "issues_draft": before, "issues_final": after, "he": text, "ru_draft": shown, "ru_final": again,
                                  "seconds": round(time.time() - began, 3)})

    def _weekdays(self, c, upto, shown, out):
        """The call's new words with a weekday the Hebrew does not name replaced; only the new words can change."""
        if not out or not WEEKDAYS or c.src != "he": return out, []
        source = ' '.join(w.text for w in c.words[:min(upto, len(c.words))])
        frozen = len(shown) + 1 if shown else 0
        fixed, issues = weekday_guard.fix(source, f"{shown} {out}" if shown else out, frozen)
        new = fixed[min(frozen, len(fixed)):] if shown else fixed
        new_hebrew = ' '.join(w.text for w in c.words[min(c.covered, upto, len(c.words)):min(upto, len(c.words))])
        return new, [i for i in issues if i.kind == "fixed" or i.kind == "extra" and i.ru in new or i.kind == "missing" and i.he in new_hebrew]

    # ---- the end of a session ----
    def finish(self, reason="stopped"):
        """Close every open card: the words heard so far get their last call, then the final passes."""
        if self.current is not None and self.current.text: self._show([self.current])
        self.current = None
        for c in self.cards:
            if not c.closing: c.closing = True; c.reason = c.reason or reason
        self._schedule()
        for c in list(self.cards):
            c.closing = True; c.reason = c.reason or "timeout"; self._close(c)
        self._schedule()
        for c in list(self.finals):
            c.final_state = "skipped"; self._publish(c)
        self.finals.clear()
