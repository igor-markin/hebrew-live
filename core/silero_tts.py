"""Silero v5_6_ru: the translation read in Russian (T-737, 18.12; chosen over BlueTTS, Piper and macOS Milena by
Igor after the comparison in ~/Dev/assistant/out/tirgum/tts-ru-compare-2026-12-18/report.md).

Model: snakers4/silero-models `v5_6_ru` (https://models.silero.ai/models/tts/ru/v5_6_ru.pt), CC BY-NC 4.0 —
non-commercial use only. Voices: xenia (a woman's), aidar (a man's).

Runs with $SILERO_PY (default ~/Dev/assistant/.venv-silero/bin/python: Python 3.12 + torch + numpy), NOT the panel venv.
Model file: $SILERO_MODEL (default ~/.cache/tirgum/silero/v5_6_ru.pt). setup-silero.sh installs both.

As a worker (server.py starts it):  python silero_tts.py --serve
  stdin : {"id":..., "text":"...", "voice":"xenia"|"aidar"}
  stdout: {"t":"ready"} then {"id":..., "pcm":<base64 int16 16 kHz mono>, "sr":16000, "ms":..., "secs":...} or {"id":..., "err":...}
By hand:  python silero_tts.py "Текст" out.wav [voice]

Silero drops digits and Latin letters without a word (measured 18.12: «Сумма к оплате 240 шекелей» came out as long as
«Двести сорок шекелей»), so `say_text` spells numbers in Russian words and Latin letters in Cyrillic first. Numbers are
read in the nominative, masculine («1 минута» → «один минута»): good enough to be understood, not grammatical.
"""
import json, os, re, sys, time

MODEL = os.environ.get("SILERO_MODEL", os.path.expanduser("~/.cache/tirgum/silero/v5_6_ru.pt"))
RATE = 48000                                   # the model's own rate; resampled to 16 kHz through the spectrum
VOICES = ("xenia", "aidar")

