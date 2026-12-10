"""AI guesses: what the AI hears, cleaned, plus its guess at how the line ends.

Ported from the local prototype (comic.py). Labelled "AI version · may differ from
the script"; never an access service. Since 18 November the language model sees the
nearby uploaded lines and their uploaded translations ("it should be based
on the script but make room for variations"), so it follows the text and keeps what
the speaker really changed.
Swearing and slurs are blocked in English and French unless the script itself
uses the word; probable names not in the script, long numbers and links are
replaced. Nothing is recorded.
"""
import re
from difflib import SequenceMatcher

from .textmatch import WORD, match_script, words

CONTEXT_BEFORE, CONTEXT_AFTER = 3, 8

# Words never shown, unless the script itself uses them (Shakespeare says
# "hell" and "damn'd"). Whole words only. Prefixes catch variants.
BLOCK_EN = {
    "fuck", "fucks", "fucked", "fucker", "fucking", "shit", "shits", "shitty", "bullshit",
    "cunt", "cunts", "cock", "cocks", "dick", "dicks", "piss", "pissed", "bitch", "bitches",
    "bastard", "bastards", "whore", "whores", "slut", "sluts", "twat", "arse", "arsehole",
    "ass", "asshole", "assholes", "damn", "goddamn", "crap", "tits", "prick", "wanker",
    "nigger", "niggers", "nigga", "faggot", "faggots", "fag", "fags", "retard", "retarded",
    "spic", "kike", "chink", "tranny", "dyke", "wetback", "paki", "gook", "sex", "porn",
}
BLOCK_EN_PREFIX = ("fuck", "shit", "wank", "bollock", "motherf", "cocksuck", "dickhead")
# French-only list: some of these are ordinary English words ("bite", "con").
BLOCK_FR = {
    "putain", "merde", "connard", "connards", "connasse", "salope", "salopes", "pute",
    "putes", "encule", "enculé", "enculés", "nique", "niquer", "bordel", "con", "cons",
    "conne", "chier", "bite", "pédé", "pede", "nègre", "negre", "bougnoule", "tapette",
    "gouine", "salaud", "salauds", "foutre", "branleur", "sexe",
}
BLOCK_FR_PREFIX = ("enculé", "encule", "niqu", "couill", "emmerd")

SAY_NOT = {"en": "[the AI chose not to say]", "fr": "[l’IA préfère ne pas le dire]"}
SOMEONE = {"en": "[someone]", "fr": "[quelqu’un]"}
NUMBER = {"en": "[a number]", "fr": "[un nombre]"}
LINK = {"en": "[a link]", "fr": "[un lien]"}
# Capitalised words that are not personal names.
ALLOW_CAPS = {"i", "god", "mr", "mrs", "ms", "dr", "sir", "madam", "lady", "lord", "o", "oh",
              "monsieur", "madame", "mademoiselle", "dieu", "english", "french", "ok", "okay"}

LINKS = re.compile(r"\S+@\S+|https?://\S+|www\.\S+|\b[\w-]+\.(?:org|com|net|ca|fr|io)\b", re.I)
DIGITS = re.compile(r"\d[\d\s\-().,/]*\d|\d")


def script_vocab(lines):
    vocab = set()
    for line in lines:
        vocab.update(words(line))
    return vocab


def _blocked(word: str, lang: str) -> bool:
    w = word.lower().replace("’", "'")
    if w in BLOCK_EN or w.startswith(BLOCK_EN_PREFIX):
        return True
    return lang == "fr" and (w in BLOCK_FR or w.startswith(BLOCK_FR_PREFIX))


def clean(text: str, lang: str, vocab: set, names: bool = True) -> str:
    """Remove bad language, personal names, numbers and links.

    names=False keeps capitalised words (used for translations: names were
    already removed from the heard text before translating)."""
    lang = lang if lang in SAY_NOT else "en"
    text = LINKS.sub(LINK[lang], text or "")
    text = DIGITS.sub(lambda m: NUMBER[lang] if sum(c.isdigit() for c in m.group()) >= 3 else m.group(), text)

    def word(m):
        w = m.group()
        low = w.lower().replace("’", "'")
        if low in vocab:            # the script says it, so the actors may say it
            return w
        if _blocked(w, lang):
            return SAY_NOT[lang]
        before = text[:m.start()].rstrip()
        sentence_start = not before or before[-1] in ".!?…:;\"«»—-[("
        if names and w[0].isupper() and not sentence_start and low not in ALLOW_CAPS:
            return SOMEONE[lang]    # probably a name nobody wrote into the script
        return w

    text = WORD.sub(word, text)
    for token in list(SAY_NOT.values()) + list(SOMEONE.values()) + list(NUMBER.values()):
        text = re.sub(r"(?:%s[\s,]*){2,}" % re.escape(token), token + " ", text)
    return re.sub(r"\s+", " ", text).strip()


