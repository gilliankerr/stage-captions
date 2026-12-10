"""Link to the streaming speech service (Mistral realtime transcription).

Audio arrives from the setup page as 16 kHz, 16-bit mono PCM. It is passed on
to the service and never stored. The service sends back text that only grows.
"""
import asyncio
import base64
import time
import json
import logging

import aiohttp

log = logging.getLogger("speech")


class WordJoiner:
    """Mistral sends pieces of words ("v", "ives"). Pass on whole words only, so the
    script follower and the setup page see "vives" (10 December: "flam me" on the
    setup page). A word still open is sent after a short pause or at the end."""

    def __init__(self, on_text):
        self.on_text = on_text
        self.pending = ""

    def add(self, text):
        self.pending += text
        cut = max(self.pending.rfind(" "), self.pending.rfind("\n"))
        if cut > 0:
            done, self.pending = self.pending[:cut], self.pending[cut:]
            if done.strip():
                self.on_text(done)

    def flush(self):
        if self.pending.strip():
            self.on_text(self.pending)
        self.pending = ""


class MistralRealtime:
    def __init__(self, api_key, model, host="api.mistral.ai", delay_ms=480):
        self.api_key = api_key
        self.model = model
        self.host = host
        self.delay_ms = delay_ms

    async def run(self, audio_queue, on_text, on_status, language, bias):
        """Stream audio from audio_queue until it yields None. Reconnects if the link drops."""
        url = f"wss://{self.host}/v1/audio/transcriptions/realtime?model={self.model}"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        session_cfg = {"audio_format": {"encoding": "pcm_s16le", "sample_rate": 16000},
                       "target_streaming_delay_ms": self.delay_ms, "language": language,
                       "context_bias": bias[:100]}
        finished = False
        failures = 0
        async with aiohttp.ClientSession() as http:
            while not finished:
                try:
                    async with http.ws_connect(url, headers=headers, heartbeat=20) as ws:
                        first = await ws.receive_json(timeout=15)
                        if first.get("type") != "session.created":
                            raise RuntimeError(f"unexpected first message: {first.get('type')}")
                        await ws.send_json({"type": "session.update", "session": session_cfg})
                        on_status("listening", "")
                        failures = 0

                        async def pump():
                            while True:
                                chunk = await audio_queue.get()
                                if chunk is None:
                                    await ws.send_json({"type": "input_audio.end"})
                                    return True
                                await ws.send_json({"type": "input_audio.append",
                                                    "audio": base64.b64encode(chunk).decode()})

                        sender = asyncio.create_task(pump())
                        joiner = WordJoiner(on_text)
                        try:
                            while True:
                                try:
                                    msg = await ws.receive(timeout=0.6)
                                except asyncio.TimeoutError:
                                    joiner.flush()          # a pause: the last word is complete
                                    continue
                                if msg.type != aiohttp.WSMsgType.TEXT:
                                    if msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                                        break
                                    continue
                                event = json.loads(msg.data)
                                kind = event.get("type")
                                if kind == "transcription.text.delta":
                                    joiner.add(event.get("text", ""))
                                elif kind == "transcription.done":
                                    joiner.flush()
                                    finished = True
                                    break
                                elif kind == "error":
                                    err = event.get("error") or {}
                                    raise RuntimeError(f"{err.get('code', '')} {err.get('message', '')}".strip())
                        finally:
                            joiner.flush()
                            if sender.done() and not sender.cancelled() and sender.exception() is None:
                                finished = finished or bool(sender.result())
                            else:
                                sender.cancel()
                except asyncio.CancelledError:
                    raise
                except Exception as problem:  # report, wait, and reconnect
                    failures += 1
                    log.warning("speech link problem: %s", problem)
                    on_status("reconnecting", str(problem)[:160])
                    if failures >= 5:
                        on_status("failed", str(problem)[:160])
                        return
                    await asyncio.sleep(min(2 * failures, 8))
        on_status("stopped", "")


