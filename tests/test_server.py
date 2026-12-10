import asyncio
import csv
import json
from pathlib import Path

import aiohttp
import pytest

from app.main import make_app
from app.speech import TextReplay

FIX = Path(__file__).parent / "fixtures"
PASSWORD = "test-password-123"


class FakeTranslator:
    contexts = []

    async def translate(self, texts, source, targets, context=None):
        FakeTranslator.contexts.append((source, list(targets), context))
        return {t: {"heard": f"[{t}] {texts['heard']}", "guess": f"[{t}] {texts['guess']}" if texts["guess"] else ""}
                for t in targets}

    async def close(self):
        pass


def replay():
    rows = list(csv.DictReader(open(FIX / "sample-play.csv", encoding="utf-8-sig")))
    pieces = []
    for r in rows[:12]:
        ws = r["Français"].split()
        pieces += [" ".join(ws[k:k + 3]) + " " for k in range(0, len(ws), 3)]
    return TextReplay(pieces, gap=0.02)


@pytest.fixture
async def client(aiohttp_client, tmp_path, monkeypatch):
    monkeypatch.setenv("INSECURE_COOKIES", "1")
    app = make_app(str(tmp_path), PASSWORD, speech=replay(), translator=FakeTranslator(), public="https://captions.example")
    return await aiohttp_client(app)


async def sign_in(client):
    r = await client.post("/login", data={"username": "admin", "password": PASSWORD, "next": "/setup"}, allow_redirects=False)
    assert r.status == 302 and r.headers["Location"] == "/setup"


async def add_sample(client):
    p = await (await client.post("/api/productions", json={"title": "La Soupe aux poireaux", "spoken": "fr",
                                                            "youtube": "https://www.youtube.com/watch?v=7G_iILjcTVY"})).json()
    form = aiohttp.FormData()
    form.add_field("file", (FIX / "sample-play.csv").read_bytes(), filename="m.csv")
    check = await (await client.post(f"/api/productions/{p['id']}/check", data=form)).json()
    assert check["ok"] and check["token"]
    saved = await (await client.post(f"/api/productions/{p['id']}/save", json={"token": check["token"]})).json()
    assert saved["count"] == 30
    assert (await client.post("/api/active", json={"id": p["id"]})).status == 200
    return p


async def test_private_pages_need_sign_in(client):
    for path in ("/setup", "/setup/captions", "/next"):
        r = await client.get(path, allow_redirects=False)
        assert r.status == 302 and r.headers["Location"].startswith("/login")
    assert (await client.get("/api/overview")).status == 401
    assert (await client.get("/api/timing")).status == 401
    assert (await client.post("/api/active", json={"id": "x"})).status == 401
    r = await client.post("/login", data={"username": "admin", "password": "wrong", "next": "/setup"}, allow_redirects=False)
    assert "wrong=1" in r.headers["Location"]


async def test_phone_page_and_qr_are_public(client):
    assert (await client.get("/")).status == 200
    assert "Quick start" in await (await client.get("/help")).text()
    qr = await client.get("/qr.svg")
    assert qr.status == 200 and "<svg" in await qr.text()
    assert await (await client.get("/plays")).json() == []          # nothing to choose yet
    await sign_in(client)
    p = await add_sample(client)
    assert (await client.get(f"/p/{p['id']}")).status == 200
    assert (await client.get(f"/qr.svg?p={p['id']}")).status == 200
    assert (await client.get("/qr.svg?p=nope")).status == 404
    state = await (await client.get(f"/state?p={p['id']}")).json()
    assert state["type"] == "state" and "detail" not in state   # no private details
    assert [x["id"] for x in await (await client.get("/plays")).json()] == [p["id"]]


async def test_refused_upload_keeps_old_captions(client):
    await sign_in(client)
    p = await add_sample(client)
    form = aiohttp.FormData()
    form.add_field("file", "speaker,English\nA,Hello\nB,\n".encode(), filename="t.csv")   # a line missing
    check = await (await client.post(f"/api/productions/{p['id']}/check", data=form)).json()
    assert not check["ok"] and check["token"] is None
    assert (await client.post(f"/api/productions/{p['id']}/save", json={"token": None})).status == 400
    detail = await (await client.get(f"/api/productions/{p['id']}")).json()
    assert len(detail["lines"]) == 30