# ------------------------------------------------------------------ text (pure Python, tested in test_silero_tts.py)
ONES = "ноль один два три четыре пять шесть семь восемь девять".split()
ONES_F = ["ноль", "одна", "две"] + ONES[3:]
TEENS = "десять одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать".split()
TENS = ["", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят", "семьдесят", "восемьдесят", "девяносто"]
HUNDREDS = ["", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот", "семьсот", "восемьсот", "девятьсот"]
SCALES = [(10 ** 9, ("миллиард", "миллиарда", "миллиардов"), False), (10 ** 6, ("миллион", "миллиона", "миллионов"), False),
          (1000, ("тысяча", "тысячи", "тысяч"), True)]


def _plural(n, forms):
    n %= 100
    if 11 <= n <= 19: return forms[2]
    return forms[0] if n % 10 == 1 else forms[1] if 2 <= n % 10 <= 4 else forms[2]


def _below1000(n, fem=False):
    out = [HUNDREDS[n // 100]] if n >= 100 else []
    n %= 100
    if 10 <= n <= 19: out.append(TEENS[n - 10])
    else:
        if n >= 20: out.append(TENS[n // 10])
        if n % 10: out.append((ONES_F if fem else ONES)[n % 10])
    return out


def number(n):
    """A whole number 0 ≤ n < 10**12 in Russian words: 240 → «двести сорок», 2001 → «две тысячи один»."""
    if n == 0: return ONES[0]
    out = []
    for size, forms, fem in SCALES:
        if n >= size:
            k, n = divmod(n, size); out += _below1000(k, fem) + [_plural(k, forms)]
    return " ".join(out + _below1000(n))


def _num(m):
    s = m.group(0)
    if ":" in s:                               # a time: 10:30 → «десять тридцать», 9:05 → «девять ноль пять»
        h, mi = s.split(":")
        return number(int(h)) + " " + ("ноль " + ONES[int(mi)] if mi.startswith("0") and mi != "00" else
                                       "ноль ноль" if mi == "00" else number(int(mi)))
    if re.search(r"[.,]\d", s):                # 2,5 → «два и пять»
        a, b = re.split(r"[.,]", s, 1)
        return number(int(a)) + " и " + (number(int(b)) if not b.startswith("0") else " ".join(ONES[int(c)] for c in b))
    digits = re.sub(r"\D", "", s)
    if len(digits) > 12 or (len(digits) > 1 and digits.startswith("0")):   # a phone number or a code: digit by digit
        return " ".join(ONES[int(c)] for c in digits)
    return number(int(digits))


LATIN = {"sh": "ш", "ch": "ч", "zh": "ж", "kh": "х", "ts": "ц", "th": "т", "ph": "ф", "ee": "и", "oo": "у", "ck": "к",
         "a": "а", "b": "б", "c": "к", "d": "д", "e": "е", "f": "ф", "g": "г", "h": "х", "i": "и", "j": "дж", "k": "к",
         "l": "л", "m": "м", "n": "н", "o": "о", "p": "п", "q": "к", "r": "р", "s": "с", "t": "т", "u": "у", "v": "в",
         "w": "в", "x": "кс", "y": "й", "z": "з"}


def _latin(m):
    w, out, i = m.group(0).lower(), [], 0
    while i < len(w):
        two = w[i:i + 2]
        if two in LATIN: out.append(LATIN[two]); i += 2
        else: out.append(LATIN.get(w[i], "")); i += 1
    return "".join(out)


def say_text(text):
    """The text as Silero can read it: numbers in words, Latin in Cyrillic, % and ₪ as words."""
    t = text.replace("%", " процентов").replace("₪", " шекелей").replace("№", "номер ")
    t = re.sub(r"(?<=\d)[  ](?=\d{3}\b)", "", t)                  # 12 000 → 12000
    t = re.sub(r"\d+(?::\d\d|[.,]\d+|(?:[-–]\d+)+)?", lambda m: _num(m) if "-" not in m.group(0) and "–" not in m.group(0)
               else ", ".join(_num(re.match(r"\d+", p)) for p in re.split(r"[-–]", m.group(0))), t)
    t = re.sub(r"[A-Za-z]+", _latin, t)
    return re.sub(r"\s+", " ", t).strip()


# ------------------------------------------------------------------ audio
def to16(w):
    """48 kHz float → 16 kHz int16 bytes through the spectrum (no aliasing)."""
    import numpy as np
    n = len(w) // 3
    if n < 2: return b""
    y = np.fft.irfft(np.fft.rfft(w)[: n // 2 + 1], n) * (n / len(w))
    return (np.clip(y, -1, 1) * 32767).astype("<i2").tobytes()


class SileroTts:
    def __init__(self, threads=2):
        import torch
        torch.set_num_threads(threads); self.torch = torch
        self.m = torch.package.PackageImporter(MODEL).load_pickle("tts_models", "model"); self.m.to(torch.device("cpu"))

    def wave(self, text, voice):
        t = say_text(text)
        if not re.search(r"[а-яёА-ЯЁ]", t): return None
        with self.torch.inference_mode():
            return self.m.apply_tts(text=t, speaker=voice if voice in VOICES else VOICES[0], sample_rate=RATE).numpy()


def serve():
    import base64, numpy as np
    tts = SileroTts(threads=int(os.environ.get("SILERO_THREADS", "2")))
    for v in VOICES: tts.wave("Проверка голоса.", v)                 # warm up
    print(json.dumps({"t": "ready", "model": os.path.basename(MODEL)}), flush=True)
    for line in sys.stdin:
        j = None
        try:
            j = json.loads(line); t0 = time.perf_counter()
            w = tts.wave(j["text"], j.get("voice", VOICES[0]))
            if w is None: w = np.zeros(0, np.float32)
            print(json.dumps({"id": j.get("id"), "pcm": base64.b64encode(to16(w)).decode(), "sr": 16000,
                              "ms": round((time.perf_counter() - t0) * 1000), "secs": round(len(w) / RATE, 2)}), flush=True)
        except Exception as e:
            print(json.dumps({"id": j.get("id") if isinstance(j, dict) else None, "err": str(e)[:200]}), flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--serve"]: serve()
    elif len(sys.argv) >= 3:
        import wave
        pcm = to16(SileroTts().wave(sys.argv[1], sys.argv[3] if len(sys.argv) > 3 else VOICES[0]))
        with wave.open(sys.argv[2], "wb") as f:
            f.setnchannels(1); f.setsampwidth(2); f.setframerate(16000); f.writeframes(pcm)
    else: print(__doc__)