class ScriptReplay:
    """Try-it mode only (TRY_IT=1): no listening at all. Plays back the play's own lines, a few
    words at a time at a speaking pace, so someone trying the app sees captions move with no speech
    account (10 December: "i agree with 1"). Never used unless TRY_IT=1 is set on purpose."""

    WORDS, GAP_S, LINE_GAP_S = 3, 0.9, 1.6

    async def run(self, audio_queue, on_text, on_status, language, bias, lines=()):
        on_status("listening", "")

        async def drain():
            while await audio_queue.get() is not None:
                pass

        stopper = asyncio.ensure_future(drain())
        try:
            await asyncio.sleep(2)
            for line in lines:
                ws = line.split()
                for k in range(0, len(ws), self.WORDS):
                    if stopper.done():
                        return
                    on_text(" ".join(ws[k:k + self.WORDS]) + " ")
                    await asyncio.sleep(self.GAP_S)
                await asyncio.sleep(self.LINE_GAP_S)
            await stopper            # the end of the scene: wait for Stop
        finally:
            stopper.cancel()
            on_status("stopped", "")


class TextReplay:
    """Test stand-in: plays prepared text instead of listening (no audio, no service)."""

    def __init__(self, pieces, gap=0.3):
        self.pieces = list(pieces)
        self.gap = gap

    async def run(self, audio_queue, on_text, on_status, language, bias):
        on_status("listening", "")
        for piece in self.pieces:
            if not audio_queue.empty() and audio_queue.get_nowait() is None:
                break
            on_text(piece)
            await asyncio.sleep(self.gap)
        on_status("stopped", "")


class NewWords:
    """Turn ElevenLabs' changing partial text into words that are new.

    Partial text may still change; committed text is final for that segment.
    Only words beyond what was already passed on are sent, so the follower
    sees a stream that only grows.
    """

    def __init__(self):
        self.sent = []
        self.times = []         # when each sent word was first passed on (for delay measurement)
        self.last_times = []    # the same for the segment just committed

    def partial(self, text, at=None):
        return self._extend(text.split(), at)

    def committed(self, text, at=None):
        new = self._extend(text.split(), at)
        self.last_times = self.times
        self.sent, self.times = [], []          # the next segment starts fresh
        return new

    def _extend(self, now, at=None):
        at = time.monotonic() if at is None else at
        same = 0
        for a, b in zip(self.sent, now):
            if a.strip(".,!?;:«»\"'").lower() != b.strip(".,!?;:«»\"'").lower():
                break
            same += 1
        if same < len(self.sent):
            # Earlier words were revised. Pass on only the revised tail if it is longer
            # than what was sent; never repeat the whole segment.
            if len(now) <= len(self.sent):
                return ""
            same = len(self.sent)
        new = now[same:]
        self.sent = self.sent[:same] + new if same == len(self.sent) else now
        self.times = self.times[:same] + [at] * len(new)
        return (" ".join(new) + " ") if new else ""


def word_delays(stamped, first_seen, marks):
    """Seconds from each word's sound reaching this server to its text being passed on.

    stamped: ElevenLabs words with "end" (seconds of audio since the connection began);
    first_seen: when each word of the segment was first passed on, in order;
    marks: (seconds of audio sent, when sent)."""
    import bisect
    ends = [m[0] for m in marks]
    out = []
    spoken = [w for w in stamped if w.get("type", "word") == "word" and w.get("end") is not None]
    for w, seen in zip(spoken, first_seen):
        k = bisect.bisect_left(ends, float(w["end"]))
        if k >= len(marks):
            continue
        d = seen - marks[k][1]
        if -1.0 <= d <= 15.0:       # ignore impossible values (revised or misaligned words)
            out.append(d)
    return out


