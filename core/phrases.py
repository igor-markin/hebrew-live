"""One client's speech as phrases: the recognizer stream, the pause, the append-only cards (append_live) and the events
for the client. Used by server.py for every session, and by replay.py to play a WAV through the same code offline.

The recognizer is the ivrit-ai zipformer (sherpa-onnx, beam 4) with the phone's endpoint rule: 0.8 s of trailing silence
after speech (LiveEngine of Hebrew Live 0.35.0). The model decodes in 1.28 s chunks, so its own endpoint comes late; on
a pause the energy detector (xl_worker.Pause) flushes the stream with 1.3 s of zeros and ends it at once, as the panel does.
"""
import bisect, os, time

import numpy as np

import regex as re
import translator_text as tt
import append_live, clause_mt, final_asr, foreign, live_text as lt, menu_words, voice_pitch, weekday_guard, xl_worker

RATE = 16000
PAUSE_S = float(os.environ.get("TIRGUM_PAUSE", "0.8"))        # the phone's LiveSettings.pause
FINAL_MT_WAIT = 3.0                 # s: past this a settled card keeps Bergamot's text and its `final` goes out
ME = "m"                                                        # LiveSettings.me: the owner, the one the call is translated to
# Whisper's audio for a card (_span_audio), tried on replays of 16.12: it starts no earlier than SPAN_AFTER_PREV from the
# previous card's last word (a little before it: a word's time is when the recognizer wrote it, about its end), and ends
# SPAN_CUT after its own last word when speech went on (a card cut at a clause or by length), and no later than SPAN_NEXT
# after the next card's first word began. Wider spans let Whisper hear the neighbours' words twice.
SPAN_AFTER_PREV = -.15
SPAN_CUT = .1
SPAN_NEXT = .2
BUF_S = 40                                                      # seconds of audio kept for the language check and Whisper


def recognizer():
    """The Hebrew recognizer with the phone's endpoint rules (rule1 off, rule2 0.8 s after speech, rule3 30 s)."""
    return xl_worker.he_recognizer(rule1_min_trailing_silence=1000.0, rule2_min_trailing_silence=PAUSE_S,
                                   rule3_min_utterance_length=30.0)



def covered(pieces):
    """Seconds that foreign.Check pieces (lang, text, start, end) cover."""
    return sum(p[3] - p[2] for p in pieces)

