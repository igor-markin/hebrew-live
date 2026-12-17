"""MiLMMT's final translation without the model: the checks (final_mt.usable) and the background path
(clause_mt.Translator.final_submit, phrases.Phrases._take_mt) with a fake worker.

  ./venv/bin/python -m unittest test_final_mt
"""
import types, unittest

import clause_mt, final_mt, number_guard


class Fake:
    dead = ""
    def __init__(self, out): self.out = out
    def translate(self, he): return {"ru": self.out, "wall_ms": 1.0, "wait_ms": 0.0}


def check(he, ru): return final_mt.usable(he, ru, number_guard.check(he, ru, "he", "ru"))


class Usable(unittest.TestCase):
    def test_good(self): self.assertEqual(check("אנא הקישו 2.", "Пожалуйста, нажмите 2."), "")
    def test_number_lost(self): self.assertEqual(check("אנא הקישו 2.", "Пожалуйста, нажмите."), "numbers")
    def test_number_changed(self): self.assertEqual(check("אנא הקישו 2.", "Нажмите 3."), "numbers")
    def test_hebrew(self): self.assertEqual(check("שלום רב", "Привет שלום"), "hebrew")
    def test_empty(self): self.assertEqual(check("שלום", ""), "empty")
    def test_runaway(self): self.assertEqual(check("כן", "Да " * 20), "length")


class Submit(unittest.TestCase):
    def tr(self, out): return clause_mt.Translator(lambda t, s, d: list(t), None, "fake", final=Fake(out))

    def test_taken(self):
        r = self.tr("Для справки нажмите 2.").final_submit("למוקד המידע, אנא הקישו 2.").result(5)
        self.assertEqual((r["ru"], r["why"]), ("Для справки нажмите 2.", None))

    def test_numbers_said_in_words(self):    # translator_text.hebrew turns them into digits before MiLMMT sees them
        r = self.tr("Нажмите 2.").final_submit("אנא הקישו שתיים.").result(5)
        self.assertIsNone(r["why"])

    def test_refused(self):
        r = self.tr("Нажмите 5.").final_submit("אנא הקישו 2.").result(5)
        self.assertEqual((r["ru"], r["why"]), (None, "numbers"))

    def test_names_kept(self):           # MiLMMT gets מכבי as a mark and keeps it: the dictionary's «Маккаби», not «Макби»
        import terms
        tr = clause_mt.Translator(lambda t, s, d: list(t), terms.Terms(), "fake", final=Fake("Вы позвонили в 9301."))
        r = tr.final_submit("הגעתם למכבי.").result(5)
        self.assertEqual((r["ru"], r["why"], r["terms"]), ("Вы позвонили в Маккаби.", None, 1))

    def test_names_lost(self):           # the mark lost: MiLMMT's not used, Bergamot's stays
        import terms
        tr = clause_mt.Translator(lambda t, s, d: list(t), terms.Terms(), "fake", final=Fake("Вы позвонили в Макби."))
        r = tr.final_submit("הגעתם למכבי.").result(5)
        self.assertEqual((r["ru"], r["why"]), (None, "names"))

    def test_off(self):
        self.assertIsNone(clause_mt.Translator(lambda t, s, d: list(t), None, "fake").final_submit("שלום"))


if __name__ == "__main__":
    unittest.main()
