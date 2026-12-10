"""Follow the performance: turn a stream of heard words into script positions.

The speech service sends text that only ever grows (it never rewrites earlier
words). Each update looks at the words heard in the last WINDOW_S seconds (like
the 4-second rolling window that worked best locally) plus a short history of
fresh words, and moves forward only on clear evidence. No clock or guess ever
advances the captions.
"""
import time
import unicodedata
from difflib import SequenceMatcher, get_close_matches

from .textmatch import (Identifier, JumpCheck, WordHistoryMatcher, elided_words, match_script, words)


def plain(word):
    """Lower case without accents: a speech service often drops or changes them."""
    return "".join(c for c in unicodedata.normalize("NFD", word.lower()) if unicodedata.category(c) != "Mn")


def plain_split(split):
    return lambda text: [plain(w) for w in split(text)]


class ScriptSplit:
    """Splits text into plain words, remembering the result for each script line.

    Script lines are split many times a second while captions run; splitting each one
    once, when captions start, keeps the server quick (about three times faster on a
    long play). Heard words are split fresh each time."""

    def __init__(self, split, lines):
        self.split = split
        self.known = {}
        for line in lines:
            if line not in self.known:
                self.known[line] = split(line)

    def __call__(self, text):
        known = self.known.get(text)
        return list(known) if known is not None else self.split(text)

WINDOW_S = 4.0
MAX_WINDOW_WORDS = 30
LOOK_AHEAD = 4           # lines ahead that may be shown on 2 heard words (see _short_line)
CATCH_UP = 4             # lines passed over (often short ones) shown above the new line
# Finding our place: when nothing is shown yet (captions started partway into the
# play) or nothing has matched for LOST_S seconds, search the whole script. Move
# only when two matches, LOST_CONFIRM_S apart at most and each with an identifying
# word, agree on the same spot, and the second rests on at least 3 newly heard words.
LOST_S = 10.0
LOST_CONFIRM_S = 12.0
LOST_MIN_WORDS = 5


