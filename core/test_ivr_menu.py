"""Menu buttons and phrases that are not Hebrew. Synthetic text only (generic menu phrasing), no recorded speech.

  ./venv/bin/python -m unittest test_ivr_menu
"""
import unittest

import numpy as np

import append_live, foreign, menu_words
from clause_mt import Result


class EchoMt:
    """A translator that gives the Hebrew back: the tests look at where cards are cut, not at the Russian."""
    def generate(self, text, forced, pairs=(), close=False, max_new=None, why="", upto=None, src="he", final=False):
        return Result(text.split(), "end")


class Stream:
    """Words into AppendLive as the recognizer gives them: one token a word, 0.4 s apart, one decode a word."""

    def __init__(self):
        self.t = 0.0; self.tokens = []; self.times = []
        self.live = append_live.AppendLive(EchoMt(), lambda c: None, lambda: self.t, join=append_live.SERVER_JOIN, hold=append_live.SERVER_HOLD)

    def say(self, text, gap=0.4):
        for w in text.split(' '):
            self.t += gap
            self.tokens.append('▁' + w); self.times.append(self.t)
            self.live.collect(list(self.tokens), list(self.times), 0.0, True)
            self.live.tick()
        return self

    def pause(self, s=1.0):
        self.t += s
        self.live.collect(list(self.tokens), list(self.times), 0.0, True, final=True, reason="silence", pause=True)
        self.live.stream_reset(); self.tokens = []; self.times = []
        self.live.tick()
        return self

    def cards(self):
        self.live.finish()
        return [c.hebrew_text() for c in sorted({c.id: c for c in self.live.recent}.values(), key=lambda c: c.id)]



class LecturePauses(unittest.TestCase):
    """17.12: a lecture pauses inside its sentences; the card goes on, unless the pause is long or the sentence ended."""
    def test_short_pause_inside_a_sentence_goes_on(self):
        cards = Stream().say("זאת אומרת היא").pause(1.0).say("סרקה את כל המגייסים.").cards()
        self.assertEqual(cards, ["זאת אומרת היא סרקה את כל המגייסים."])

    def test_long_pause_closes(self):
        s = Stream().say("זאת אומרת היא").pause(3.0)
        s.live.tick()
        self.assertEqual((s.live.recent[0].closed, s.live.recent[0].reason), (True, "silence"))

    def test_full_stop_then_pause_closes(self):
        cards = Stream().say("אז זאת שיטת נטע.").pause(1.0).say("ממש לפני שלושה חודשים").cards()
        self.assertEqual(cards, ["אז זאת שיטת נטע.", "ממש לפני שלושה חודשים"])