class Phrases:
    """`emit(event)` gets the client's JSON events; `note(**fields)` writes the session log. `rec`: the shared recognizer,
    `asr_lock` guards it; `translator`: the shared clause_mt.Translator. `wall()` is the clock events are stamped with."""

    def __init__(self, rec, asr_lock, translator, emit, note, mode="call", wall=time.time, foreign=None, final=None):
        self.rec, self.asr_lock, self.emit, self.note, self.wall = rec, asr_lock, emit, note, wall
        self.translator = translator; self.foreign = foreign          # foreign.Check, or None
        self.final = final                                            # final_asr.FinalAsr (Whisper's final pass), or None
        self.card_ends = {}                                           # closed card id -> its last word's end (audio s)
        self.card_texts = {}                                          # settled card id -> its Hebrew as shown
        self.buf = np.zeros(0, np.float32); self.buf_start = 0.0      # the last BUF_S seconds of audio, for the language check
        self.mode = mode
        self.stream = rec.create_stream(); self.stream_start = 0.0
        self.pz = xl_worker.Pause(); self.pz_floor_set = False
        self.pause = PAUSE_S                                          # the sound lab may change it for this session
        self.samples = 0; self.arrivals = []; self.arrival_t = []     # audio seconds at each chunk's end -> when it came
        self.voiced = []                                              # each chunk loud enough to be speech (xl_worker.Pause)
        self.clock = None
        self.other = None                                             # the other side's gender as heard, or as the client set it
        self.pinned = False                                           # the client set it: no guess changes it
        self.doubt = None                                             # a different gender heard once by the voice, not yet taken
        self.mt = clause_mt.ClauseMt(translator, trace=lambda d: self._trace(d.get("ev", "mt"), d),
                                     genders=self._genders, on_speaker=self._speaker)
        # a pause holds a card without its full stop for the sentence's next word (append_live.SERVER_JOIN, 17.12: the
        # phrases of a lecture came out torn at every pause of 0.8 s; join 0 had closed them at once)
        self.live = append_live.AppendLive(self.mt, self._on_card, self.audio_now, trace=self._trace, on_partial=self._on_partial,
                                           join=append_live.SERVER_JOIN, hold=append_live.SERVER_HOLD)
        if foreign is not None: self.live.not_menu = foreign.not_menu
        self.last_partial = None; self.last_cards = {}
        self.pending_mt = {}                                          # card id -> (card, Hebrew, the final translation's Future, when sent)

    # ---- clocks ----
    def audio_now(self):
        """Seconds of audio by now: the audio heard, plus the time since the last chunk came."""
        return self.wall() - self.clock if self.clock is not None else 0.0

    def wall_at(self, audio_s):
        """When the chunk holding this second of audio came in."""
        i = bisect.bisect_left(self.arrivals, audio_s)
        if i >= len(self.arrivals): return self.arrival_t[-1] if self.arrival_t else self.wall()
        return self.arrival_t[i]

    def voiced_seconds(self, a, b):
        """Seconds of speech-loud audio between a and b (audio seconds)."""
        i = bisect.bisect_left(self.arrivals, a); n = 0.0
        while i < len(self.arrivals) and self.arrivals[i] - .1 <= b:
            if self.voiced[i]: n += .1
            i += 1
        return n

    # ---- genders (ClauseMt) ----
    def _genders(self):
        return (self.other, ME, True) if self.mode == "call" else (None, None, False)

    def _speaker(self, g):
        """The Hebrew showed the speaker's gender («אני מתקשרת»): taken at once unless the client pinned one."""
        if not self.pinned and g in ("m", "f") and g != self.other: self._guess(g, "text")

    def _voice(self, c):
        """The pitch of the closed card's voice (voice_pitch): the first guess is taken at once, a change only when two
        cards in a row say so (one odd card, a cough or a child, does not switch the call)."""
        if self.mode != "call" or self.pinned or c.lang != "he": return
        g, hz = voice_pitch.gender(self._span_audio(c)[2])
        self._trace("pitch", {"card": c.id, "hz": None if hz is None else round(hz), "gender": g})
        if g is None: return
        if g == self.other: self.doubt = None; return
        if self.other is None or self.doubt == g: self._guess(g, "voice", hz)
        else: self.doubt = g

    def _guess(self, g, why, hz=None):
        was = self.other
        self.other = g; self.doubt = None
        self.note(t="other_gender", other=g, was=was, why=why, **({"hz": round(hz)} if hz else {}))
        self.emit({"t": "gender", "other": g, "auto": True, "why": why})

    def set_timing(self, pause=None, join=None):
        """The sound lab: the pause that ends a phrase and the gap a card waits for its next word, for this session only."""
        if pause is not None: self.pause = min(3.0, max(0.2, float(pause)))
        if join is not None: self.live.join = min(4.0, max(0.0, float(join)))
        self.note(t="timing", pause=self.pause, join=self.live.join)
        return self.pause, self.live.join

    def set_other(self, g, why="client"):
        """The other side's gender from the client (the 👩/👨 button): "m" or "f" pins it for the next translations (the
        Hebrew guess sets it only while it is None), None goes back to the guess. Cards already translated stay as they are."""
        g = g if g in ("m", "f") else None
        was = self.other
        self.pinned = g is not None
        self.other = g if g is not None else was     # back to auto: the last guess goes on until the voice says otherwise
        self.doubt = None
        self.note(t="other_gender", other=g, was=was, why=why)

    # ---- audio ----
    def audio(self, y):
        """16 kHz float32 mono: recognize, run the cards. Events go out through `emit`."""
        rec = self.rec
        self.samples += len(y)
        audio_s = self.samples / RATE
        if self.foreign is not None or self.final is not None:
            self.buf = np.concatenate([self.buf, y])
            if len(self.buf) > BUF_S * RATE * 1.5:
                cut = len(self.buf) - BUF_S * RATE; self.buf = self.buf[cut:]; self.buf_start += cut / RATE
        self.clock = self.wall() - audio_s
        self.arrivals.append(audio_s); self.arrival_t.append(self.wall())
        self.voiced.append(self.pz.step(y, self.wall()))
        with self.asr_lock:
            self.stream.accept_waveform(RATE, y)
            decoded = False
            while rec.is_ready(self.stream): rec.decode_stream(self.stream); decoded = True
            r = rec.get_result_all(self.stream)
            endpoint = rec.is_endpoint(self.stream)
        if self.pz.spoke and self.pz.sil >= self.pause and not endpoint:
            # a pause: the 1.28 s chunk the model still holds is decoded now, and the stream ends here
            with self.asr_lock:
                self.stream.accept_waveform(RATE, np.zeros(int(1.3 * RATE), np.float32))
                while rec.is_ready(self.stream): rec.decode_stream(self.stream)
                r = rec.get_result_all(self.stream)
            endpoint = True
        if endpoint:
            self.live.collect(list(r.tokens), list(r.timestamps), self.stream_start, True, final=True, reason="silence", pause=True)
            with self.asr_lock: self.stream = rec.create_stream()
            self.stream_start = audio_s; self.live.stream_reset(); self.pz.spoke = False; self.pz.voiced_s = 0.0
        else:
            self.live.collect(list(r.tokens), list(r.timestamps), self.stream_start, decoded)
        self.live.tick()
        self._poll_mt()

    def finish(self):
        with self.asr_lock:
            self.stream.input_finished()
            while self.rec.is_ready(self.stream): self.rec.decode_stream(self.stream)
            r = self.rec.get_result_all(self.stream)
        self.live.collect(list(r.tokens), list(r.timestamps), self.stream_start, True, final=True, reason="stopped")
        self.live.finish("stopped")
        self._poll_mt(wait=True)

    def _languages(self, c, he, ru):
        """The phrase's Russian with what was said in Russian or English (foreign.py), and those pieces."""
        f = self.foreign
        if f is None or c.lang != "he" or not f.suspect(he): return ru, []
        # a menu's «אנא הקישו שמונה» is Hebrew, whatever Whisper hears in it (17.12 17:27: «Analk is us money»)
        if append_live.PRESS_HE.search(he) and re.search(r"\d|כוכבית|סולמית", tt.hebrew(he)) and f.lexicon.hebrew(he) >= foreign.MENU_HEBREW:
            return ru, []
        # mostly Hebrew words, or a single word: the phrase is Hebrew, whatever Whisper hears in it. Every call recorded so
        # far (17.12): the real other-language phrases scored 0.5 or less with 3+ words («English Press 4», the Russian
        # menu); the false ones 0.6 or more, or one word («רגע,» → «I got you», «ניב יצחקי, בבקשה» → «Nibitzaki me la
        # casa», «ניר?» → «What about near?»)
        # (18:51: «בתוך לינקדאין», 0.5 and two words, → «Да, верх, связанный с.»: fewer than three words stay Hebrew too)
        if f.lexicon.hebrew(he) >= foreign.MENU_HEBREW or len(he.split()) < 3: return ru, []
        a = max(self.buf_start, c.start - append_live.FIRST_WORD - .3); b = c.last_end() + .3
        audio = self.buf[int((a - self.buf_start) * RATE):int((b - self.buf_start) * RATE)]
        if len(audio) < RATE // 2: return ru, []
        t0 = time.time()
        try: found = f.heard(audio, a)
        except Exception as e:
            self.note(t="err", msg=f"language check: {e}"); return ru, []
        alien = foreign.not_hebrew(f.lexicon, he)
        if alien and covered(found) < foreign.CARD_SHARE * (b - a):
            try:
                again = f.heard_between_pauses(audio, a)
                if covered(again) > covered(found): found = again
            except Exception as e:
                self.note(t="err", msg=f"language check by pauses: {e}")
        if not found:
            if not alien: return ru, []
            self.note(t="language", card=c.id, he=he, hebrew_score=round(f.lexicon.hebrew(he), 2), share=0.0, whole=True,
                      not_hebrew=True, lines=[], ru_hebrew=ru, ms=round((time.time() - t0) * 1000))
            return foreign.OTHER, []
        lines = []
        for lang, text, s0, s1 in found:
            lines.append({"lang": lang, "text": text, "ru": text if lang == "ru" else self.translator.translate_text(text, "en", "ru"),
                          "audio_s": [round(s0, 2), round(s1, 2)]})
        share = sum(l["audio_s"][1] - l["audio_s"][0] for l in lines) / max(1.0, b - a)
        score = f.lexicon.hebrew(he)
        whole = share >= foreign.CARD_SHARE or alien
        if whole:
            c.lang = max({l["lang"] for l in lines}, key=lambda g: sum(x["audio_s"][1] - x["audio_s"][0] for x in lines if x["lang"] == g))
        out = foreign.shown(ru, lines, share, alien)
        self.note(t="language", card=c.id, he=he, hebrew_score=round(score, 2), share=round(share, 2), whole=whole,
                  not_hebrew=alien, lines=lines, ru_hebrew=ru, ms=round((time.time() - t0) * 1000))
        return out.strip(), lines

    # ---- events ----
    def _trace(self, ev, d):
        if ev in ("append_words", "mt"): return
        self.note(t=ev, **{k: v for k, v in d.items() if k != "ev"})

    def _send_partial(self):
        c = self.live.card
        he = self.live.open_words()
        ru = c.russian_text() if c is not None and not c.closed and he else ""
        p = (he, ru)
        if p != self.last_partial:
            self.last_partial = p; self.emit({"t": "partial", "he": he, "ru": ru})

    def _on_partial(self, _text):
        self._send_partial()

    def _span_audio(self, c):
        """The card's audio for Whisper: as the language check takes it (from 0.3 s before its first word to 0.3 s after
        its last), but not into the words of the card before it, nor of the next one when speech went on (a card cut at a
        clause or by length): Whisper would hear them twice."""
        before = [e for i, e in self.card_ends.items() if i < c.id]
        a = max(self.buf_start, c.start - append_live.FIRST_WORD - .3, max(before) + SPAN_AFTER_PREV if before else 0.0)
        b = c.last_end() + (SPAN_CUT if c.reason in ("clause", "length") else .3)
        nxt = self.live.card
        if nxt is not None and nxt is not c and nxt.words: b = min(b, max(c.last_end(), nxt.start - append_live.FIRST_WORD + SPAN_NEXT))
        return a, b, self.buf[int((a - self.buf_start) * RATE):int((b - self.buf_start) * RATE)]

    def _hear_again(self, c):
        """Whisper's final pass (final_asr.py): the closed card's audio heard again; its text and a new translation replace
        the zipformer's when there was enough speech and the two hearings are close. Every try is logged (final_asr)."""
        c.heard = None
        he = c.hebrew_text()
        if c.lang != "he" or not lt.has_words(he): return
        f = self.final; a, b, audio = self._span_audio(c)
        voiced = self.voiced_seconds(a, b)
        log = dict(t="final_asr", card=c.id, he_zipformer=he, voiced_s=round(voiced, 2), audio_s=[round(a, 2), round(b, 2)])
        if voiced < f.min_speech or len(audio) < RATE // 4:
            self.note(**log, used=False, rejected="short"); return
        try: r = f.hear(audio, he, call=self.mode == "call")
        except Exception as e:
            self.note(**log, used=False, rejected="error", err=str(e)[:200]); return
        heard = r["text"]
        if r.get("words"):          # not the neighbours' words that the audio margin let in
            prev = max((i for i in self.card_ends if i < c.id), default=None)
            own_start = self.card_ends[prev] - a if prev is not None else -1e9
            later = [x for x in list(self.live.recent) + [self.live.card] if x is not None and x.id > c.id and x.words]
            nxt = min(later, key=lambda x: x.id).hebrew_text() if later else ""
            heard, dropped = final_asr.trim(r["words"], own_start, c.last_end() - a,
                                            self.card_texts.get(prev, "") if prev is not None else "", nxt, he)
            if dropped: log.update(he_whisper_all=r["text"], dropped=dropped)
        log.update(he_whisper=heard, ms=r.get("wall_ms"), wait_ms=r.get("wait_ms"), enc_ms=r.get("enc_ms"), dec_ms=r.get("dec_ms"),
                   draft_tokens=[r.get("accepted"), r.get("tokens")])
        ok, why, d = final_asr.decide(he, heard, f.max_cer)
        log["cer"] = None if d is None else round(d, 3)
        if ok and final_asr.norm(heard) == final_asr.norm(he): ok, why = False, "same"
        if ok and menu_words.ENABLED and menu_words.presses(heard) < menu_words.presses(he):
            ok, why = False, "menu"     # Whisper lost a «press» that the draft had (phone menu, 16.12)
        ru = ""
        if ok:
            ru = self._translate_heard(c, heard)
            if not ru: ok, why = False, "mt"
        self.note(**log, used=ok, rejected=why or None, ru_zipformer=c.russian_text(), ru_whisper=ru or None)
        if ok: c.heard = heard; c.refined = ru

    def _translate_heard(self, c, text):
        """The whole phrase as Whisper heard it, translated as the final pass translates a card (append_live._refine)."""
        text = lt.heard_fix(lt.greeting_comma(text))
        if menu_words.ENABLED: text = menu_words.fix(text)                # Whisper mishears «אנא הקישו» too (16.12)
        pause = not lt.SENTENCE.search(text)
        if pause:
            n = len(lt.words_of(text))
            r = self.mt.generate(text, "", [], close=False, max_new=lt.new_words_cap(n), why="final-asr", final=True)
        else:
            r = self.mt.generate(text, "", [], close=True, why="final-asr", final=True)
        if r.stop not in ("end", "sentence", "frontier") or not r.words: return ""
        out = ' '.join(r.words)
        if append_live.WEEKDAYS: out = weekday_guard.fix(text, out)[0]
        out = ' '.join(lt.balance_quotes(out.split(' ')))
        if pause and r.end_mark is not None and not lt.SENTENCE.search(out): out += r.end_mark
        if not lt.says_something(out) or lt.has_hebrew(out): return ""
        return out

    # ---- the final translation (final_mt.py: Hy-MT3 or Gemma 4 E4B), in the background ----
    def _poll_mt(self, wait=False):
        """Settled cards whose final translation came (or is late): the better text replaces Bergamot's, then the card's
        `final` goes out. The session never waits for it (MiLMMT before it took 0.57 s a phrase, 0.89 s p90, and held the audio up
        to 3 s when it ran in line, 17.12); after FINAL_MT_WAIT the card keeps Bergamot's text."""
        for cid, (c, he, fut, t0) in list(self.pending_mt.items()):
            late = self.wall() - t0
            if not fut.done():
                if wait:
                    try: fut.result(timeout=max(0.0, FINAL_MT_WAIT - late))
                    except Exception: pass
                elif late < FINAL_MT_WAIT: continue
            del self.pending_mt[cid]
            self._take_mt(c, he, fut if fut.done() else None, late)
            self._on_card(c)

    def _take_mt(self, c, he, fut, late):
        old = c.russian_text(); log = dict(t="final_mt", card=c.id, he=he, ru_bergamot=old, late_s=round(late, 2))
        try: res = fut.result() if fut is not None else {"ru": None, "why": "late"}
        except Exception as e: res = {"ru": None, "why": "error", "err": str(e)[:200]}
        log.update({k: v for k, v in res.items() if k not in ("ru", "why")})
        new = res.get("ru"); why = res.get("why")
        if new:
            new = ' '.join(self.mt.polish(he, lt.words_of(new)))
            if append_live.WEEKDAYS: new = weekday_guard.fix(he, new)[0]
            new = ' '.join(lt.balance_quotes(new.split(' ')))
            if old and not lt.SENTENCE.search(old) and new.endswith('.') and not lt.SENTENCE.search(he.rstrip()):
                new = new[:-1]                       # a phrase cut at a pause: no full stop of its own, as Bergamot's
            if not lt.says_something(new) or lt.has_hebrew(new): why = "empty"
            # a phrase of one or two words: Bergamot's «Подожди, подожди» is no longer than MiLMMT's «Подождите,» (17.12 18:32, the final translator then)
            elif old and len(he.split()) >= 3 and len(new.split()) < .6 * len(old.split()): why = "short"
            elif not set(append_live.AppendLive._mismatches(he, new)) <= set(append_live.AppendLive._mismatches(he, old)): why = "mismatch"
            elif lt.same_text(new, old): why = "same"
        used = bool(new) and not why
        if used: c.refined = new
        self.note(**log, ru_final=new or None, used=used, why=why)

    def _on_card(self, c):
        if c.closed and c.id not in self.card_ends:
            self.card_ends[c.id] = c.last_end()
            if len(self.card_ends) > 8: self.card_ends.pop(min(self.card_ends))
        if c.settled and not c.sent_final and not hasattr(c, "pitch"):
            c.pitch = True; self._voice(c)            # before the final translation: it follows the gender heard
        if self.final is not None and c.settled and not c.sent_final and not hasattr(c, "heard"):
            self._hear_again(c)                       # before the card's last `card` and its `final`: they carry this text
        he = getattr(c, "heard", None) or c.hebrew_text(); ru = c.russian_text()
        if c.settled:
            self.card_texts[c.id] = he
            if len(self.card_texts) > 8: self.card_texts.pop(min(self.card_texts))
        state = (he, ru, c.closed, c.final_state)
        if self.last_cards.get(c.id) != state:
            self.last_cards[c.id] = state
            ev = {"t": "card", "id": c.id, "he": he, "ru": ru, "closed": c.closed, "final": c.settled,
                  "reason": c.reason, "state": c.final_state}
            if c.closed: ev["lag"] = round(self.wall() - self.wall_at(c.last_end()), 2)   # since its last word reached the Mac
            if getattr(c, "heard", None): ev["asr"] = "whisper"
            self.emit(ev)
        if c.settled and not c.sent_final and not hasattr(c, "mt_sent") and c.lang == "he" and lt.has_words(he):
            c.mt_sent = True
            fut = self.translator.final_submit(he) if self.translator is not None else None
            if fut is not None: self.pending_mt[c.id] = (c, he, fut, self.wall())
        if c.settled and not c.sent_final and c.id not in self.pending_mt:
            c.sent_final = True; self.last_cards.pop(c.id, None)
            span = (c.start - append_live.FIRST_WORD - .3, c.last_end() + .3)
            if lt.has_words(he) and self.voiced_seconds(*span) < xl_worker.MIN_SPEECH_S:
                # «תודה רבה» from a quiet line: the recognizer's words where the line had no speech (as the panel drops them)
                self.note(t="noise", id=c.id, he=he, ru=ru, voiced_s=round(self.voiced_seconds(*span), 2))
            elif lt.has_words(he):
                ru, lines = self._languages(c, he, ru)
                ev = {"t": "final", "id": c.id, "he": he, "ru": ru, "t_voice_end": self.wall_at(c.last_end()), "t_ru": self.wall(),
                      "reason": c.reason, "state": c.final_state, "audio_s": [round(c.start - append_live.FIRST_WORD, 2), round(c.last_end(), 2)]}
                if lines: ev["foreign"] = lines
                if getattr(c, "heard", None): ev["asr"] = "whisper"; ev["he_draft"] = c.hebrew_text()   # zipformer's, for the sound lab
                self.note(**ev); self.emit(ev)
        self._send_partial()
