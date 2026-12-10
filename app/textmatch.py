"""Word handling and script matching.

Ported from the local prototype (comic.py and caption_score.py, November 2026),
where these rules gave the best results so far:
- match a running stream of heard words against nearby script lines;
- a forward move needs an identifying word (>= 3 letters, in at most 3 lines);
- big jumps (more than 4 lines) must be confirmed by a second match;
- old spellings such as drown'd count as drowned (elision).
"""
import re
from collections import Counter
from difflib import SequenceMatcher

WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*", re.UNICODE)
KEEP_D = {"i", "you", "he", "she", "we", "they", "it", "who", "that", "there"}


def words(text):
    return [w.lower().replace("’", "'") for w in WORD.findall(text or "")]


def elided_words(text):
    """Like words(), but drown'd = drowned. I'd, you'd... are left alone."""
    return [w if w.split("'")[0] in KEEP_D else re.sub(r"'d$", "ed", w) for w in words(text)]


def match_script(heard, lines, around, need=0.6, back=0, ahead=6, split=words):
    """Line number the heard words clearly belong to, or None.

    Needs at least 3 heard words, and `need` of them, in order in one nearby line.
    """
    hw = split(heard)
    if len(hw) < 3 or not lines:
        return None
    best, best_cover = None, 0.0
    for i in range(max(0, around - back), min(len(lines), around + ahead)):
        lw = split(lines[i])
        matched = sum(b.size for b in SequenceMatcher(None, hw, lw, autojunk=False).get_matching_blocks())
        cover = matched / len(hw)
        if matched >= 3 and cover > best_cover:
            best, best_cover = i, cover
    return best if best_cover >= need else None


class Identifier:
    """Words that identify a line: >= 3 letters, found in at most 3 lines."""

    def __init__(self, lines, split=words):
        vocab = [set(split(line)) for line in lines]
        freq = Counter(w for line in vocab for w in line)
        self.distinctive = [{w for w in line if len(w) >= 3 and freq[w] <= 3} for line in vocab]
        self.split = split

    def identifies(self, heard, target):
        return bool(set(self.split(heard)) & self.distinctive[target])


class WordHistoryMatcher:
    """Recent heard words (<= 3 pieces, <= 7.5 s, <= 60 words) aligned to one or two lines.

    Fresh words must support the result; old words alone never move the position.
    """

    def __init__(self, split=words, identifier=None):
        self.split = split
        self.identifier = identifier
        self.history = []

    def reset(self):
        self.history = []

    def match(self, fresh, lines, around, need=0.6, ahead=6, now=0.0):
        recent = self.split(fresh)[-60:]
        self.history = [(t, w) for t, w in self.history if 0 <= now - t <= 7.5][-2:]
        self.history.append((now, recent))
        while sum(len(w) for _, w in self.history) > 60:
            excess = sum(len(w) for _, w in self.history) - 60
            t, first = self.history[0]
            if len(first) <= excess:
                self.history.pop(0)
            else:
                self.history[0] = (t, first[excess:])
        if not recent:
            return None
        best = None
        for length in range(1, len(self.history) + 1):
            hw = [w for _, part in self.history[-length:] for w in part][-60:]
            newest = max(0, len(hw) - len(recent))
            for start in range(max(0, around - 1), min(len(lines), around + ahead)):
                for size in (1, 2):
                    stop = min(len(lines), start + size, around + ahead)
                    sw, positions = [], []
                    for cue in range(start, stop):
                        lw = self.split(lines[cue])
                        sw.extend(lw)
                        positions.extend([cue] * len(lw))
                    blocks = SequenceMatcher(None, hw, sw, autojunk=False).get_matching_blocks()
                    pairs = [(b.a + k, b.b + k) for b in blocks for k in range(b.size)]
                    current = [(a, b) for a, b in pairs if a >= newest]
                    if len(pairs) < 3 or len(pairs) / len(hw) < need or len(current) / len(recent) < need:
                        continue
                    target = max((positions[b] for _, b in current), default=-1)
                    if not around <= target < around + ahead:
                        continue
                    fresh_hits = sum(positions[b] == target for _, b in current)
                    if fresh_hits < (1 if target == around else 2):
                        continue
                    if self.identifier and target > around:
                        matched = " ".join(hw[a] for a, b in current if positions[b] == target)
                        if not self.identifier.identifies(matched, target):
                            continue
                    rank = (len(pairs) / len(hw), len(current) / len(recent), fresh_hits, -target)
                    if best is None or rank > best[0]:
                        best = (rank, target)
        return best[1] if best else None


class JumpCheck:
    """Hold a forward move of more than BIG lines until a second match confirms it.

    For RECOVER_S after an accepted big jump, two matches on nearby earlier lines
    move the position back.
    """
    BIG, CONFIRM_S, RECOVER_S, BACK_LIMIT = 4, 3.0, 20.0, 15

    def __init__(self):
        self.pending = None
        self.jumped_at = None
        self.behind = []

    def decide(self, result, around, anywhere, nwords, now):
        if self.pending and now - self.pending[1] > self.CONFIRM_S:
            self.pending = None
        if result is not None:
            self.behind = []
            if result - around <= self.BIG:
                self.pending = None
                return result, None
            if self.pending and self.pending[0] - 1 <= result <= self.pending[0] + self.BIG:
                self.pending = None
                self.jumped_at = now
                return result, "jump_confirmed"
            self.pending = (result, now)
            return None, "jump_held"
        recent_jump = self.jumped_at is not None and now - self.jumped_at <= self.RECOVER_S
        if recent_jump and anywhere is not None and around - self.BACK_LIMIT <= anywhere < around and nwords >= 4:
            if self.behind and 0 <= anywhere - self.behind[-1][0] <= self.BIG:
                self.behind = []
                self.jumped_at = None
                return anywhere, "recovered_back"
            self.behind = [(anywhere, now)]
            return None, "recovery_evidence"
        self.behind = []
        return None, None
