"""silero_tts text preparation and server.ru_voice's choice of engine (T-737, 18.12). No model needed.
Run from core/:  ./venv/bin/python -m unittest test_silero_tts"""
import unittest

import silero_tts as st


class Numbers(unittest.TestCase):
    def test_whole_numbers(self):
        self.assertEqual(st.number(0), "ноль")
        self.assertEqual(st.number(240), "двести сорок")
        self.assertEqual(st.number(11), "одиннадцать")
        self.assertEqual(st.number(2001), "две тысячи один")
        self.assertEqual(st.number(21000), "двадцать одна тысяча")
        self.assertEqual(st.number(5_000_000), "пять миллионов")

    def test_text(self):
        self.assertEqual(st.say_text("Сумма к оплате 240 шекелей."), "Сумма к оплате двести сорок шекелей.")
        self.assertEqual(st.say_text("Приходите в 10:30."), "Приходите в десять тридцать.")
        self.assertEqual(st.say_text("в 9:05"), "в девять ноль пять")
        self.assertEqual(st.say_text("2,5 литра"), "два и пять литра")
        self.assertEqual(st.say_text("12 000 ₪"), "двенадцать тысяч шекелей")
        self.assertEqual(st.say_text("50%"), "пятьдесят процентов")
        self.assertEqual(st.say_text("5-7 дней"), "пять, семь дней")

    def test_codes_digit_by_digit(self):
        self.assertEqual(st.say_text("код 0523"), "код ноль пять два три")

    def test_latin_in_cyrillic(self):
        self.assertEqual(st.say_text("LinkedIn"), "линкедин")
        self.assertEqual(st.say_text("Это тест."), "Это тест.")


class Fake:
    def __init__(self, pcm, dead_after=False):
        self.pcm, self.dead_after, self.dead, self.calls = pcm, dead_after, "", []

    def say(self, text, voice):
        self.calls.append(voice)
        if self.dead_after: self.dead = "boom"
        return self.pcm


class Engine(unittest.TestCase):
    def setUp(self):
        import server
        self.server = server
        self.saved = server.SILERO, server.BLUE, server.RU_VOICE

    def tearDown(self):
        self.server.SILERO, self.server.BLUE, self.server.RU_VOICE = self.saved

    def test_silero_by_gender(self):
        s = self.server; s.SILERO, s.BLUE, s.RU_VOICE = Fake("S"), Fake("B"), "silero"
        self.assertEqual(s.ru_voice("Да.", "m", {"f": "emma", "m": "adam"}), ("S", "silero", "aidar"))
        self.assertEqual(s.ru_voice("Да.", "f", {"f": "emma", "m": "adam"}), ("S", "silero", "xenia"))
        self.assertEqual(s.BLUE.calls, [])

    def test_blue_when_asked_or_silero_fails(self):
        s = self.server; s.SILERO, s.BLUE, s.RU_VOICE = Fake("S"), Fake("B"), "blue"
        self.assertEqual(s.ru_voice("Да.", "m", {"f": "emma", "m": "adam"}), ("B", "blue", "adam"))
        s.SILERO, s.RU_VOICE = Fake(None, dead_after=True), "silero"
        self.assertEqual(s.ru_voice("Да.", "f", {"f": "emma", "m": "adam"}), ("B", "blue", "emma"))
        self.assertEqual(s.ru_voice("Да.", "f", {"f": "emma"}), ("B", "blue", "emma"))
        self.assertEqual(s.SILERO.calls, ["xenia"])      # once off, Silero is not asked again


if __name__ == "__main__":
    unittest.main()