class MenuCards(unittest.TestCase):
    def test_button_after_a_full_stop_closes_its_item(self):
        cards = Stream().say("לשירות לקוחות, אנא הקישו 1, לביקור רופא בבית. אנא הקישו 6, לרכישת ביטוח נסיעות, אנא הקישו 7.").cards()
        self.assertEqual(cards, ["לשירות לקוחות, אנא הקישו 1,", "לביקור רופא בבית. אנא הקישו 6,",
                                 "לרכישת ביטוח נסיעות, אנא הקישו 7."])

    def test_heard_please_goes_with_the_item(self):
        cards = Stream().say("למוקד המידע, אנא הקישו 2. לייעוץ רפואי ומרשמים. מאנה הקיש ארבעה, להזמנת תרופות, אנא הקישו 5.").cards()
        self.assertEqual(cards[1], "לייעוץ רפואי ומרשמים. מאנה הקיש ארבעה,")

    def test_item_without_its_button_is_not_held_by_the_next_item(self):
        cards = Stream().say("למוקד המידע, אנא הקישו 2. לייעוץ רפואי ומרשמים. להזמנת תרופות, אנא הקישו 5.").cards()
        self.assertEqual(cards, ["למוקד המידע, אנא הקישו 2.", "לייעוץ רפואי ומרשמים.", "להזמנת תרופות, אנא הקישו 5."])

    def test_full_stop_outside_a_menu_closes_at_once(self):
        s = Stream().say("שלום רב. אנא")
        self.assertTrue(s.live.recent[0].closed)

    def test_a_pause_closes_a_waiting_item(self):
        s = Stream().say("למוקד המידע, אנא הקישו 2. לייעוץ רפואי.").pause()
        c = s.live.recent[-1]
        self.assertEqual((c.hebrew_text(), c.closed, c.reason), ("לייעוץ רפואי.", True, "sentence"))

    def test_button_alone_never_opens_the_next_item(self):
        cards = Stream().say("שלום רב. אנא הקישו 6, לרכישת ביטוח נסיעות, אנא הקישו 7.").cards()
        self.assertEqual(cards, ["שלום רב.", "אנא הקישו 6,", "לרכישת ביטוח נסיעות, אנא הקישו 7."])

    def test_star_and_its_digit_are_one_button(self):
        cards = Stream().say("להצטרפות לשירות, אנא הקישו כוכבית אחת. למוקד המידע, אנא הקישו 2.").cards()
        self.assertEqual(cards, ["להצטרפות לשירות, אנא הקישו כוכבית אחת.", "למוקד המידע, אנא הקישו 2."])

    def test_star_with_a_mark_ends_the_button(self):
        cards = Stream().say("לחזרה לתפריט, הקישו כוכבית, למוקד המידע, אנא הקישו 2.").cards()
        self.assertEqual(cards, ["לחזרה לתפריט, הקישו כוכבית,", "למוקד המידע, אנא הקישו 2."])

    def test_star_then_other_words(self):
        cards = Stream().say("לחזרה לתפריט, הקישו כוכבית למוקד המידע, אנא הקישו 2.").cards()
        self.assertEqual(cards, ["לחזרה לתפריט, הקישו כוכבית", "למוקד המידע, אנא הקישו 2."])


class MenuWords(unittest.TestCase):
    def test_digit_after_star(self):
        self.assertEqual(menu_words.fix("אנא הקישו כוכבית אחת."), "אנא הקישו כוכבית 1.")
        self.assertTrue(menu_words.button("להצטרפות, אנא הקישו כוכבית אחת".split()))
        self.assertTrue(menu_words.star_open("להצטרפות, אנא הקישו כוכבית".split()))
        self.assertFalse(menu_words.star_open("להצטרפות, אנא הקישו כוכבית,".split()))

    def test_button_alone(self):
        self.assertTrue(menu_words.button_alone("אנא הקישו 6,".split()))
        self.assertTrue(menu_words.button_alone("אנא הקישו כוכבית אחת.".split()))
        self.assertFalse(menu_words.button_alone("אנא הקישו 6".split()))          # «הקישו 1 למוקד המידע» may follow
        self.assertFalse(menu_words.button_alone("לשירות, אנא הקישו 6,".split()))

    def test_lead(self):
        for w in ("אנא", "מאנה", "הקישו", "קישור", "הקישו-6"): self.assertTrue(menu_words.lead(w), w)
        for w in ("לרכישת", "כי", "שלום"): self.assertFalse(menu_words.lead(w), w)


