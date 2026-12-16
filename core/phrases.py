"""One client's speech as phrases: the recognizer stream, the pause, the append-only cards (append_live) and the events
for the client. Used by server.py for every session, and by replay.py to play a WAV through the same code offline.

The recognizer is the ivrit-ai zipformer (sherpa-onnx, beam 4) with the phone's endpoint rule: 0.8 s of trailing silence
after speech (LiveEngine of Hebrew Live 0.35.0). The model decodes in 1.28 s chunks, so its own endpoint comes late; on
a pause the energy detector (xl_worker.Pause) flushes the stream with 1.3 s of zeros and ends it at once, as the panel does.
"""
import bisect, os, time

import numpy as np

import append_live, clause_mt, foreign, live_text as lt, xl_worker

RATE = 16000
PAUSE_S = float(os.environ.get("TIRGUM_PAUSE", "0.8"))        # the phone's LiveSettings.pause
ME = "m"                                                        # LiveSettings.me: the owner, the one the call is translated to
BUF_S = 40                                                      # seconds of audio kept for the language check


def recognizer():
    """The Hebrew recognizer with the phone's endpoint rules (rule1 off, rule2 0.8 s after speech, rule3 30 s)."""
    return xl_worker.he_recognizer(rule1_min_trailing_silence=1000.0, rule2_min_trailing_silence=PAUSE_S,
                                   rule3_min_utterance_length=30.0)


class Phrases:
    """`emit(event)` gets the client's JSON events; `note(**fields)` writes the session log. `rec`: the shared recognizer,
    `asr_lock` guards it; `translator`: the shared clause_mt.Translator. `wall()` is the clock events are stamped with."""

    def __init__(self, rec, asr_lock, translator, emit, note, mode="call", wall=time.time, foreign=None):
        self.rec, self.asr_lock, self.emit, self.note, self.wall = rec, asr_lock, emit, note, wall
        self.translator = translator; self.foreign = foreign          # foreign.Check, or None
        self.buf = np.zeros(0, np.float32); self.buf_start = 0.0      # the last BUF_S seconds of audio, for the language check
        self.mode = mode
        self.stream = rec.create_stream(); self.stream_start = 0.0
        self.pz = xl_worker.Pause(); self.pz_floor_set = False
        self.samples = 0; self.arrivals = []; self.arrival_t = []     # audio seconds at each chunk's end -> when it came
        self.voiced = []                                              # each chunk loud enough to be speech (xl_worker.Pause)
        self.clock = None
        self.other = None                                             # the other side's gender as heard, or as the client set it
        self.other_pinned = False                                     # set by the client (the 👩/👨 button): the Hebrew guess keeps off
        self.mt = clause_mt.ClauseMt(translator, trace=lambda d: self._trace(d.get("ev", "mt"), d),
                                     genders=self._genders, on_speaker=self._speaker, speaker_pinned=self._pinned)
        # join 0: a pause closes the card at once. The phone holds a card open for a word within 0.5 s of its last one
        # (PAUSE_JOIN) for up to 3 s; after a pause of 0.8 s such a word cannot come, and in the replays of 16.12 (6
        # recordings, 78 cards) a held card never went on: holding only delayed 16 finals by 3 s.
        self.live = append_live.AppendLive(self.mt, self._on_card, self.audio_now, trace=self._trace, on_partial=self._on_partial,
                                           join=0.0)
        self.last_partial = None; self.last_cards = {}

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
        if self.other is None and not self.other_pinned: self.other = g

    def _pinned(self):
        return self.other_pinned and self.mode == "call"

    def set_other(self, g, why="client"):
        """The other side's gender from the client: "m" or "f" pins it for the next translations (the Hebrew guess no longer
        changes it), None goes back to the guess. Cards already translated stay as they are."""
        g = g if g in ("m", "f") else None
        was = self.other
        self.other, self.other_pinned = g, g is not None
        self.note(t="other_gender", other=g, was=was, why=why)

    # ---- audio ----
    def audio(self, y):
        """16 kHz float32 mono: recognize, run the cards. Events go out through `emit`."""
        rec = self.rec
        self.samples += len(y)
        audio_s = self.samples / RATE
        if self.foreign is not None:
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
        if self.pz.spoke and self.pz.sil >= PAUSE_S and not endpoint:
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

    def finish(self):
        with self.asr_lock:
            self.stream.input_finished()
            while self.rec.is_ready(self.stream): self.rec.decode_stream(self.stream)
            r = self.rec.get_result_all(self.stream)
        self.live.collect(list(r.tokens), list(r.timestamps), self.stream_start, True, final=True, reason="stopped")
        self.live.finish("stopped")

    def _languages(self, c, he, ru):
        """The phrase's Russian with what was said in Russian or English (foreign.py), and those pieces."""
        f = self.foreign
        if f is None or c.lang != "he" or not f.suspect(he): return ru, []
        a = max(self.buf_start, c.start - append_live.FIRST_WORD - .3); b = c.last_end() + .3
        audio = self.buf[int((a - self.buf_start) * RATE):int((b - self.buf_start) * RATE)]
        if len(audio) < RATE // 2: return ru, []
        t0 = time.time()
        try: found = f.heard(audio, a)
        except Exception as e:
            self.note(t="err", msg=f"language check: {e}"); return ru, []
        if not found: return ru, []
        lines = []
        for lang, text, s0, s1 in found:
            lines.append({"lang": lang, "text": text, "ru": text if lang == "ru" else self.translator.translate_text(text, "en", "ru"),
                          "audio_s": [round(s0, 2), round(s1, 2)]})
        share = sum(l["audio_s"][1] - l["audio_s"][0] for l in lines) / max(1.0, b - a)
        score = f.lexicon.hebrew(he)
        whole = share >= foreign.CARD_SHARE
        if whole:
            c.lang = max({l["lang"] for l in lines}, key=lambda g: sum(x["audio_s"][1] - x["audio_s"][0] for x in lines if x["lang"] == g))
            out = ' '.join(l["ru"] for l in lines)
        else:
            said = {"ru": "по-русски", "en": "по-английски"}
            out = ru + ' ' + ' '.join(f"({said[l['lang']]}: {l['text']}" + (f" → {l['ru']})" if l["lang"] == "en" else ")") for l in lines)
        self.note(t="language", card=c.id, he=he, hebrew_score=round(score, 2), share=round(share, 2), whole=whole,
                  lines=lines, ru_hebrew=ru, ms=round((time.time() - t0) * 1000))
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

    def _on_card(self, c):
        he = c.hebrew_text(); ru = c.russian_text()
        state = (he, ru, c.closed, c.final_state)
        if self.last_cards.get(c.id) != state:
            self.last_cards[c.id] = state
            self.emit({"t": "card", "id": c.id, "he": he, "ru": ru, "closed": c.closed, "final": c.settled,
                       "reason": c.reason, "state": c.final_state})
        if c.settled and not c.sent_final:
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
                self.note(**ev); self.emit(ev)
        self._send_partial()
