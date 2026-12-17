"""Short notice to the other side at the start of a call: "I am speaking through a translator."

The phrase is said once in my BlueTTS voice into the phone when Direction B (my Russian -> Hebrew voice) is
switched on and the TTS is ready. Same text as Android 0.23.4."""

HE = {"m": "אני מדבר דרך מתרגם.", "f": "אני מדברת דרך מתרגם."}
RU = "Я говорю через переводчика."


def text_he(me_fem):
    """Hebrew text in my grammatical gender."""
    return HE["f" if me_fem else "m"]


class Once:
    """Arms when the Direction B switch goes from off to on; fires once when the TTS is ready and the setting is on.
    Switching off disarms it, so the next off -> on arms it again."""

    def __init__(self):
        self.prev = False
        self.armed = False

    def arm(self, on):
        on = bool(on)
        if on and not self.prev: self.armed = True
        elif not on: self.armed = False
        self.prev = on

    def take(self, ready, enabled):
        if self.armed and ready and enabled:
            self.armed = False
            return True
        return False