class HeardPress(unittest.TestCase):
    """«אנא הקישו» as the recognizers wrote it on a menu (synthetic sentences): only before a button number."""
    FORMS = ["אנא הקישור", "אנא כישור", "אנא כשהוא", "אנא כי שהוא", "אנארקי שהוא", "ענקי שהוא", "ענה כישו",
             "אנא להגישו", "אנא קישו", "מאנה הקיש", "אנא קישור", "אנא הקישוב", "אנא גישו", "אנא הגישו", "נענק איש",
             "ענק אישור", "אנא תשעו", "אנא הרגישו", "אנא כשו"]

    def test_before_a_button(self):
        for form in self.FORMS:
            for button, fixed in (("6", "6"), ("שש,", "6,"), ("כוכבית", "כוכבית"), ("סולמית.", "סולמית.")):
                self.assertEqual(menu_words.fix(f"לשירות לקוחות, {form} {button}"), f"לשירות לקוחות, אנא הקישו {fixed}",
                                 (form, button))

    def test_star_heard_short(self):
        self.assertEqual(menu_words.fix("להזמנת תרופות, אנא הקישוב כוכב"), "להזמנת תרופות, אנא הקישו כוכבית")

    def test_ordinary_words_stay(self):
        for text in ("שלחתי קישור לאתר", "אנא כשהוא מגיע תתקשרו", "כי שהוא אחד מהם", "אנא להגישו מחר", "ראיתי כוכב", "אנא הגישו את הטופס", "נענק איש גבוה",
                     "ענק אישור מהבנק", "אנא הרגישו בנוח"):
            self.assertEqual(menu_words.fix(text), text)

    def test_heard_button_closes_its_item(self):
        cards = Stream().say("למוקד המידע, אנא כשהוא 2, לייעוץ רפואי, אנא כי שהוא 3, לתרופות, אנא קישו 4.").cards()
        self.assertEqual(cards, ["למוקד המידע, אנא כשהוא 2,", "לייעוץ רפואי, אנא כי שהוא 3,", "לתרופות, אנא קישו 4."])

    def test_please_press_again(self):
        self.assertEqual(menu_words.fix("לשירות לקוחות, נע להקיש שנית"), "לשירות לקוחות, נא להקיש שנית")

    def test_presses(self):
        self.assertEqual(menu_words.presses("אנא קישו אחת."), 1)
        self.assertEqual(menu_words.presses("ענק אישור אחת."), 1)
        self.assertEqual(menu_words.presses("ענק גדול אחד."), 0)


class Stretches(unittest.TestCase):
    def test_split_at_pauses(self):
        rate = 16000; t = np.arange(int(1.5 * rate)) / rate
        tone = (0.3 * np.sin(2 * np.pi * 300 * t)).astype(np.float32); gap = np.zeros(int(0.4 * rate), np.float32)
        parts = foreign.stretches(np.concatenate([tone, gap, tone, gap, tone]))
        self.assertEqual(len(parts), 3)
        self.assertEqual(foreign.stretches(tone), [(0, len(tone))])

    def test_short_stretch_joins(self):
        rate = 16000; t = np.arange(int(0.4 * rate)) / rate
        tone = (0.3 * np.sin(2 * np.pi * 300 * t)).astype(np.float32); gap = np.zeros(int(0.4 * rate), np.float32)
        self.assertEqual(len(foreign.stretches(np.concatenate([tone, gap, tone, gap, tone]))), 1)


class NotHebrew(unittest.TestCase):
    LEX = foreign.Lexicon({"he": {"שלום", "רב", "אנא", "הקישו"}, "ru": {"для"}, "en": {"for"}})
    RU = [{"lang": "ru", "text": "Для обслуживания нажмите три.", "ru": "Для обслуживания нажмите три.", "audio_s": [1.0, 3.0]}]

    def test_not_hebrew(self):
        self.assertTrue(foreign.not_hebrew(self.LEX, "אבג דהו זחט"))
        self.assertFalse(foreign.not_hebrew(self.LEX, "שלום רב אבג"))
        self.assertFalse(foreign.not_hebrew(self.LEX, "אבג דהו"))                 # too short to tell

    def test_foreign_only(self):
        self.assertEqual(foreign.shown("бессмыслица", self.RU, .4, True), "[другой язык] Для обслуживания нажмите три.")
        self.assertEqual(foreign.shown("бессмыслица", [], 0.0, True), "[другой язык]")
        self.assertEqual(foreign.shown("бессмыслица", self.RU, .6, True), "Для обслуживания нажмите три.")

    def test_hebrew_with_russian_pieces_as_before(self):
        self.assertEqual(foreign.shown("Привет.", self.RU, .4, False), "Привет. (по-русски: Для обслуживания нажмите три.)")
        self.assertEqual(foreign.shown("Привет.", [], 0.0, False), "Привет.")


if __name__ == "__main__":
    unittest.main()
