"""The final translation (Hy-MT3) without the model: the checks (final_mt.usable) and the background path
(clause_mt.Translator.final_submit, phrases.Phrases._take_mt) with a fake worker.

  ./venv/bin/python -m unittest test_final_mt
"""
import types, unittest

import clause_mt, final_mt, number_guard


class Fake:
    dead = ""
    def __init__(self, out): self.out = out
    def translate(self, he, terms=()): self.terms = list(terms); return {"ru": self.out, "wall_ms": 1.0, "wait_ms": 0.0}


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

    def test_numbers_said_in_words(self):    # translator_text.hebrew turns them into digits before the model sees them
        r = self.tr("Нажмите 2.").final_submit("אנא הקישו שתיים.").result(5)
        self.assertIsNone(r["why"])

    def test_refused(self):
        r = self.tr("Нажмите 5.").final_submit("אנא הקישו 2.").result(5)
        self.assertEqual((r["ru"], r["why"]), (None, "numbers"))

    def names(self, out):
        import terms
        f = Fake(out)
        return clause_mt.Translator(lambda t, s, d: list(t), terms.Terms(), "fake", final=f), f

    def test_terms_given(self):          # the dictionary's terms said in the phrase go to the model as reference translations
        tr, f = self.names("Мы в Маккаби.")
        r = tr.final_submit("אנחנו במכבי.").result(5)
        self.assertEqual((r["ru"], r["why"], r.get("names_lost")), ("Мы в Маккаби.", None, None))
        self.assertIn(("מכבי", "Маккаби"), f.terms)

    def test_no_terms(self):
        tr, f = self.names("Я хочу купить одежду во вторник.")
        tr.final_submit("אני רוצה לקנות בגדים ביום שלישי.").result(5)
        self.assertEqual(f.terms, [])

    def test_name_garbled(self):         # «макби» (lower case, so not respelt): not used, Bergamot's stays
        tr, _ = self.names("Вы позвонили в макби.")
        r = tr.final_submit("הגעתם למכבי.").result(5)
        self.assertEqual((r["ru"], r["why"], r["names_lost"]), (None, "names", ["Маккаби"]))

    def test_name_in_shared_place(self):  # the server's dictionary: «Маккаби» inside a place of the shared index (call 17.12 17:08)
        import terms
        row = "מוקד מכבי ללא הפסקה\tкруглосуточная горячая линия Маккаби\t\tinline-forced\tspeech\tcalls\ttest\tyes\t" + "|".join(
            ["круглосуточной горячей линии Маккаби", "круглосуточной горячей линии Маккаби", "круглосуточную горячую линию Маккаби",
             "круглосуточной горячей линией Маккаби", "круглосуточной горячей линии Маккаби"])
        index = terms.Index("he\tru\ten\tscope\tregister\ttopic\tsource\tprefix\tforms\n" + row + "\n")
        f = Fake("Добро пожаловать в центр «Макби».")
        tr = clause_mt.Translator(lambda t, s, d: list(t), terms.Terms(index=index), "fake", final=f)
        r = tr.final_submit("ברוכים הבאים למוקד מכבי ללא הפסקה.").result(5)
        self.assertIn(("מוקד מכבי ללא הפסקה", "круглосуточная горячая линия Маккаби"), f.terms)
        self.assertEqual((r["why"], r["names_lost"], r.get("respelt")), (None, ["Маккаби"], True))
        self.assertIn("Маккаби", r["ru"])

    def test_name_respelt(self):         # only the misspelt word changes, no second pass (17.12 17:27)
        r = self.names("Добро пожаловать в центр «Макби».")[0].final_submit("ברוכים הבאים למכבי.").result(5)
        self.assertEqual((r["ru"], r["why"], r.get("respelt")), ("Добро пожаловать в центр «Маккаби».", None, True))

    def test_respell(self):
        self.assertEqual(clause_mt._respell("Вы позвонили в Асату.", ["Ассута"]), "Вы позвонили в Ассуту.")
        self.assertEqual(clause_mt._respell("Группа Асата, Макби Дент, Макби Тавеи.", ["Ассута", "Маккаби", "Маккаби"]),
                         "Группа Ассута, Маккаби Дент, Маккаби Тавеи.")
        self.assertIsNone(clause_mt._respell("Мама сказала.", ["Маккаби"]))     # a sentence's first word is no name

    def test_digit_said_twice(self):      # «8 חדש» came out «8, … — 8»
        self.assertEqual(final_mt.usable("לחצו 8 חדש", "Нажмите 8, для центра — 8.", []), "numbers")
        self.assertEqual(final_mt.usable("לחצו 8", "Нажмите 8.", []), "")
        self.assertEqual(final_mt.usable("כפל אגרה 23000 שקל", "Удвоение сбора — 23 000 шекелей", []), "")

    def test_has_name(self):
        self.assertTrue(clause_mt._has_name("Я родилась в Хайфе", "Хайфа"))
        self.assertTrue(clause_mt._has_name("из «Маккаби Фарм»", "Маккаби Фарм"))
        self.assertFalse(clause_mt._has_name("В Рашон-ле-Ционе", "Ришон-ле-Цион"))
        self.assertFalse(clause_mt._has_name("центр «Макби»", "Маккаби"))

    def test_off(self):
        self.assertIsNone(clause_mt.Translator(lambda t, s, d: list(t), None, "fake").final_submit("שלום"))