def guess_rest(heard: str, lines, around: int):
    """The AI's guess at how the line ends, from the script near where we are.

    Returns (guess, kind). kind is "finish" when the last words heard were
    found in a script line, "next" when it simply jumps to an upcoming line.
    """
    heard_words = words(heard)
    if not lines:
        return "", ""
    lo, hi = max(0, around - 1), min(len(lines), around + 7)
    for n in (4, 3, 2):
        if len(heard_words) < n:
            continue
        tail = heard_words[-n:]
        for i in range(lo, hi):
            original = WORD.findall(lines[i])
            lw = [w.lower().replace("’", "'") for w in original]
            for j in range(len(lw) - n + 1):
                if lw[j:j + n] == tail and j + n < len(lw):
                    rest = original[j + n:]
                    return " ".join(rest[:14]), "finish"
    # No jumping to an upcoming line: in testing (11 November), the same future
    # words repeated were confusing. Guess only when the heard words fit a line.
    return "", ""



def clear_match(heard, lines, current, identifier=None, split=words):
    """The uploaded line the heard words clearly come from, or None (then the model decides).

    Clear means: at least 5 heard words, near the script position, all in order in one
    line except at most one heard word (a recognition slip), and at most one line word
    skipped in between (no real change by the speaker). A later line also needs an
    identifying word, so repeated phrases ("Amen", a refrain) do not jump ahead."""
    hw = split(heard)
    if len(hw) < 5 or current < 0 or not lines:
        return None
    best = None
    for i in range(max(0, current - 1), min(len(lines), current + 4)):
        lw = split(lines[i])
        blocks = [b for b in SequenceMatcher(None, hw, lw, autojunk=False).get_matching_blocks() if b.size]
        matched = sum(b.size for b in blocks)
        if matched < 5 or len(hw) - matched > 1:
            continue
        span = blocks[-1].b + blocks[-1].size - blocks[0].b
        if span - matched > 1:
            continue
        if i > current and identifier is not None and not identifier.identifies(heard, i):
            continue
        rank = (matched / len(hw), -abs(i - current))
        if best is None or rank > best[0]:
            best = (rank, i)
    return best[1] if best else None


class Piece(str):
    """A piece of heard text that remembers when its first word arrived."""
    began = None


def _piece(text, began):
    p = Piece(text)
    p.began = began
    return p


class Segmenter:
    """Cut the growing heard text into short pieces for AI guesses.

    A piece ends at sentence punctuation, after MAX_WORDS words, or when
    PAUSE_S passes with no new words.
    """
    MAX_WORDS, PAUSE_S = 8, 0.7    # shorter pieces reach phones sooner (18 November)

    def __init__(self):
        self.buffer = ""
        self.last = None
        self.began = None       # when the first word now in the buffer arrived

    def add(self, text, now):
        if not self.buffer.strip():
            self.began = now
        self.buffer += text
        self.last = now
        pieces = []
        while True:
            m = re.search(r"[.!?…;:]+[\"»”’)]*\s", self.buffer)
            if not m:
                break
            piece, self.buffer = self.buffer[:m.end()], self.buffer[m.end():]
            if words(piece):
                pieces.append(_piece(piece.strip(), self.began))
            self.began = now
        if len(words(self.buffer)) >= self.MAX_WORDS:
            pieces.append(_piece(self.buffer.strip(), self.began))
            self.buffer = ""
        return pieces

    def idle(self, now):
        if self.buffer.strip() and self.last is not None and now - self.last >= self.PAUSE_S:
            piece, self.buffer = self.buffer.strip(), ""
            return [_piece(piece, self.began)] if words(piece) else []
        return []


def script_context(production, lines, current, heard, split=words):
    """Nearby uploaded lines, every language, for the language model.

    Around the script position; before a position is found, around the line the
    heard words best fit anywhere in the text (or the start)."""
    if not production or not production.get("lines"):
        return []
    around = current
    if around < 0:
        around = match_script(heard, lines, 0, need=0.5, ahead=len(lines), split=split) or 0
    rows = production["lines"]
    codes = [l["code"] for l in production["languages"]]
    out = []
    for i in range(max(0, around - CONTEXT_BEFORE), min(len(rows), around + CONTEXT_AFTER + 1)):
        row = {"line": i + 1, "speaker": rows[i].get("speaker", "")}
        row.update({c: rows[i]["text"].get(c, "") for c in codes})
        out.append(row)
    return out