class Follower:
    def __init__(self, lines, elision=True, clock=time.monotonic):
        self.lines = list(lines)
        self.split = ScriptSplit(plain_split(elided_words if elision else words), self.lines)
        # Script words, to put right a heard word that is a sound or an ending off (poor sound).
        self.vocab = sorted({w for line in self.lines for w in self.split(line)})
        self._vocab_set = set(self.vocab)
        self._near = {}
        self.identifier = Identifier(self.lines, self.split)
        self.history = WordHistoryMatcher(self.split, self.identifier)
        self.jump = JumpCheck()
        self.clock = clock
        self.heard = []          # [(time, word)] recent words only
        self.fresh = []          # words since the last update
        self.current = -1        # last line shown (-1 = none yet)
        self.misses = 0
        self.last_match = None   # time of the last line matched near the position
        self.place = None        # (line, time) first whole-script match, awaiting a second

    def set_position(self, line):
        """Used by the backup operator (Next/Back) and when handing back."""
        self.current = max(-1, min(len(self.lines) - 1, line))
        self.history.reset()
        self.jump = JumpCheck()
        self.misses = 0
        self.last_match = None
        self.place = None

    def nearest(self, w):
        """The script word a heard word most likely is (same if none is close)."""
        p = plain(w)
        if p in self._vocab_set or len(p) < 4:
            return p
        if p not in self._near:
            close = get_close_matches(p, self.vocab, n=1, cutoff=0.8)
            self._near[p] = close[0] if close else p
            if len(self._near) > 5000:
                self._near.clear()
        return self._near[p]

    def add_text(self, text, now=None):
        now = self.clock() if now is None else now
        for w in (self.nearest(x) for x in words(text)):
            self.heard.append((now, w))
            self.fresh.append(w)
        self.heard = [(t, w) for t, w in self.heard if now - t <= WINDOW_S][-MAX_WINDOW_WORDS:]

    def ready(self):
        return len(self.fresh) >= 2

    def update(self, now=None):
        """Returns a dict describing a new line, {"keep": True}, or None."""
        now = self.clock() if now is None else now
        if not self.fresh or not self.lines:
            return None
        window = " ".join(w for _, w in self.heard)
        fresh = " ".join(self.fresh)
        self.fresh = []
        around = max(0, self.current)
        ahead = 6 if self.misses < 3 else 20   # widen the search after a few misses
        result = match_script(window, self.lines, around, need=0.6, back=0, ahead=ahead, split=self.split)
        if result is not None and result > around and not self.identifier.identifies(window, result):
            result = None
        history = self.history.match(fresh, self.lines, around, need=0.6, ahead=ahead, now=now)
        if history is not None and (result is None or history > result):
            result = history
        anywhere = match_script(window, self.lines, 0, need=0.6, back=0, ahead=len(self.lines), split=self.split)
        if result is None and self.current >= 0:
            result = self._short_line(window)
        if self.current < 0 and result is not None and result != anywhere:
            result = None   # first caption: the opening lines must also be the best match in the whole play
        result, action = self.jump.decide(result, around, anywhere, len(self.split(window)), now)
        if result is None:
            self.misses += 1
            if self.last_match is None:
                self.last_match = now
            found = self._find_place(anywhere, window, around, ahead, now)
            if found is None:
                return None
            self._move_to(found)
            return {"line": found, "skipped": [], "action": "found_place"}
        self.misses = 0
        self.last_match = now
        self.place = None
        if result <= self.current and action != "recovered_back":
            return {"keep": True}
        gap = result - self.current - 1
        skipped = list(range(self.current + 1, result)) if self.current >= 0 and 1 <= gap <= CATCH_UP else []
        self.current = result
        return {"line": result, "skipped": skipped, "action": action}

    def _short_line(self, window):
        """Poor sound and quick exchanges: a line just ahead may be shown on less evidence
        than the usual match. At least 2 of its words heard just now, in order, one of them a
        word that identifies the line. For a line more than one ahead (up to LOOK_AHEAD), both
        words must have 3 or more letters and the identifying word 4 or more, so a little word
        such as "à" or "dis" cannot cause a jump. Tuned on a real recorded Molière run, 18 November."""
        recent = self.split(window)[-6:]
        if len(recent) < 2:
            return None
        for target in range(self.current + 1, min(len(self.lines), self.current + 1 + LOOK_AHEAD)):
            lw = self.split(self.lines[target])
            blocks = SequenceMatcher(None, recent, lw, autojunk=False).get_matching_blocks()
            matched = [recent[b.a + k] for b in blocks for k in range(b.size)]
            if len(matched) < 2:
                continue
            further = target > self.current + 1
            if further and sum(len(w) >= 3 for w in matched) < 2:
                continue
            if any(w in self.identifier.distinctive[target] and (not further or len(w) >= 4) for w in matched):
                return target
        return None

    def lost(self, now):
        """Nothing shown yet, or nothing matched near the position for LOST_S."""
        return self.current < 0 or (self.last_match is not None and now - self.last_match >= LOST_S)

    def _find_place(self, anywhere, window, around, ahead, now):
        if not self.lost(now) or anywhere is None:
            return None
        if around <= anywhere < around + ahead and self.current >= 0:
            return None   # already searched there; the usual rules apply
        if len(self.split(window)) < LOST_MIN_WORDS or not self.identifier.identifies(window, anywhere):
            return None
        if self.place and now - self.place[1] <= LOST_CONFIRM_S and self.place[0] <= anywhere <= self.place[0] + 4:
            new_words = sum(1 for t, _ in self.heard if t > self.place[1])
            if new_words >= 3 and anywhere != self.current:
                self.place = None
                return anywhere
            return None
        self.place = (anywhere, now)
        return None

    def _move_to(self, line):
        self.set_position(line)
        self.last_match = None