async def test_live_run_reaches_phones(client, monkeypatch):
    from app import show
    monkeypatch.setattr(show, "AI_GUESSES_AVAILABLE", True)   # off in the app for now; the code still works
    await sign_in(client)
    await add_sample(client)
    await client.post("/api/settings", json={"ai_offered": True})
    phone = await client.ws_connect("/ws")
    first = json.loads((await phone.receive()).data)
    assert first["production"]["languages"][1]["code"] == "en"
    audio = await client.ws_connect("/ws/audio")
    await audio.send_bytes(b"\x00\x00" * 1600)
    seen_lines, guesses, written = set(), 0, 0
    english = {r["English"] for r in csv.DictReader(open(FIX / "sample-play.csv", encoding="utf-8-sig"))}
    end = asyncio.get_event_loop().time() + 5
    while asyncio.get_event_loop().time() < end:
        try:
            msg = await asyncio.wait_for(phone.receive(), 0.5)
        except asyncio.TimeoutError:
            continue
        s = json.loads(msg.data)
        await phone.send_str(json.dumps({"shown": s["seq"]}))
        if s.get("script"):
            seen_lines.add(s["script"]["line"])
            assert s["script"]["text"]["en"] and s["script"]["text"]["fr"]
        if s.get("guess"):
            guesses += 1
            g = s["guess"]
            if g["written"]:
                written += 1     # clear match: the whole uploaded line, no model
                assert g["heard"]["en"] in english and not g["mt"]
            else:
                assert g["heard"]["en"].startswith("[en]")
        if s["status"] == "stopped" and seen_lines:
            break
    await audio.close()
    await phone.close()
    assert len(seen_lines) >= 8, seen_lines
    assert guesses >= 1 and written >= 1
    # AI guesses send the nearby uploaded lines, every language, and ask for the spoken one too
    source, targets, context = FakeTranslator.contexts[-1]
    assert source == "fr" and set(targets) == {"fr", "en"}
    assert context and all(row["fr"] and row["en"] for row in context) and len(context) <= 12
    timing = list((await (await client.get("/api/timing")).json()).values())
    assert timing and timing[0]["done"] >= 1 and timing[0]["failed"] == 0 and timing[0]["typical_s"] is not None
    run = timing[0]["runs"][-1]
    assert run["current"] and run["words_heard"] > 50 and run["lines_shown"] >= 8
    rec = await (await client.get("/api/heard")).json()
    assert rec["heard"] and rec["moves"] and rec["moves"][0][1] >= 1
    stages = timing[0]["delay"]["stages"]
    assert stages["script_app"]["count"] >= 8 and stages["ai_app"]["count"] >= 1
    assert stages["to_phone"]["count"] >= 1 and stages["to_phone"]["typical_s"] < 1


async def test_backup_next_only_when_turned_on(client):
    await sign_in(client)
    await add_sample(client)
    assert (await client.post("/api/cue", json={"action": "next"})).status == 403
    await client.post("/api/settings", json={"human_enabled": True})
    for _ in range(3):
        assert (await client.post("/api/cue", json={"action": "next"})).status == 200
    ov = await (await client.get("/api/overview")).json()
    assert ov["show"]["manual"] and ov["show"]["script"]["line"] == 2
    await client.post("/api/cue", json={"action": "back"})
    await client.post("/api/cue", json={"action": "handback"})
    ov = await (await client.get("/api/overview")).json()
    assert not ov["show"]["manual"] and ov["show"]["script"]["line"] == 1


async def test_post_from_other_site_is_refused(client):
    await sign_in(client)
    r = await client.post("/api/settings", json={"ai_offered": False}, headers={"Origin": "https://evil.example"})
    assert r.status == 403


