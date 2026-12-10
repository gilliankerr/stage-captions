import asyncio
import base64

from aiohttp import web

from app.speech import OpenRouterWindows, wav_bytes

SCRIPT = "qui a laissé ce parapluie rouge dans ma cuisine ce n'est pas moi je le jure".split()


async def test_rolling_clips_become_a_growing_word_stream(aiohttp_server):
    calls = []

    async def transcribe(request):
        body = await request.json()
        assert body["language"] == "fr" and body["input_audio"]["format"] == "wav"
        assert base64.b64decode(body["input_audio"]["data"])[:4] == b"RIFF"
        n = len(calls)
        calls.append(n)
        start = max(0, n * 2 - 4)           # each clip overlaps the last one
        return web.json_response({"text": " ".join(SCRIPT[start:n * 2 + 2])})

    app = web.Application()
    app.router.add_post("/api/v1/audio/transcriptions", transcribe)
    server = await aiohttp_server(app)
    speech = OpenRouterWindows("key", "test/model")
    speech.url = str(server.make_url("/api/v1/audio/transcriptions"))
    queue, heard, statuses = asyncio.Queue(), [], []
    task = asyncio.create_task(speech.run(queue, heard.append, lambda s, d: statuses.append(s), "fr", []))
    loud = (b"\x00\x10" * 1600)               # 0.1 s of steady sound
    for _ in range(60):                       # 6 seconds
        await queue.put(loud)
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.3)
    await queue.put(None)
    await task
    words = "".join(heard).split()
    assert words == SCRIPT[:len(words)] and len(words) >= 8, words
    assert statuses[0] == "listening" and statuses[-1] == "stopped"


def test_wav_header():
    w = wav_bytes(b"\x00\x00" * 10)
    assert w[:4] == b"RIFF" and w[8:12] == b"WAVE" and len(w) == 44 + 20


async def test_translation_asks_for_least_thinking_when_a_model_must_think(aiohttp_server):
    from app.translate import OpenRouterTranslator
    bodies = []

    async def chat(request):
        body = await request.json()
        bodies.append(body)
        if body["reasoning"].get("enabled") is False:
            return web.json_response({"error": {"message": "Reasoning is mandatory for this endpoint and cannot be disabled."}}, status=400)
        return web.json_response({"choices": [{"message": {"content": '{"fr": {"heard": "Bonjour", "guess": ""}}'}}]})

    app = web.Application()
    app.router.add_post("/chat", chat)
    server = await aiohttp_server(app)
    tr = OpenRouterTranslator("key", "google/thinks")
    tr.url = str(server.make_url("/chat"))
    for _ in range(2):
        out = await tr.translate({"heard": "Hello", "guess": ""}, "en", ["fr"])
        assert out == {"fr": {"heard": "Bonjour", "guess": ""}}
    await tr.close()
    assert len(bodies) == 3                      # one refusal, then remembered
    assert bodies[-1]["reasoning"] == {"effort": "minimal", "exclude": True} and bodies[-1]["max_tokens"] == 1200
