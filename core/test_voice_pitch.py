"""voice_pitch and the auto gender of phrases.Phrases (16.12)."""
import unittest

import numpy as np

import phrases
import voice_pitch as vp


def voice(hz, s=1.0):
    t = np.arange(int(vp.RATE * s)) / vp.RATE
    return (0.3 * sum(np.sin(2 * np.pi * hz * k * t) / k for k in range(1, 6))).astype(np.float32)


class Pitch(unittest.TestCase):
    def test_a_low_voice_is_a_man_and_a_high_one_a_woman(self):
        self.assertEqual(vp.gender(voice(110))[0], "m")
        self.assertEqual(vp.gender(voice(210))[0], "f")

    def test_between_and_silence_say_nothing(self):
        self.assertIsNone(vp.gender(voice(152))[0])
        self.assertIsNone(vp.gender(np.zeros(vp.RATE, np.float32))[0])
        self.assertIsNone(vp.gender(voice(110, 0.2))[0])


class Card:
    def __init__(self, i): self.id, self.lang = i, "he"


class Auto(unittest.TestCase):
    def make(self, heard):
        p = object.__new__(phrases.Phrases)
        p.mode, p.other, p.pinned, p.doubt = "call", None, False, None
        p.notes, p.sent = [], []
        p.note = lambda **d: p.notes.append(d)
        p.emit = lambda d: p.sent.append(d)
        p._trace = lambda ev, d: None
        p._span_audio = lambda c: (0, 1, voice(heard[c.id]))
        return p

    def test_the_first_guess_at_once_a_change_after_two_cards(self):
        p = self.make({1: 210, 2: 110, 3: 210, 4: 110, 5: 110})
        p._voice(Card(1)); self.assertEqual(p.other, "f")
        p._voice(Card(2)); self.assertEqual(p.other, "f")      # one odd card
        p._voice(Card(3)); self.assertEqual(p.other, "f")
        p._voice(Card(4)); p._voice(Card(5)); self.assertEqual(p.other, "m")
        self.assertEqual([d["other"] for d in p.sent], ["f", "m"])
        self.assertTrue(all(d["auto"] for d in p.sent))

    def test_a_pinned_gender_stays(self):
        p = self.make({1: 110, 2: 110})
        p.set_other("f")
        p._voice(Card(1)); p._voice(Card(2)); p._speaker("m")
        self.assertEqual(p.other, "f")
        p.set_other(None)                                        # back to auto: keeps "f" until the voice says otherwise
        self.assertEqual(p.other, "f")
        p._voice(Card(1)); p._voice(Card(2))
        self.assertEqual(p.other, "m")

    def test_the_hebrew_switches_at_once(self):
        p = self.make({})
        p.other = "m"
        p._speaker("f")
        self.assertEqual(p.other, "f")


if __name__ == "__main__":
    unittest.main()
