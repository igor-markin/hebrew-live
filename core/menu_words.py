"""Phone menus: «… הקישו 2». Port of Hebrew Live for Android's live/MenuWords.kt (0.35.0), itself a port of the
desktop's menu_words.py.

The telephone band makes the recognizer write «הקישו» (press) and the «אנא» (please) before it as other words; the
translator then invents («ответьте на сообщение 2»). `fix` replaces them for the translator only and writes the
button's number as a digit, word for word: the count of words stays, the shown Hebrew stays. `button` says that a menu
phrase ends here: after the number. The rules come from recorded menus (Maccabi *3555, Maccabi Dent, 28.11–07.12).
"""
import regex as re

ENABLED = True
EDGE = '.,?!…:;"'
DIGITS = {w: str(d) for d, ws in enumerate(['אפס', 'אחת אחד', 'שתיים שתים שניים', 'שלוש שלושה', 'ארבע ארבעה', 'חמש חמישה חמיש',
                                            'שש שישה', 'שבע שבעה', 'שמונה', 'תשע תשעה']) for w in ws.split()}
NUMBERS = set(DIGITS) | {'כוכבית', 'סולמית'}
PRESS = {'קישו', 'כישו', 'קיישו', 'כיישו', 'הקיישו', 'הקייסו', 'הכישו', 'הכיישו'}
# «הקיש», «הקישום»: Maccabi *3555, Pixel 28.11 («אנה הקיש ארבעה» → «Анна нажала четыре»)
NEAR = {'הקישור', 'הקיישור', 'הקישוש', 'קישוש', 'הקשוש', 'קישור', 'כישור', 'הקיש', 'הקישום', 'קישום'}
GLUED = {'הקישוחת': 'אחת', 'קישוחת': 'אחת', 'הקישותיים': 'שתיים'}      # «הקישו» and the number heard as one word
PLEASE = {'אנה', 'אנאה', 'ענה', 'הענה', 'אמא', 'אימא', 'אנהג', 'ההנאה'}
SPLIT = {
    'שו': {'כי', 'קי', 'הקי'},
    'ישו': {'הענק', 'ענק', 'אנהג', 'ההנהג', 'הנהג'},
    'ישוע': {'הענק', 'ענק', 'אנהג'},
    'שהוא': {'ה-K', 'ענקי', 'הענקי', 'אנארקי', 'הענק', 'ענק'},
}
SPLIT_GLUED = {'ישועת': 'אחת', 'ישוחת': 'אחת'}
# «הקישו» and the other ways menus say it: «לחצו», «בחרו», and the singular. Not «הקש»: it also dictates a phone number.
VERBS = {'הקישו', 'להקיש', 'הקישי', 'לחצו', 'לחץ', 'לחצי', 'בחרו', 'בחר', 'בחרי'}
SIX = re.compile('ה?קישוש+י*ש+')
# A menu's «ל» heard as another prefix, only before the word that follows it in menus (Maccabi *3555, 28–29.11)
FOR = {'בשירות': ('לשירות', 'בשפה'), 'ושירות': ('לשירות', 'בשפה'), 'כפעולות': ('לפעולות', 'עצמאיות')}
JOINED = re.compile(r'(\S+?)-(\S+)')
TWO_DIGITS = re.compile('[0-9]{1,2}')
_AHEAD = r'(?=\s+(?:[0-9]{1,2}|' + '|'.join(DIGITS) + r')(?![\p{L}]))'
_START = r'(?<![\p{L}\-])'
_END = r'(?![\p{L}0-9])'
# Whole menu words heard as other words (Maccabi Dent, Pixel 06.12; the log review of 07.12, П1–П5, Igor's yes 07.12)
HEARD = [(re.compile(a), b) for a, b in [
    (_START + 'הענה כי שוש' + _AHEAD, 'אנא הקישו'),
    (_START + 'אנאקי שושיש' + _END, 'אנא הקישו 6'),
    (_START + 'הקיש הוא' + _AHEAD, 'הקישו'),
    (_START + 'ה-Q0' + _END, 'הקישו 0'),
    (_START + 'ה-Q שהוא 0' + _END, 'הקישו 0'),
    (_START + 'הכי שואפס' + _END, 'הקישו 0'),
]]


def _core(w): return w.strip(EDGE)
def _tail(w): return w[len(w.rstrip(EDGE)):]
def _number(w): return _core(w) in NUMBERS or TWO_DIGITS.fullmatch(_core(w)) is not None


def fix(text):
    for rx, to in HEARD: text = rx.sub(to, text)
    words = text.split(' '); out = list(words)
    for i, word in enumerate(words):
        core = _core(word)
        before_number = i + 1 < len(words) and _number(words[i + 1])
        joined = JOINED.fullmatch(core)
        press = core == 'הקישו'
        if core in PRESS or core in NEAR and before_number:
            out[i] = 'הקישו' + ('' if before_number else _tail(word)); press = True
        elif joined and (joined[1] in PRESS or joined[1] in NEAR) and _number(joined[2]):
            out[i] = f'הקישו-{joined[2]}' + _tail(word); press = True
        elif core in GLUED:
            out[i] = 'הקישו-' + GLUED[core] + _tail(word); press = True
        elif SIX.fullmatch(core):
            out[i] = 'הקישו-שש' + _tail(word); press = True
        elif core == 'להקי' and before_number:
            out[i] = 'להקיש'
        elif before_number and i > 0 and _core(words[i - 1]) in SPLIT.get(core, ()):
            out[i - 1], out[i] = 'אנא', 'הקישו'
        elif core in SPLIT_GLUED and i > 0 and _core(words[i - 1]) in SPLIT['ישו']:
            out[i - 1] = 'אנא'; out[i] = 'הקישו-' + SPLIT_GLUED[core] + _tail(word)
        if core in FOR:
            to, nxt = FOR[core]
            if i + 1 < len(words) and _core(words[i + 1]) == nxt: out[i] = word.replace(core, to)
        if press and i > 0 and _core(words[i - 1]) in PLEASE and out[i - 1] == words[i - 1]:
            out[i - 1] = 'אנא' + _tail(words[i - 1])
    for i, word in enumerate(out):
        core = _core(word)
        if i > 0 and core in DIGITS and _core(out[i - 1]) in VERBS:
            out[i] = word.replace(core, DIGITS[core])
        elif core.startswith('הקישו-') and core[6:] in DIGITS:
            out[i] = word.replace(core, 'הקישו-' + DIGITS[core[6:]])
    return ' '.join(out)


def button(words):
    """Whether the last of these words is the number of a menu button, with its subject before it."""
    said = fix(' '.join(words)).split(' ')
    if len(said) >= 3 and _number(said[-1]) and _core(said[-2]) in VERBS:
        return any(_core(w) not in ('אנא', 'יש', 'נא') for w in said[:-2])
    joined = re.fullmatch(r'הקישו-(\S+)', _core(said[-1]))
    return bool(joined and _number(joined[1]) and len(said) >= 2)


def number_awaited(text):
    """Whether this Hebrew ends right before a button number («…, אנא הקישו»)."""
    return _core(fix(text).split(' ')[-1]) in VERBS
