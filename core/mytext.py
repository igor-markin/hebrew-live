"""Gender rules for my Russian phrase translated into Hebrew (T-734 Direction B).

Ported from tirgum-live-android (formerly hebrew-live-mobile) `live/MyText.kt` (removed in fe62e30, the 0.22-0.31 voice path) with its tests:
  feminine(he)   - said to a woman: «אתה» -> «את» and the verb/adjective right after it to the feminine
  me(he, gender) - my own forms after «אני»/«הייתי»: masculine for a man, feminine for a woman
  label / cut_label - the address put in front before translation and cut after («גברתי,» / «אדוני,»)
"""
import re

YOU_PREFIXES = ["", "ו", "ש", "כש", "וכש", "שכש"]
SKIP = {"לא", "גם", "כבר", "עדיין", "פשוט", "באמת", "ממש", "רק", "עוד", "אפילו", "בטח", "גברתי"}
NOT_FUTURE = {"תמיד", "תודה", "תוך", "תחת", "תור", "תוכנית", "תשובה", "תחנה", "תקופה", "תמונה"}
PRESENT = {
    "יכול": "יכולה", "צריך": "צריכה", "רוצה": "רוצה", "יודע": "יודעת", "מבין": "מבינה", "בטוח": "בטוחה",
    "צודק": "צודקת", "מוכן": "מוכנה", "שומע": "שומעת", "רואה": "רואה", "חושב": "חושבת", "זוכר": "זוכרת",
    "עובד": "עובדת", "גר": "גרה", "מדבר": "מדברת", "מקבל": "מקבלת", "שמח": "שמחה", "עסוק": "עסוקה",
    "פנוי": "פנויה", "מעוניין": "מעוניינת", "מסכים": "מסכימה", "מכיר": "מכירה", "אוהב": "אוהבת",
    "הולך": "הולכת", "בא": "באה", "נמצא": "נמצאת", "חוזר": "חוזרת", "מתקשר": "מתקשרת", "שואל": "שואלת",
    "מחכה": "מחכה", "עושה": "עושה", "מרגיש": "מרגישה", "יכל": "יכלה",
    "מתחבר": "מתחברת", "מצטער": "מצטערת", "משלם": "משלמת", "מזמין": "מזמינה", "מסביר": "מסבירה",
    "כותב": "כותבת", "יושב": "יושבת", "מחפש": "מחפשת", "מבקש": "מבקשת", "מנסה": "מנסה",
    "מתכוון": "מתכוונת", "מטפל": "מטפלת", "מגיע": "מגיעה", "מודה": "מודה",
    "מתעניין": "מתעניינת", "מעדיף": "מעדיפה", "מבטל": "מבטלת", "מאשר": "מאשרת", "שולח": "שולחת",
    "מקווה": "מקווה", "חייב": "חייבת", "זקוק": "זקוקה", "נוסע": "נוסעת", "מתלונן": "מתלוננת",
    "מחליף": "מחליפה", "מזכיר": "מזכירה", "מבקר": "מבקרת", "מטלפן": "מטלפנת", "ממתין": "ממתינה",
}
MASCULINE = {v: k for k, v in PRESENT.items() if k != v}
ME = {"אני", "ואני", "שאני", "הייתי", "והייתי", "שהייתי"}
LABEL = re.compile(r"^(?:גברתי|אדוני|גברת)\s*[,:.]?\s*")


def parts(token):
    letters = [i for i, c in enumerate(token) if c.isalpha()]
    if not letters:
        return token, "", ""
    a, b = letters[0], letters[-1]
    return token[:a], token[a:b + 1], token[b + 1:]


def future(word):
    if len(word) < 3 or word[0] != "ת" or word[-1] in "יוםןת" or word in NOT_FUTURE:
        return None
    return word[:-1] + "י" if word[-1] == "ה" else word + "י"


def feminine(hebrew):
    words = hebrew.split(" ")
    for i in range(len(words)):
        lead, core, tail = parts(words[i])
        prefix = next((p for p in YOU_PREFIXES if core == p + "אתה"), None)
        if prefix is None:
            continue
        words[i] = lead + prefix + "את" + tail
        j = i + 1
        while j < len(words) and j <= i + 3:
            l, c, t = parts(words[j])
            if c in SKIP:
                j += 1; continue
            fem = PRESENT.get(c) or future(c)
            if fem is not None:
                words[j] = l + fem + t
            break
    return " ".join(words)


def _me_as(hebrew, forms):
    words = hebrew.split(" ")
    for i in range(len(words)):
        if parts(words[i])[1] not in ME:
            continue
        j = i + 1
        while j < len(words) and j <= i + 3:
            l, c, t = parts(words[j])
            if c in SKIP:
                j += 1; continue
            if c in forms:
                words[j] = l + forms[c] + t
            break
    return " ".join(words)


def me(hebrew, gender):
    """My own forms for the speaker of `gender` ("f" a woman; else a man)."""
    return _me_as(hebrew, PRESENT if gender == "f" else MASCULINE)


def cut_label(hebrew):
    m = LABEL.match(hebrew.strip())
    if not m:
        return None
    rest = hebrew.strip()[m.end():].strip()
    return rest or None


def test():
    eq = lambda a, b: (a == b) or (_ for _ in ()).throw(AssertionError(f"{a!r} != {b!r}"))
    eq(cut_label("גברתי, את יכולה להתקשר אליי מחר?"), "את יכולה להתקשר אליי מחר?")
    eq(cut_label("אדוני, חכה רגע, אני אבדוק."), "חכה רגע, אני אבדוק.")
    eq(cut_label("את יכולה להתקשר אליי מחר?"), None)
    eq(cut_label("גברתי,"), None)
    eq(feminine("אני יכול לדבר רוסית ואתה תשמע הכל בעברית."), "אני יכול לדבר רוסית ואת תשמעי הכל בעברית.")
    eq(feminine("ועכשיו שאומרים לך שאתה בעברית אתה יכול לשמוע הכל ברוסית"), "ועכשיו שאומרים לך שאת בעברית את יכולה לשמוע הכל ברוסית")
    eq(feminine("אני אבוא בחמש, ואתה תחכה לי בכניסה."), "אני אבוא בחמש, ואת תחכי לי בכניסה.")
    eq(feminine("ואתה אפילו לא יכול ללחוץ"), "ואת אפילו לא יכולה ללחוץ")
    eq(feminine("אתה בטוח?"), "את בטוחה?")
    eq(feminine("אני יכול לבוא מחר."), "אני יכול לבוא מחר.")
    eq(feminine("אתה תמיד צודקת"), "את תמיד צודקת")
    eq(feminine("את יכולה להתקשר אליי מחר?"), "את יכולה להתקשר אליי מחר?")
    eq(me("הייתי צריכה להגיד", "m"), "הייתי צריך להגיד")
    eq(me("אני יכול לבוא", "f"), "אני יכולה לבוא")
    eq(me("אני לא יודע", "f"), "אני לא יודעת")
    return "ok"


if __name__ == "__main__":
    print(test())