class ElevenLabsRealtime:
    """ElevenLabs Scribe live transcription (model scribe_v3_live by default)."""

    def __init__(self, api_key, model="scribe_v3_live", host="api.elevenlabs.io", keyterms=True,
                 zero_retention=False):
        self.api_key = api_key
        self.model = model
        self.host = host
        self.keyterms = keyterms
        self.zero_retention = zero_retention

    def url(self, language, bias, noise_filter=False):
        from urllib.parse import urlencode
        params = [("model_id", self.model), ("audio_format", "pcm_16000"), ("language_code", language),
                  ("commit_strategy", "vad"), ("include_timestamps", "true")]
        if noise_filter:    # Settings: "Filter background noise" (ElevenLabs filter_background_audio)
            params.append(("filter_background_audio", "true"))
        if self.zero_retention:
            params.append(("enable_logging", "false"))
        if self.keyterms:
            for term in [t for t in bias if len(t) <= 20][:50]:
                params.append(("keyterms", term))
        return f"wss://{self.host}/v1/speech-to-text/realtime?" + urlencode(params)

    async def run(self, audio_queue, on_text, on_status, language, bias, on_delay=None, noise_filter=False):
        """on_delay(seconds): for each committed word, time from its sound reaching this
        server to its text being passed on (word timestamps; for /api/timing only)."""
        headers = {"xi-api-key": self.api_key}
        finished = False
        failures = 0
        async with aiohttp.ClientSession() as http:
            while not finished:
                words = NewWords()
                marks = []          # (seconds of audio sent, when sent) for this connection
                try:
                    async with http.ws_connect(self.url(language, bias, noise_filter), headers=headers, heartbeat=20) as ws:
                        first = await ws.receive_json(timeout=15)
                        if first.get("message_type") != "session_started":
                            raise RuntimeError(f"{first.get('message_type')}: {first.get('error', '')}")
                        on_status("listening", "")
                        failures = 0

                        async def pump():
                            while True:
                                chunk = await audio_queue.get()
                                if chunk is None:
                                    await ws.send_json({"message_type": "input_audio_chunk", "audio_base_64": "",
                                                        "commit": True, "sample_rate": 16000})
                                    await asyncio.sleep(1.5)   # let the last words arrive
                                    await ws.close()
                                    return True
                                await ws.send_json({"message_type": "input_audio_chunk",
                                                    "audio_base_64": base64.b64encode(chunk).decode(),
                                                    "commit": False, "sample_rate": 16000})
                                sent_s = (marks[-1][0] if marks else 0.0) + len(chunk) / 32000
                                marks.append((sent_s, time.monotonic()))
                                if len(marks) > 4000:
                                    del marks[:1000]

                        sender = asyncio.create_task(pump())
                        try:
                            async for msg in ws:
                                if msg.type != aiohttp.WSMsgType.TEXT:
                                    if msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                                        break
                                    continue
                                event = json.loads(msg.data)
                                kind = event.get("message_type", "")
                                if kind == "partial_transcript":
                                    text = words.partial(event.get("text", ""))
                                    if text:
                                        on_text(text)
                                elif kind == "committed_transcript":
                                    text = words.committed(event.get("text", ""))
                                    if text:
                                        on_text(text)
                                elif kind == "committed_transcript_with_timestamps":
                                    if on_delay:
                                        for d in word_delays(event.get("words") or [], words.last_times, marks):
                                            on_delay(d)
                                elif kind in ("warning", "session_started") or kind.startswith("committed_"):
                                    continue
                                elif kind in ("insufficient_audio_activity", "commit_throttled"):
                                    continue
                                elif kind:
                                    raise RuntimeError(f"{kind}: {event.get('error', '')}".strip(": "))
                        finally:
                            if sender.done() and not sender.cancelled() and sender.exception() is None:
                                finished = bool(sender.result())
                            else:
                                sender.cancel()
                    if not finished:
                        on_status("reconnecting", "The listening service closed the connection.")
                        await asyncio.sleep(1)
                except asyncio.CancelledError:
                    raise
                except Exception as problem:
                    if "auth" in str(problem) or "quota" in str(problem) or "unaccepted_terms" in str(problem):
                        on_status("failed", str(problem)[:160])
                        return
                    failures += 1
                    log.warning("speech link problem: %s", problem)
                    on_status("reconnecting", str(problem)[:160])
                    if failures >= 5:
                        on_status("failed", str(problem)[:160])
                        return
                    await asyncio.sleep(min(2 * failures, 8))
        on_status("stopped", "")


def wav_bytes(pcm, rate=16000):
    """16-bit mono PCM wrapped as a WAV file."""
    import struct
    return (b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " +
            struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16) + b"data" + struct.pack("<I", len(pcm)) + pcm)


def _norm(word):
    return word.strip(".,!?;:«»\"'“”’…()[]").lower()


