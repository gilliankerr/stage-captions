"""The live show: listening, following the script, AI guesses and phone updates."""
import asyncio
import inspect
import json
import logging
import re
import statistics
import time
from collections import deque

from .captions import language_name, line_names
from .follower import Follower, ScriptSplit

# AI guesses are off for everyone for now (10 December: "i don't want to offer AI guesses
# at all at this stage of the app. hide it for everyone including settings"). The code stays so it
# can come back; turning it back on needs the maintainer's decision.
AI_GUESSES_AVAILABLE = False
from .guesses import Segmenter, clean, clear_match, guess_rest, script_context, script_vocab
from .textmatch import words

log = logging.getLogger("show")
TICK_S = 0.3
# Forgotten captions stop by themselves (19 November: a demo kept running on silence
# unnoticed; "users will never remember the habit").
# Intermission (10 December: the show laptop is the stage manager's, nobody would press Start again
# after a 15-20 minute interval): after REST_AFTER_S with no words, the app stops sending sound to the
# speech service (nothing is charged) but keeps the laptop's sound link open and watches its level;
# when there is sound again it reconnects by itself. Phones keep showing the last line, "Live".
REST_AFTER_S = 3 * 60         # no words heard for this long: rest
WAKE_PEAK = 2000              # a 16-bit sample this loud counts as sound (quiet room noise is far below)
WAKE_CHUNKS = 3               # loud chunks within WAKE_WINDOW_S wake the speech service
WAKE_WINDOW_S = 1.0
SILENCE_STOP_S = 45 * 60      # no words heard for this long: captions stop (a forgotten laptop)
RUN_MAX_S = 4 * 60 * 60       # no run lasts longer than this (pre-show, a long play and an interval)


