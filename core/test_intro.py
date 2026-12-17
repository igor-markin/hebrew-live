import unittest

import intro


class TextTest(unittest.TestCase):
    def test_gender(self):
        self.assertEqual(intro.text_he(0), "אני מדבר דרך מתרגם.")
        self.assertEqual(intro.text_he(1), "אני מדברת דרך מתרגם.")
        self.assertEqual(intro.RU, "Я говорю через переводчика.")


class OnceTest(unittest.TestCase):
    def test_once_after_switch_on(self):
        o = intro.Once()
        self.assertFalse(o.take(True, True))          # nothing before the switch goes on
        o.arm(True)
        self.assertFalse(o.take(False, True))         # waits for the TTS
        self.assertTrue(o.take(True, True))
        self.assertFalse(o.take(True, True))          # only once
        o.arm(True)                                   # still on: does not arm again
        self.assertFalse(o.take(True, True))
        o.arm(False); o.arm(True)                     # off -> on arms again
        self.assertTrue(o.take(True, True))

    def test_setting_off(self):
        o = intro.Once()
        o.arm(True)
        self.assertFalse(o.take(True, False))
        o.arm(False)                                  # switched off before the setting came back
        self.assertFalse(o.take(True, True))


if __name__ == "__main__":
    unittest.main()