class OverlapText:
    """Rolling clips overlap, so each result repeats earlier words. Pass on only new words."""

    def __init__(self, keep=40):
        self.tail = []
        self.keep = keep

    def new_words(self, text):
        words = text.split()
        if not words:
            return ""
        best = 0
        tail = [_norm(w) for w in self.tail]
        head = [_norm(w) for w in words]
        # largest k where the end of what was sent equals the start of this clip
        for k in range(min(len(tail), len(head)), 0, -1):
            if tail[-k:] == head[:k]:
                best = k
                break
        if best == 0:
            # the clip's start may be cut mid-word: allow the overlap to begin a word or two in
            for skip in (1, 2):
                for k in range(min(len(tail), len(head) - skip), 1, -1):
                    if tail[-k:] == head[skip:skip + k]:
                        best = skip + k
                        break
                if best:
                    break
        if best == 0 and set(head) <= set(tail):
            return ""   # nothing new heard
        new = words[best:]
        self.tail = (self.tail + new)[-self.keep:]
        return (" ".join(new) + " ") if new else ""


class OpenRouterWindows:
    """Speech to text through OpenRouter: a 4-second clip every second.

    OpenRouter transcribes one clip per request (no continuous stream), so this
    is the rolling-window method from the local prototype, done online.
    """
    WINDOW_S, HOP_S, FIRST_S, MAX_IN_FLIGHT, TIMEOUT_S = 4.0, 1.0, 1.5, 3, 6.0
    QUIET_RMS = 60   # skip clips that are almost silent

    def __init__(self, api_key, model="nvidia/nemotron-3.5-asr-streaming-multilingual-0.6b"):
        self.api_key = api_key
        self.model = model
        self.url = "https://openrouter.ai/api/v1/audio/transcriptions"

    async def run(self, audio_queue, on_text, on_status, language, bias):
        import array
        import math
        rate = 16000
        buf = bytearray()
        received = 0.0          # seconds of sound received
        next_at = self.FIRST_S
        seq, applied = 0, -1
        overlap = OverlapText()
        failures = 0
        in_flight = set()
        results = {}

        async def transcribe(n, clip, http):
            nonlocal failures
            body = {"model": self.model, "language": language,
                    "input_audio": {"data": base64.b64encode(wav_bytes(clip)).decode(), "format": "wav"},
                    "provider": {"data_collection": "deny"}}
            try:
                async with http.post(self.url, json=body, timeout=aiohttp.ClientTimeout(total=self.TIMEOUT_S),
                                     headers={"Authorization": f"Bearer {self.api_key}"}) as r:
                    if r.status in (401, 402, 403):
                        on_status("failed", f"OpenRouter refused the request ({r.status}): check the key and credit.")
                        results[n] = None
                        return
                    r.raise_for_status()
                    data = await r.json()
                results[n] = data.get("text", "")
                if failures:
                    failures = 0
                    on_status("listening", "")
            except asyncio.CancelledError:
                raise
            except Exception as problem:
                failures += 1
                results[n] = None
                log.warning("clip %s failed: %s", n, problem)
                if failures >= 3:
                    on_status("reconnecting", "The listening service is not answering. Still trying.")

        def deliver():
            nonlocal applied
            for late in [n for n in results if n <= applied]:
                results.pop(late)   # arrived after newer clips were used
            while applied + 1 in results:
                applied += 1
                text = results.pop(applied)
                if text:
                    new = overlap.new_words(text)
                    if new:
                        on_text(new)
            # a slow clip must not hold up newer ones for long
            if results and min(results) > applied + 1 and len(results) >= self.MAX_IN_FLIGHT:
                applied = min(results) - 1
                deliver()

        on_status("listening", "")
        async with aiohttp.ClientSession() as http:
            while True:
                chunk = await audio_queue.get()
                if chunk is None:
                    break
                buf.extend(chunk)
                received += len(chunk) / 2 / rate
                keep = int(self.WINDOW_S * rate) * 2
                if len(buf) > keep:
                    del buf[:len(buf) - keep]
                for task in [t for t in in_flight if t.done()]:
                    in_flight.discard(task)
                deliver()
                if received < next_at:
                    continue
                next_at = received + self.HOP_S
                samples = array.array("h", bytes(buf))
                rms = math.sqrt(sum(s * s for s in samples) / max(1, len(samples)))
                if rms < self.QUIET_RMS:
                    continue
                if len(in_flight) >= self.MAX_IN_FLIGHT:
                    continue   # keep up: skip this clip rather than fall behind
                task = asyncio.create_task(transcribe(seq, bytes(buf), http))
                task.add_done_callback(lambda _t: deliver())
                in_flight.add(task)
                seq += 1
            for task in in_flight:
                task.cancel()
        on_status("stopped", "")