class Show:
    def __init__(self, store, speech, translator, pid=None, clock=time.monotonic):
        self.store = store
        self.speech = speech            # MistralRealtime or a test stand-in
        self.translator = translator
        self.clock = clock
        self.phones = set()
        self.seq = 0
        self.status, self.detail = "ready", ""
        self.production = None
        self.follower = None
        self.segmenter = Segmenter()
        self.script = None              # what the Script style shows now
        self.guess = None               # what AI guesses shows now
        self.manual = False             # a person is cueing (backup Next)
        self.ai_muted = False
        self.audio = None               # asyncio.Queue of PCM chunks while listening
        self.listen_task = None
        self.resting = False            # quiet for a while: speech service closed, waiting for sound
        self.waking = None              # the task reconnecting after a rest
        self.loud_times = deque(maxlen=WAKE_CHUNKS)
        self.tick_task = None
        self.guess_slots = asyncio.Semaphore(3)   # up to 3 model requests at once; pieces wait, never dropped
        self.guess_tasks = set()
        self.piece_no = 0               # number given to each heard piece, in order
        self.shown_no = 0               # newest piece shown (an older answer arriving late is not shown)
        self.ai_line = None             # uploaded line AI version last showed whole
        self.last_heard = ""
        self.guess_count = 0
        self.last_fresh = None
        self.listeners = set()      # setup and backup pages
        self.mt_times = deque(maxlen=200)   # seconds per translation, this run (for /api/timing)
        self.mt_failed = 0
        # Delay measurement, this run (for /api/timing only): seconds per stage.
        self.delays = {k: deque(maxlen=500) for k in ("listening", "script_app", "ai_app", "to_phone")}
        self.sent_at = {}           # seq -> (when published, "script" or "ai")
        self.fresh_since = None     # when the first word not yet followed arrived
        # Test record for the current run (server memory only, cleared at each Start, signed-in
        # page /api/heard): what the speech service sent and where the script moved.
        self.run_began = None
        self.run_wall = None
        self.heard_log = deque(maxlen=4000)   # (seconds since Start, new words)
        self.moves = deque(maxlen=2000)       # (seconds since Start, line, passed-over lines, action)
        self.runs = deque(maxlen=6)           # summaries of earlier runs, newest last
        self.load(pid)

    # ---------- production ----------
    def load(self, pid=None):
        pid = pid or self.store.settings().get("active")
        try:
            self.use_production(self.store.get(pid) if pid else None)
        except KeyError:
            self.use_production(None)

    def use_production(self, production):
        self.production = production
        lines = [l["text"].get(production["spoken"], "") for l in production["lines"]] if production else []
        self.lines = lines
        self.follower = Follower(lines) if lines else None
        self.words = ScriptSplit(words, lines)     # script lines split once (see script_context)
        self.vocab = script_vocab(lines)
        self.vocabs = {l["code"]: script_vocab([r["text"].get(l["code"], "") for r in production["lines"]])
                       for l in production["languages"]} if production else {}
        self.script = None
        self.guess = None
        self.manual = False
        self.publish()

    def bias(self):
        """Names and unusual words to help the speech service spell them."""
        if not self.production:
            return []
        terms = []
        spoken, names = self.production["spoken"], self.production.get("names", {})
        for l in self.production["lines"]:
            name = line_names(l, [spoken], names)[spoken]   # names as the actors say them
            if name and name not in terms:
                terms.append(name)
        for line in self.lines:
            for w in re.findall(r"(?<![.!?]\s)(?<!^)\b[A-ZÀ-Ý][\wÀ-ÿ'’-]{3,}", line):
                if w not in terms:
                    terms.append(w)
        return terms[:100]

    # ---------- listening ----------
    def listening(self):
        """Captions are running: listening now, or resting until there is sound again."""
        return self.resting or (self.listen_task is not None and not self.listen_task.done())

    async def start(self):
        if not self.production or not self.lines:
            raise RuntimeError("Choose a production with captions first.")
        if self.listening():
            return
        self.resting = False
        self.audio = asyncio.Queue(maxsize=200)
        if self.run_began is not None:
            self.runs.append(self.run_summary())
        self.run_began, self.run_wall = self.clock(), time.strftime("%H:%M")
        self.last_words = self.run_began
        self.run_filter = bool(self.store.settings().get("noise_filter"))   # as it was at this Start
        self.heard_log.clear()
        self.moves.clear()
        self.follower = Follower(self.lines)
        if self.script and not self.manual:
            self.follower.set_position(self.script["line"])
        self.segmenter = Segmenter()
        self.mt_times.clear()
        self.mt_failed = 0
        for d in self.delays.values():
            d.clear()
        self.set_status("starting", "")
        self._launch()
        if not self.tick_task or self.tick_task.done():
            self.tick_task = asyncio.create_task(self._tick())

    def _launch(self):
        extra = {}
        accepts = inspect.signature(self.speech.run).parameters
        if "on_delay" in accepts:
            extra["on_delay"] = self.delays["listening"].append
        if "noise_filter" in accepts:
            extra["noise_filter"] = bool(self.store.settings().get("noise_filter"))
        if "lines" in accepts:                  # try-it mode plays back the play's own lines
            extra["lines"] = list(self.lines[max(0, self.follower.current if self.follower else 0):])
        self.listen_task = asyncio.create_task(self.speech.run(
            self.audio, self.on_text, self._speech_status, self.production["spoken"], self.bias(), **extra))

    def _speech_status(self, status, detail=""):
        if self.resting and status == "stopped":
            return            # the speech service closed because we are resting: captions go on
        self.set_status(status, detail)

    async def _rest(self):
        """Quiet for REST_AFTER_S: close the speech service, keep everything else."""
        if self.resting or not self.listening():
            return
        self.resting = True
        log.info("resting: no words for %d s", REST_AFTER_S)
        if self.audio is not None:
            try:
                self.audio.put_nowait(None)
            except asyncio.QueueFull:
                pass
        task = self.listen_task
        if task:
            done, pending = await asyncio.wait({task}, timeout=5)
            for t in pending:
                t.cancel()
        self.audio = None
        self.loud_times.clear()
        self.publish()

    async def _wake(self):
        if not self.resting:
            return
        log.info("sound again: listening resumes")
        self.audio = asyncio.Queue(maxsize=200)
        self.last_words = self.clock()       # a fresh chance before resting again
        self.resting = False
        self._launch()
        self.publish()

    def feed(self, chunk):
        if self.resting:
            if self._loud(chunk) and not (self.waking and not self.waking.done()):
                self.waking = asyncio.ensure_future(self._wake())
            return
        if self.audio is None:
            return
        try:
            self.audio.put_nowait(chunk)
        except asyncio.QueueFull:   # never fall behind: drop the oldest sound
            try:
                self.audio.get_nowait()
                self.audio.put_nowait(chunk)
            except (asyncio.QueueEmpty, asyncio.QueueFull):
                pass

    def _loud(self, chunk):
        """True when loud chunks keep coming (WAKE_CHUNKS within WAKE_WINDOW_S)."""
        if len(chunk) < 2:
            return False
        samples = memoryview(chunk[: len(chunk) // 2 * 2]).cast("h")
        if max(abs(s) for s in samples[::8]) < WAKE_PEAK:
            return False
        now = self.clock()
        self.loud_times.append(now)
        return len(self.loud_times) == WAKE_CHUNKS and now - self.loud_times[0] <= WAKE_WINDOW_S

    def forgotten(self):
        """Why captions should stop by themselves, or None: nothing heard for 45 minutes, or the
        run has lasted 4 hours. The message is shown on the setup page."""
        if not self.listening() or self.run_began is None:
            return None
        now = self.clock()
        if now - self.run_began >= RUN_MAX_S:
            return "Captions stopped after 4 hours, the longest a run can last. Press Start captions to begin again."
        if now - getattr(self, "last_words", self.run_began) >= SILENCE_STOP_S:
            return "Captions stopped: nothing heard for 45 minutes. Press Start captions to begin again."
        return None

    async def stop(self, reason=""):
        self.resting = False
        if self.waking and not self.waking.done():
            self.waking.cancel()
        if self.audio is not None:
            try:
                self.audio.put_nowait(None)
            except asyncio.QueueFull:
                pass
        task, self.listen_task = self.listen_task, None
        if task:
            # wait (up to 5 s) for the last words; never let another stop() cancel this one
            done, pending = await asyncio.wait({task}, timeout=5)
            for t in pending:
                t.cancel()
        self.audio = None
        tick, self.tick_task = self.tick_task, None     # the timer only matters while listening
        if tick and not tick.done():
            tick.cancel()
        self.set_status("stopped", reason)    # reason: why captions stopped by themselves, for the setup page

    def set_status(self, status, detail=""):
        if (status, detail) != (self.status, self.detail):
            self.status, self.detail = status, detail
            self.publish()

    # ---------- heard words ----------
    def on_text(self, text):
        if text and text.strip():
            self.last_words = self.clock()
        if not text or not self.follower:
            return
        now = self.clock()
        if self.run_began is not None:
            self.heard_log.append((round(now - self.run_began, 2), text.strip()))
        self._tell_staff_heard(now)
        self.follower.add_text(text, now)
        self.last_fresh = now
        if self.fresh_since is None:
            self.fresh_since = now
        if self.follower.ready():
            self._follow(now)
        for piece in self.segmenter.add(text, now):
            self._queue_guess(piece)

    async def _tick(self):
        while True:
            await asyncio.sleep(TICK_S)
            now = self.clock()
            if (not self.resting and self.listen_task and not self.listen_task.done()
                    and self.run_began is not None and now - getattr(self, "last_words", now) >= REST_AFTER_S):
                asyncio.ensure_future(self._rest())
            if self.follower and self.follower.fresh and self.last_fresh and now - self.last_fresh >= 0.6:
                self._follow(now)
            for piece in self.segmenter.idle(now):
                self._queue_guess(piece)

    def _follow(self, now):
        since, self.fresh_since = self.fresh_since, None
        result = self.follower.update(now)
        if self.manual or not result or "line" not in result:
            return
        if since is not None:
            self.delays["script_app"].append(self.clock() - since)
        if self.run_began is not None:
            self.moves.append((round(now - self.run_began, 2), result["line"] + 1,
                               [k + 1 for k in result.get("skipped", [])], result.get("action")))
        self._show_line(result["line"], result.get("skipped", []), kind="script")

    def _names(self, line):
        """The line's character name in every language (falls back to the speaker column)."""
        return line_names(line, [l["code"] for l in self.production["languages"]], self.production.get("names", {}))

    def _show_line(self, n, skipped=(), kind=None):
        lines = self.production["lines"]
        self.script = {"line": n, "of": len(lines), "speaker": lines[n].get("speaker", ""),
                       "names": self._names(lines[n]),
                       "text": lines[n]["text"],
                       "before": [{"speaker": lines[k].get("speaker", ""),
                                   "names": self._names(lines[k]),
                                   "text": lines[k]["text"]} for k in skipped]}
        self.publish(kind)

    # ---------- AI guesses ----------
    def _queue_guess(self, piece):
        """Each heard piece: the whole uploaded line at once when it clearly matches;
        otherwise the language model, up to 3 at a time, newest answer shown."""
        if not AI_GUESSES_AVAILABLE or self.ai_muted or not self.store.settings().get("ai_offered", True) or not self.production:
            return
        spoken = self.production["spoken"]
        heard = clean(piece, spoken, self.vocab)
        if not heard or heard.lower() == self.last_heard:
            return
        self.last_heard = heard.lower()
        self.piece_no += 1
        n = self.piece_no
        current = self.follower.current if self.follower else -1
        # Already showing this whole line: a piece that is just more of it adds nothing.
        if self.ai_line is not None and clear_match(heard, self.lines, self.ai_line, None,
                                                    self.follower.split if self.follower else None) == self.ai_line:
            self.shown_no = max(self.shown_no, n)
            return
        line = clear_match(heard, self.lines, current, self.follower.identifier if self.follower else None,
                           self.follower.split if self.follower else None) if self.follower else None
        if line is not None:
            if line != self.ai_line:
                row = self.production["lines"][line]
                texts = {l["code"]: {"heard": row["text"].get(l["code"], ""), "guess": ""}
                         for l in self.production["languages"]}
                self.ai_line = line
                self._show_guess(n, piece, texts, written=True)
            else:
                self.shown_no = max(self.shown_no, n)
            return
        task = asyncio.ensure_future(self._model_guess(n, piece, heard, current))
        self.guess_tasks.add(task)
        task.add_done_callback(self.guess_tasks.discard)

    async def _model_guess(self, n, piece, heard, current):
        try:
            async with self.guess_slots:
                if n <= self.shown_no:
                    return          # a newer piece is already on the phones
                await self._one_guess(n, piece, heard, current)
        except Exception as problem:   # AI guesses must never stop the captions
            log.warning("guess failed: %s", problem)

    async def _one_guess(self, n, piece, heard, current):
        spoken = self.production["spoken"]
        guess, _ = guess_rest(heard, self.lines, max(0, current))
        codes = [l["code"] for l in self.production["languages"]]
        others = [c for c in codes if c != spoken]
        context = script_context(self.production, self.lines, current, heard, self.words)
        targets = codes if context else others   # with the uploaded text, the spoken line is corrected too
        texts = {spoken: {"heard": heard, "guess": guess}}
        translated = {}
        model = getattr(self.translator, "label", type(self.translator).__name__)
        began = self.clock()
        try:
            translated = await self.translator.translate({"heard": heard, "guess": guess}, spoken, targets,
                                                         context=context)
        except Exception as problem:
            self.mt_failed += 1
            log.warning("translation failed after %.2f s (%s): %s", self.clock() - began, model, problem)
        else:
            if others:
                took = self.clock() - began
                self.mt_times.append(took)
                log.info("translation took %.2f s (%s)", took, model)
        mine = translated.get(spoken)
        if mine and mine.get("heard"):
            texts[spoken] = {"heard": clean(mine["heard"], spoken, self.vocabs.get(spoken, set()), names=False) or heard,
                             "guess": clean(mine.get("guess", ""), spoken, self.vocabs.get(spoken, set()), names=False)}
        for code in others:
            t = translated.get(code)
            if t:
                vocab = self.vocabs.get(code, set())
                texts[code] = {"heard": clean(t["heard"], code, vocab, names=False) or heard,
                               "guess": clean(t["guess"], code, vocab, names=False),
                               "mt": True}
            else:
                texts[code] = {"heard": heard, "guess": guess, "untranslated": True}
        if n <= self.shown_no:
            return                  # arrived after a newer piece: never go backwards
        self.ai_line = None
        self._show_guess(n, piece, texts)

    def _show_guess(self, n, piece, texts, written=False):
        if self.ai_muted:
            return
        self.shown_no = n
        self.guess_count += 1
        self.guess = {"id": self.guess_count, "spoken": self.production["spoken"], "written": written,
                      "heard": {c: v["heard"] for c, v in texts.items()},
                      "guess": {c: v["guess"] for c, v in texts.items()},
                      "mt": [c for c, v in texts.items() if v.get("mt")],
                      "untranslated": [c for c, v in texts.items() if v.get("untranslated")]}
        began = getattr(piece, "began", None)
        if began is not None:
            self.delays["ai_app"].append(self.clock() - began)
        self.publish("ai")

    def mute(self, muted):
        self.ai_muted = bool(muted)
        if self.ai_muted:
            self.guess = None
        self.publish()

    # ---------- backup Next ----------
    def cue(self, action):
        if not self.production or not self.lines:
            return
        current = self.script["line"] if self.script else -1
        if action == "take":
            self.manual = True
        elif action == "handback":
            self.manual = False
            if self.follower:
                self.follower.set_position(current)
        elif action == "next":
            self.manual = True
            self._show_line(min(len(self.lines) - 1, current + 1))
        elif action == "back":
            self.manual = True
            if current > 0:
                self._show_line(current - 1)
        elif action == "pause":
            self.manual = True
            self.script = None
        self.publish()

    # ---------- phones ----------
    def snapshot(self, private=False):
        p = self.production
        settings = self.store.settings()
        snap = {
            "type": "state", "seq": self.seq, "status": self.status,
            "production": {"id": p["id"], "title": p["title"], "title_fr": p.get("title_fr", ""), "author": p.get("author", ""), "author_fr": p.get("author_fr", ""), "spoken": p["spoken"],
                           "languages": p["languages"]} if p else None,
            "ai_offered": AI_GUESSES_AVAILABLE and bool(settings.get("ai_offered", True)) and not self.ai_muted,
            "script": self.script, "guess": self.guess, "paused": self.manual and self.script is None,
        }
        if private:
            snap.update(detail=self.detail, manual=self.manual, ai_muted=self.ai_muted, phones=len(self.phones),
                        listening=self.listening(), human_enabled=bool(settings.get("human_enabled")),
                        next_line=self._next_line(), heard_recent=self.heard_recent(), resting=self.resting)
        return snap

    def run_summary(self):
        """One run in a few numbers (for comparing runs on /api/timing)."""
        shown = {m[1] for m in self.moves} | {k for m in self.moves for k in m[2]}
        last = self.heard_log[-1][0] if self.heard_log else 0
        return {"started": self.run_wall, "seconds": round(last),
                "noise_filter": getattr(self, "run_filter", False),
                "words_heard": sum(len(t.split()) for _, t in self.heard_log),
                "line_moves": len(self.moves), "lines_shown": len(shown),
                "furthest_line": max(shown) if shown else 0}

    def record(self):
        """The current run's test record, for /api/heard (signed in)."""
        return {"run": self.run_summary() if self.run_began is not None else None,
                "heard": list(self.heard_log), "moves": list(self.moves)}

    def timing(self):
        """Translation times and delays for this run. Shown only at /api/timing, never on staff screens."""
        t = sorted(self.mt_times)
        def s(x):
            return round(x, 2) if x is not None else None

        def stats(values):
            v = sorted(values)
            if not v:
                return {"count": 0, "typical_s": None, "slow_1_in_10_s": None}
            return {"count": len(v), "typical_s": s(statistics.median(v)),
                    "slow_1_in_10_s": s(v[int(len(v) * 0.9)]) if len(v) >= 10 else None}

        d = {k: stats(v) for k, v in self.delays.items()}

        def total(stage):
            parts = [d["listening"]["typical_s"], d[stage]["typical_s"], d["to_phone"]["typical_s"]]
            return s(sum(parts)) if all(p is not None for p in parts) else None
        return {"runs": list(self.runs) + ([dict(self.run_summary(), current=True)] if self.run_began else []),
                "model": getattr(self.translator, "label", type(self.translator).__name__),
                "done": len(t), "failed": self.mt_failed,
                "last_s": s(self.mt_times[-1] if t else None),
                "typical_s": s(statistics.median(t) if t else None),
                "slow_1_in_10_s": s(t[int(len(t) * 0.9)] if len(t) >= 10 else None),
                "slowest_s": s(t[-1] if t else None),
                "delay": {
                    "about": "Seconds. listening: sound reaches the server -> words back from the speech "
                             "service. script_app / ai_app: words reach the app -> sent to phones (AI: from "
                             "the first word of each piece). to_phone: sent -> shown on a phone (half the "
                             "round trip). Not counted: sound travelling from the show computer to the "
                             "server (usually a fraction of a second).",
                    "stages": d,
                    "total_typical_script_s": total("script_app"),
                    "total_typical_ai_s": total("ai_app")}}

    def _next_line(self):
        if not self.production or not self.lines:
            return None
        n = (self.script["line"] + 1) if self.script else 0
        if n >= len(self.lines):
            return None
        l = self.production["lines"][n]
        return {"line": n, "speaker": l.get("speaker", ""), "names": self._names(l),
                "text": l["text"]}

    def ack(self, seq):
        """A phone says it has shown update `seq` (measurement only; never trusted for anything else)."""
        sent = self.sent_at.get(seq)
        if sent:
            self.delays["to_phone"].append((self.clock() - sent[0]) / 2)   # half the round trip

    def _tell_staff_heard(self, now):
        """Setup pages show the last words heard (staff only; phones never get them).
        Without AI guesses nothing else carries them (10 December: "Hearing: nothing yet"
        while captions moved). At most about once a second."""
        if now - getattr(self, "_staff_heard_at", -1e9) < 1.0:
            return
        self._staff_heard_at = now
        for listener in list(self.listeners):
            listener()

    def heard_recent(self, words=12):
        out = []
        for _, piece in reversed(self.heard_log):
            out[:0] = piece.split()
            if len(out) >= words:
                break
        return " ".join(out[-words:])

    def publish(self, kind=None):
        self.seq += 1
        if kind:
            self.sent_at[self.seq] = (self.clock(), kind)
            if len(self.sent_at) > 100:
                self.sent_at.pop(min(self.sent_at))
        message = json.dumps(self.snapshot(), ensure_ascii=False)
        for ws in list(self.phones):
            if ws.closed:
                self.phones.discard(ws)
                continue
            asyncio.ensure_future(self._send(ws, message))
        for listener in list(self.listeners):
            listener()

    async def _send(self, ws, message):
        try:
            await ws.send_str(message)
        except Exception:
            self.phones.discard(ws)