async def upload(client, pid, text):
    form = aiohttp.FormData()
    form.add_field("file", text.encode("utf-8"), filename="t.csv")
    return await (await client.post(f"/api/productions/{pid}/check", data=form)).json()


async def test_character_names_come_from_the_table(client):
    """21 November: staff prepare the tables, so names go beside each language there."""
    await sign_in(client)
    p = await add_sample(client)
    pid = p["id"]
    assert (await client.post(f"/api/productions/{pid}/names", json={"names": {}})).status in (404, 405)
    table = ("speaker Français,Français,speaker English,English,speaker 中文,中文\n"
             "Le Capitaine,L'Illyrie madame,Captain,This is Illyria lady,船长,这是伊利里亚\n"
             "Viola,Et que ferais-je en Illyrie,Viola,And what should I do in Illyria,薇奥拉,我在伊利里亚做什么\n"
             "Le Capitaine,Je suis né ici,The Captain,I was born here,,我生在这里\n")
    check = await upload(client, pid, table)
    assert check["ok"]
    assert check["characters"] == [{"speaker": "Le Capitaine", "names": {"fr": "Le Capitaine", "en": "Captain", "zh": "船长"}},
                                   {"speaker": "Viola", "names": {"fr": "Viola", "en": "Viola", "zh": "薇奥拉"}}]
    notes = " ".join(check["notes"])
    assert "中文: no character name on line 3" in notes                  # missing: noted, not blocking
    assert "Le Capitaine has more than one name (Captain, The Captain)" in notes
    await client.post(f"/api/productions/{pid}/save", json={"token": check["token"]})
    await client.get(f"/state?p={pid}")
    show = client.server.app["shows"][pid]
    assert "Le Capitaine" in show.bias()                                 # actors speak French: French name is the hint
    await client.post("/api/settings", json={"human_enabled": True})
    await client.post("/api/active", json={"id": pid})
    names = []
    for _ in range(3):
        await client.post("/api/cue", json={"action": "next"})
        names.append(show.snapshot()["script"]["names"])
    assert names[0] == {"fr": "Le Capitaine", "en": "Captain", "zh": "船长"}
    assert names[2] == {"fr": "Le Capitaine", "en": "The Captain", "zh": "Le Capitaine"}  # never made up


async def test_old_typed_names_last_until_the_next_upload(client):
    await sign_in(client)
    p = await add_sample(client)
    pid = p["id"]
    store = client.server.app["store"]
    store.update(pid, names={"Le boulanger": {"en": "The baker"}})      # typed before 21 November
    await client.get(f"/state?p={pid}")
    show = client.server.app["shows"][pid]
    show.use_production(store.get(pid))
    await client.post("/api/settings", json={"human_enabled": True})
    for _ in range(26):
        await client.post("/api/cue", json={"action": "next"})
    script = show.snapshot()["script"]
    assert script["speaker"] == "Le boulanger" and script["names"] == {"fr": "Le boulanger", "en": "The baker"}
    check = await upload(client, pid, (FIX / "sample-play.csv").read_text(encoding="utf-8"))
    await client.post(f"/api/productions/{pid}/save", json={"token": check["token"]})
    assert store.get(pid)["names"] == {}


async def test_template_passes_the_check(client):
    await sign_in(client)
    p = await add_sample(client)
    text = await (await client.get("/setup/template.csv")).text()
    check = await upload(client, p["id"], text)
    assert check["ok"] and not check["notes"]
    assert check["lines"][0]["names"] == {"fr": "Le Capitaine", "en": "The Captain"}


async def test_author_in_french_and_english(client):
    await sign_in(client)
    p = await (await client.post("/api/productions", json={"title": "The Imaginary Invalid", "title_fr": "Le Malade imaginaire",
                                                           "author": "Moliere", "author_fr": "Molière"})).json()
    assert (p["author"], p["author_fr"]) == ("Moliere", "Molière")
    await client.post(f"/api/productions/{p['id']}", json={"author_fr": ""})
    detail = await (await client.get(f"/api/productions/{p['id']}")).json()
    assert (detail["author"], detail["author_fr"]) == ("Moliere", "")
    listed = [x for x in await (await client.get("/plays")).json() if x["id"] == p["id"]]
    assert listed == []                                                  # no captions yet: not offered to phones