class GemmaEngine(unittest.TestCase):
    """TIRGUM_FINAL_MT=gemma: Gemma 4 E4B on LiteRT-LM in the same worker (18.12)."""
    def test_no_model(self):
        with self.assertRaisesRegex(RuntimeError, "no Gemma model"):
            final_mt.FinalMt(engine="gemma", model="/nonexistent/gemma.litertlm")

    def test_no_python(self):
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".litertlm") as m:
            with self.assertRaisesRegex(RuntimeError, "no litert-lm Python"):
                final_mt.FinalMt(engine="gemma", model=m.name, python="/nonexistent/python")

    def test_same_prompt(self):          # Tencent's prompt and the dictionary's terms, as for Hy-MT3
        p = final_mt.prompt_of("אנא הקישו 2.", [("מכבי", "Маккаби")])
        self.assertIn("מכבי translates to Маккаби", p); self.assertTrue(p.endswith("אנא הקישו 2."))


class MenuPress(unittest.TestCase):
    """17.12 17:27: «אנא הקישו שמונה» went out as «Анальк - это деньги» (Whisper heard English in it)."""
    def languages(self, he, score):
        import phrases
        heard = []
        lex = types.SimpleNamespace(hebrew=lambda t: score)
        f = types.SimpleNamespace(suspect=lambda t: True, lexicon=lex, heard=lambda a, o: heard.append(1) or [])
        me = types.SimpleNamespace(foreign=f, buf_start=0.0, buf=[], note=lambda **k: None)
        c = types.SimpleNamespace(lang="he", start=0.0, last_end=lambda: 1.0, id=1)
        out = phrases.Phrases._languages(me, c, he, "Нажмите 8.")
        return out, heard

    def test_press_stays_hebrew(self):
        self.assertEqual(self.languages("אנא הקישו שמונה.", .67), (("Нажмите 8.", []), []))

    def test_all_hebrew_stays(self):      # «רגע,»: every word Hebrew
        self.assertEqual(self.languages("רגע,", 1.0), (("Нажмите 8.", []), []))

    def test_mostly_hebrew_stays(self):   # «ניב יצחקי, בבקשה» (0.67), «ניר?» (one word, 0.0)
        self.assertEqual(self.languages("ניב יצחקי, בבקשה.", .67)[1], [])
        self.assertEqual(self.languages("ניר?", 0.0)[1], [])
        self.assertEqual(self.languages("בתוך לינקדאין", .5)[1], [])

    def test_other_still_checked(self):   # no press, or hardly Hebrew: the language check runs as before
        self.assertEqual(self.languages("לילכדמה בלורת אל-ערביה", .67)[0], ("Нажмите 8.", []))
        self.assertEqual(self.languages("אנא הקישו שמונה.", .3)[0], ("Нажмите 8.", []))


if __name__ == "__main__":
    unittest.main()
