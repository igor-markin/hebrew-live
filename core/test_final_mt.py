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

    def names(self, *outs):             # the worker's answers in turn: without marks, then with them
        import terms
        f = Fake(None); f.translate = lambda he, it=iter(outs): {"ru": next(it), "wall_ms": 1.0, "wait_ms": 0.0}
        return clause_mt.Translator(lambda t, s, d: list(t), terms.Terms(), "fake", final=f)

    def test_name_right(self):           # the name in any case form: MiLMMT's text as is, no second pass
        r = self.names("Мы в Маккаби.").final_submit("אנחנו במכבי.").result(5)
        self.assertEqual((r["ru"], r["why"], r.get("names_lost")), ("Мы в Маккаби.", None, None))

    def test_name_garbled(self):         # «Макби»: again with מכבי as a mark, the dictionary's «Маккаби»
        r = self.names("Вы позвонили в Макби.", "Вы позвонили в 9301.").final_submit("הגעתם למכבי.").result(5)
        self.assertEqual((r["ru"], r["why"], r["names_lost"]), ("Вы позвонили в Маккаби.", None, ["Маккаби"]))

    def test_name_mark_lost(self):       # the mark lost too: MiLMMT's not used, Bergamot's stays
        r = self.names("Вы позвонили в Макби.", "Вы позвонили в Макби.").final_submit("הגעתם למכבי.").result(5)
        self.assertEqual((r["ru"], r["why"]), (None, "names"))

    def test_name_as_year(self):         # «в 9301 году»: the mark read as a year
        r = self.names("Я из Макби.", "Я родился в 9301 году.").final_submit("נולדתי במכבי.").result(5)
        self.assertEqual((r["ru"], r["why"]), (None, "names"))

    def test_name_in_shared_place(self):  # the server's dictionary: «Маккаби» inside a place of the shared index (call 17.12 17:08)
        import terms
        row = "מוקד מכבי ללא הפסקה\tкруглосуточная горячая линия Маккаби\t\tinline-forced\tspeech\tcalls\ttest\tyes\t" + "|".join(
            ["круглосуточной горячей линии Маккаби", "круглосуточной горячей линии Маккаби", "круглосуточную горячую линию Маккаби",
             "круглосуточной горячей линией Маккаби", "круглосуточной горячей линии Маккаби"])
        index = terms.Index("he\tru\ten\tscope\tregister\ttopic\tsource\tprefix\tforms\n" + row + "\n")
        f = Fake(None); outs = iter(["Добро пожаловать в центр «Макби».", "Добро пожаловать в 9301."])
        f.translate = lambda he: {"ru": next(outs), "wall_ms": 1.0, "wait_ms": 0.0}
        tr = clause_mt.Translator(lambda t, s, d: list(t), terms.Terms(index=index), "fake", final=f)
        r = tr.final_submit("ברוכים הבאים למוקד מכבי ללא הפסקה.").result(5)
        self.assertEqual((r["why"], r["names_lost"]), (None, ["Маккаби"]))
        self.assertIn("Маккаби", r["ru"])

    def test_has_name(self):
        self.assertTrue(clause_mt._has_name("Я родилась в Хайфе", "Хайфа"))
        self.assertTrue(clause_mt._has_name("из «Маккаби Фарм»", "Маккаби Фарм"))
        self.assertFalse(clause_mt._has_name("В Рашон-ле-Ционе", "Ришон-ле-Цион"))
        self.assertFalse(clause_mt._has_name("центр «Макби»", "Маккаби"))

    def test_off(self):
        self.assertIsNone(clause_mt.Translator(lambda t, s, d: list(t), None, "fake").final_submit("שלום"))


if __name__ == "__main__":
    unittest.main()