async def test_two_productions_run_at_once(client):
    await sign_in(client)
    a = await add_sample(client)
    b = await add_sample(client)
    assert a["id"] != b["id"]
    phone_a = await client.ws_connect(f"/ws?p={a['id']}")
    phone_b = await client.ws_connect(f"/ws?p={b['id']}")
    audio_a = await client.ws_connect(f"/ws/audio?p={a['id']}")
    audio_b = await client.ws_connect(f"/ws/audio?p={b['id']}")
    # a second device for the same production is refused; other productions are not affected
    with pytest.raises(aiohttp.WSServerHandshakeError):
        await client.ws_connect(f"/ws/audio?p={a['id']}")
    seen = {a["id"]: set(), b["id"]: set()}
    end = asyncio.get_event_loop().time() + 5
    for phone in (phone_a, phone_b):
        while asyncio.get_event_loop().time() < end:
            try:
                msg = await asyncio.wait_for(phone.receive(), 0.5)
            except asyncio.TimeoutError:
                continue
            s = json.loads(msg.data)
            if s.get("script"):
                seen[s["production"]["id"]].add(s["script"]["line"])
            if len(seen[s["production"]["id"]]) >= 5:
                break
    ov = await (await client.get("/api/overview")).json()
    assert set(ov["running"]) == {a["id"], b["id"]}
    for ws in (audio_a, audio_b, phone_a, phone_b):
        await ws.close()
    assert len(seen[a["id"]]) >= 5 and len(seen[b["id"]]) >= 5, seen


async def test_translation_model_can_be_switched_in_settings(aiohttp_client, tmp_path, monkeypatch, aiohttp_server):
    from aiohttp import web
    from app.translate import OpenRouterTranslator
    seen = []

    async def chat(request):
        body = await request.json()
        seen.append(body["model"])
        if body["model"] == "nobody/missing":
            return web.json_response({"error": {"message": "No endpoints found"}}, status=404)
        return web.json_response({"choices": [{"message": {"content": '{"fr": {"heard": "Bonjour", "guess": ""}, "en": {"heard": "Hello", "guess": ""}}'}}]})

    fake = web.Application()
    fake.router.add_post("/chat", chat)
    server = await aiohttp_server(fake)
    url = str(server.make_url("/chat"))
    monkeypatch.setattr(OpenRouterTranslator, "__init__", lambda self, key, model="m": (
        setattr(self, "api_key", key), setattr(self, "model", model), setattr(self, "url", url),
        setattr(self, "_http", None), setattr(self, "extra", {}), setattr(self, "label", model), setattr(self, "least_thinking", {}), setattr(self, "must_think", set())) and None)
    monkeypatch.setenv("INSECURE_COOKIES", "1")
    monkeypatch.setenv("TRANSLATE_MODEL", "google/default-model")
    tr = OpenRouterTranslator("k", "google/default-model")
    client = await aiohttp_client(make_app(str(tmp_path), PASSWORD, speech=replay(), translator=tr,
                                           public="https://captions.example"))
    await sign_in(client)
    ov = await (await client.get("/api/overview")).json()
    assert ov["translation"] == {"service": "openrouter", "model": "google/default-model", "default": "google/default-model"}
    r = await (await client.post("/api/try-translation", json={"model": "anthropic/claude-haiku-5.5"})).json()
    assert r["ok"] and [x["to"] for x in r["results"]] == ["Bonjour", "Hello"]
    assert tr.model == "google/default-model"                  # trying does not change the setting
    r = await (await client.post("/api/try-translation", json={"model": "nobody/missing"})).json()
    assert not r["ok"] and "404" in r["problem"]
    assert (await client.post("/api/settings", json={"translate_model": "bad name"})).status == 400
    await client.post("/api/settings", json={"translate_model": "anthropic/claude-haiku-5.5"})
    assert tr.model == "anthropic/claude-haiku-5.5" and tr.label == "OpenRouter: anthropic/claude-haiku-5.5"
    await client.post("/api/settings", json={"translate_model": ""})
    assert tr.model == "google/default-model"                  # blank goes back to the server default


async def test_compare_page_needs_sign_in(client):
    assert (await client.get("/api/compare")).status == 401
    await sign_in(client)
    assert (await client.get("/api/compare")).status == 409   # no OpenRouter key in tests


async def test_pages_and_scripts_are_never_stale(client):
    for path in ("/", "/static/phone.js", "/static/setup.js", "/help"):
        r = await client.get(path)
        assert r.status == 200 and r.headers["Cache-Control"] in ("no-cache", "no-store"), path


async def test_noise_filter_setting_reaches_the_speech_service(client):
    from app.speech import ElevenLabsRealtime
    await sign_in(client)
    assert (await (await client.post("/api/settings", json={"noise_filter": True})).json())["noise_filter"] is True
    url = ElevenLabsRealtime("k").url("fr", [], noise_filter=True)
    assert "filter_background_audio=true" in url
    assert "filter_background_audio" not in ElevenLabsRealtime("k").url("fr", [])


async def test_heard_record_needs_sign_in(client):
    assert (await client.get("/api/heard")).status == 401


class Listener:
    """Stand-in speech service that listens until the sound ends (no text)."""

    async def run(self, audio_queue, on_text, on_status, language, bias):
        on_status("listening", "")
        while await audio_queue.get() is not None:
            pass
        on_status("stopped", "")


async def test_sound_link_can_reconnect(aiohttp_client, tmp_path, monkeypatch):
    """A dropped sound link (internet blink, server restart) does not stop captions at once:
    the setup page reconnects and the same run carries on. Stop ends captions at once."""
    import app.main as main
    monkeypatch.setenv("INSECURE_COOKIES", "1")
    monkeypatch.setattr(main, "AUDIO_GRACE_S", 0.3)
    monkeypatch.setattr(main, "AUDIO_SILENT_S", 0.2)
    client = await aiohttp_client(make_app(str(tmp_path), PASSWORD, speech=Listener(), translator=FakeTranslator()))
    await sign_in(client)
    p = await add_sample(client)
    audio = await client.ws_connect("/ws/audio")
    await audio.send_bytes(b"\x00\x00" * 1600)
    await asyncio.sleep(0.05)
    show = client.server.app["shows"][p["id"]]
    began = show.run_began
    assert show.listening()
    await audio.close(code=1006)                  # dropped, not Stop
    await asyncio.sleep(0.05)
    assert show.listening()                       # still running while it reconnects
    audio = await client.ws_connect("/ws/audio")
    await asyncio.sleep(0.5)                      # longer than the grace time
    assert show.listening() and show.run_began == began     # same run, not a new Start
    # a link that stays open but sends no sound (dropped without notice) can be replaced
    await asyncio.sleep(0.3)
    replacement = await client.ws_connect("/ws/audio")
    msg = await audio.receive()
    assert msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED)
    # while sound is coming in, a second device is still refused
    await replacement.send_bytes(b"\x00\x00" * 1600)
    await asyncio.sleep(0.02)
    with pytest.raises(aiohttp.WSServerHandshakeError):
        await client.ws_connect("/ws/audio")
    await replacement.close()                     # Stop pressed
    await asyncio.sleep(0.05)
    assert not show.listening() and show.status == "stopped"
    # dropped and never back: captions stop after the grace time
    audio = await client.ws_connect("/ws/audio")
    await asyncio.sleep(0.05)
    await audio.close(code=1006)
    await asyncio.sleep(0.05)
    assert show.listening()
    await asyncio.sleep(0.5)
    assert not show.listening() and show.status == "stopped"


async def test_too_many_wrong_passwords(client, monkeypatch):
    import app.main as main
    monkeypatch.setattr(main, "WRONG_WAIT_S", 0)
    here, other = {"X-Forwarded-For": "203.0.113.5"}, {"X-Forwarded-For": "198.51.100.7"}
    for _ in range(main.WRONG_LIMIT):
        r = await client.post("/login", data={"username": "admin", "password": "nope", "next": "/setup"}, headers=here, allow_redirects=False)
        assert "wrong=1" in r.headers["Location"]
    # now even the right password waits, from that connection only
    r = await client.post("/login", data={"username": "admin", "password": PASSWORD, "next": "/setup"}, headers=here, allow_redirects=False)
    assert "locked=1" in r.headers["Location"] and "odc_session" not in r.cookies
    r = await client.post("/login", data={"username": "admin", "password": PASSWORD, "next": "/setup"}, headers=other, allow_redirects=False)
    assert r.headers["Location"] == "/setup"
    # a backslash address is not followed
    r = await client.post("/login", data={"username": "admin", "password": PASSWORD, "next": "/\\evil.example"}, headers=other,
                          allow_redirects=False)
    assert r.headers["Location"] == "/setup"


async def test_pages_have_browser_protections(client):
    for path in ("/", "/help", "/login", "/static/phone.js"):
        r = await client.get(path)
        csp = r.headers["Content-Security-Policy"]
        assert "frame-ancestors 'none'" in csp and "script-src 'self'" in csp and "'unsafe-inline'" not in csp.split("style-src")[0]
        assert r.headers["X-Frame-Options"] == "DENY"
    r = await client.get("/setup", allow_redirects=False)          # redirects are protected too
    assert r.status == 302 and r.headers["X-Frame-Options"] == "DENY"
    await sign_in(client)
    assert (await client.get("/setup")).headers["X-Frame-Options"] == "DENY"
    # no page keeps a script inside the page itself (the policy would block it)
    import re
    from app.main import STATIC
    for page in STATIC.glob("*.html"):
        html = page.read_text(encoding="utf-8")
        assert not re.search(r"<script(?![^>]*\bsrc=)", html), page.name
        assert not re.search(r"\son[a-z]+=", html), page.name


def test_store_keeps_going_with_a_damaged_file(tmp_path):
    from app.store import Store
    store = Store(tmp_path)
    good = store.create("Tartuffe")
    (tmp_path / "productions" / "broken-0000.json").write_text("{not json", encoding="utf-8")
    assert [p["id"] for p in store.productions()] == [good["id"]]      # the list still works
    long = store.update(good["id"], title="x" * 500, youtube="y" * 900)
    assert len(long["title"]) == 120 and len(long["youtube"]) == 300
    assert store.productions()[0]["title"] == "x" * 120                  # an edited file is read again
    store.save_settings(ai_offered=False)
    s = store.settings()
    s["ai_offered"] = True                                               # a copy: memory is not changed
    assert Store(tmp_path).settings()["ai_offered"] is False and store.settings()["ai_offered"] is False


async def test_staff_addresses_lead_to_setup(client):
    for path in ("/staff", "/admin"):
        r = await client.get(path, allow_redirects=False)
        assert r.status == 302 and r.headers["Location"] == "/setup"
    r = await client.get("/setup", allow_redirects=False)
    assert r.status == 302 and r.headers["Location"].startswith("/login")


async def test_address_follows_odyssey_name_used(client):
    """cc.odysseytheatre.ca and script.odysseytheatre.ca both work; the QR code and address use
    whichever one the setup page was opened at (4 December). Other names fall back."""
    await sign_in(client)
    for name in ("cc.odysseytheatre.ca", "script.odysseytheatre.ca"):
        o = await (await client.get("/api/overview", headers={"X-Forwarded-Host": name})).json()
        assert o["public_url"] == "https://" + name
    for bad in ("evil.example.com", "x.odysseytheatre.ca/<b>"):
        o = await (await client.get("/api/overview", headers={"X-Forwarded-Host": bad})).json()
        assert "evil" not in o["public_url"] and "<" not in o["public_url"]


async def test_change_play_link_is_on_guest_screens(client):
    """Two demos may run at once (4 December): a hidden "Change play" link appears
    when another play is running too, and leads to the list of running plays."""
    page = await (await client.get("/")).text()
    assert page.count("data-other hidden") == 2 and 'href="/"' in page


async def sign_in_as(client, role, password):
    client.session.cookie_jar.clear()
    r = await client.post("/login", data={"username": role, "password": password, "next": "/setup"},
                          allow_redirects=False)
    return r.headers["Location"] == "/setup"


async def test_three_roles_each_with_its_own_password(client):
    """10 December: "we can't use one password for all". operator < manager < admin."""
    await sign_in(client)
    p = await add_sample(client)
    # Not set yet: no one can sign in as manager or operator.
    assert not await sign_in_as(client, "manager", "manager-pass-1")
    await sign_in(client)
    info = await (await client.get("/api/passwords")).json()
    assert info["can_set"] == ["manager", "operator"] and info["set"] == {"manager": False, "operator": False}
    assert (await client.post("/api/passwords", json={"role": "manager", "password": "short"})).status == 400
    assert (await client.post("/api/passwords", json={"role": "manager", "password": PASSWORD})).status == 400
    assert (await client.post("/api/passwords", json={"role": "admin", "password": "anything-long"})).status == 403
    assert (await client.post("/api/passwords", json={"role": "manager", "password": "manager-pass-1"})).status == 200
    assert (await client.post("/api/passwords", json={"role": "operator", "password": "manager-pass-1"})).status == 400
    assert (await client.post("/api/passwords", json={"role": "operator", "password": "operator-pass-1"})).status == 200
    assert (await (await client.get("/api/passwords")).json())["set"] == {"manager": True, "operator": True}
    assert "passwords.json" in [f.name for f in client.server.app["store"].root.iterdir()]
    assert "operator-pass-1" not in (client.server.app["store"].root / "passwords.json").read_text()

    # Operator: runs captions and prints the sign, nothing else.
    assert not await sign_in_as(client, "operator", "wrong-password")
    assert await sign_in_as(client, "Operator ", "operator-pass-1")      # case and spaces forgiven
    assert (await client.get("/setup", allow_redirects=False)).status == 200
    assert (await client.get("/setup/sign", allow_redirects=False)).status == 200
    assert (await (await client.get("/api/overview")).json())["role"] == "operator"
    assert (await client.post("/api/active", json={"id": p["id"]})).status == 200
    r = await client.get("/setup/captions", allow_redirects=False)
    assert r.status == 302 and "role=manager" in r.headers["Location"]
    assert (await client.post("/api/productions", json={"title": "X", "spoken": "fr"})).status == 403
    assert (await client.post("/api/settings", json={"noise_filter": True})).status == 403
    assert (await client.get("/api/passwords")).status == 403
    assert (await client.get("/api/heard")).status == 403

    # Manager: plays and the operator password, not settings or the manager password.
    assert await sign_in_as(client, "manager", "manager-pass-1")
    assert (await client.get("/setup/captions", allow_redirects=False)).status == 200
    assert (await client.post("/api/productions", json={"title": "Y", "spoken": "en"})).status == 200
    assert (await client.post("/api/settings", json={"noise_filter": True})).status == 403
    assert (await (await client.get("/api/passwords")).json())["can_set"] == ["operator"]
    assert (await client.post("/api/passwords", json={"role": "manager", "password": "new-manager-1"})).status == 403
    # Changing the operator password ends the operator's earlier sign-ins.
    operator_cookie = None
    assert await sign_in_as(client, "operator", "operator-pass-1")
    operator_cookie = client.session.cookie_jar.filter_cookies(client.make_url("/"))["odc_session"].value
    assert await sign_in_as(client, "manager", "manager-pass-1")
    assert (await client.post("/api/passwords", json={"role": "operator", "password": "operator-pass-2"})).status == 200
    client.session.cookie_jar.clear()
    client.session.cookie_jar.update_cookies({"odc_session": operator_cookie})
    assert (await client.get("/api/overview")).status == 401
    assert not await sign_in_as(client, "operator", "operator-pass-1")
    assert await sign_in_as(client, "operator", "operator-pass-2")


async def test_unknown_user_name_cannot_sign_in(client):
    assert not await sign_in_as(client, "staff", PASSWORD)
    assert not await sign_in_as(client, "", PASSWORD)
    assert await sign_in_as(client, "admin", PASSWORD)


async def test_each_copy_shows_its_own_theatre_name(client):
    """10 December: "where does it show the theatre?" One copy of the app per theatre."""
    assert "Odyssey Theatre" in await (await client.get("/login")).text()
    await sign_in(client)
    r = await client.post("/api/settings", json={"theatre_name": "  Théâtre  <Test> "})
    assert r.status == 200
    for path in ("/login", "/", "/help", "/setup"):
        text = await (await client.get(path)).text()
        assert "Théâtre &lt;Test&gt;" in text and "Odyssey Theatre" not in text, path
    assert (await (await client.get("/api/overview")).json())["theatre"] == "Théâtre <Test>"
    await client.post("/api/settings", json={"theatre_name": ""})
    assert "Odyssey Theatre" in await (await client.get("/login")).text()


async def test_one_language_play(client):
    """10 December: one language allowed, but it must be the language the actors speak."""
    await sign_in(client)
    fr = await (await client.post("/api/productions", json={"title": "Pièce", "spoken": "fr"})).json()
    form = aiohttp.FormData()
    form.add_field("file", (FIX / "sample-english-only.csv").read_bytes(), filename="t.csv")
    check = await (await client.post(f"/api/productions/{fr['id']}/check", data=form)).json()
    assert not check["ok"] and "The actors speak Français" in check["problems"][0]
    en = await (await client.post("/api/productions", json={"title": "Play", "spoken": "en"})).json()
    form = aiohttp.FormData()
    form.add_field("file", (FIX / "sample-english-only.csv").read_bytes(), filename="t.csv")
    check = await (await client.post(f"/api/productions/{en['id']}/check", data=form)).json()
    assert check["ok"] and [l["code"] for l in check["languages"]] == ["en"]
    assert (await client.post(f"/api/productions/{en['id']}/save", json={"token": check["token"]})).status == 200
    r = await client.post(f"/api/productions/{en['id']}", json={"spoken": "fr"})
    assert r.status == 400 and "no Français column" in await r.text()


async def test_try_it_mode_plays_the_script_back(aiohttp_client, tmp_path, monkeypatch):
    """10 December: someone trying the app sees captions move with no speech account.
    Only with TRY_IT=1: a real copy whose key is missing must never invent captions."""
    import asyncio
    from app.speech import ScriptReplay
    for name in ("MISTRAL_API_KEY", "ELEVENLABS_API_KEY", "OPENROUTER_API_KEY", "SPEECH_SERVICE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("INSECURE_COOKIES", "1")
    plain = make_app(str(tmp_path / "plain"), PASSWORD, translator=FakeTranslator())
    assert plain["speech_ready"] is False and plain["practice"] is False
    monkeypatch.setenv("TRY_IT", "1")
    monkeypatch.setattr(ScriptReplay, "GAP_S", 0.01)
    monkeypatch.setattr(ScriptReplay, "LINE_GAP_S", 0.01)
    monkeypatch.setattr(asyncio, "sleep", _fast_sleep(asyncio.sleep))
    app = make_app(str(tmp_path / "try"), PASSWORD, translator=FakeTranslator())
    client = await aiohttp_client(app)
    await sign_in(client)
    ov = await (await client.get("/api/overview")).json()
    assert ov["practice"] and ov["speech_ready"] and len(ov["productions"]) == 1
    pid = ov["productions"][0]["id"]
    ws = await client.ws_connect(f"/ws/audio?p={pid}")
    for _ in range(100):
        await ws.send_bytes(b"\0" * 640)
        state = await (await client.get(f"/state?p={pid}")).json()
        if state["script"] and state["script"]["line"] >= 3:
            break
        await asyncio.sleep(0.05)
    assert state["script"]["line"] >= 3, state
    await ws.close()


def _fast_sleep(real):
    async def sleep(s, *a, **k):
        return await real(min(s, 0.02), *a, **k)
    return sleep
