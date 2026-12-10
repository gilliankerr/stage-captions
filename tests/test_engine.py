import csv
import io
import random
from pathlib import Path

from app.captions import check_table, read_rows
from app.follower import Follower
from app.guesses import Segmenter, clean
from app.speech import NewWords
from app.textmatch import JumpCheck

FIX = Path(__file__).parent / "fixtures"


def sample_rows():
    return list(csv.DictReader(open(FIX / "sample-play.csv", encoding="utf-8-sig")))


def test_sample_table_passes():
    rows = read_rows("m.csv", (FIX / "sample-play.csv").read_bytes())
    res = check_table(rows)
    assert res["ok"], res["problems"]
    assert res["count"] == 30
    assert [l["code"] for l in res["languages"]] == ["fr", "en"]
    assert res["lines"][0]["speaker"] == "Rosalie"


def test_one_language_table_is_accepted():
    # 10 December: "all agencies should be able to use one language only including odyssey".
    rows = read_rows("t.csv", (FIX / "sample-english-only.csv").read_bytes())
    res = check_table(rows)
    assert res["ok"], res["problems"]
    assert [l["code"] for l in res["languages"]] == ["en"]
    res = check_table([["speaker", "note"], ["A", "x"]])
    assert not res["ok"] and "No language column" in res["problems"][0]
    res = check_table([["speaker", "English"], ["A", "Hello"], ["B", ""]])
    assert not res["ok"] and res["problems"] == ["English is missing on 1 of 2 lines: 2."]


def test_missing_cells_and_extra_language():
    rows = [["Personnage", "Français", "English", "Español", "note"],
            ["A", "Bonjour", "Hello", "Hola", ""],
            ["B", "", "Bye", "Adiós", ""]]
    res = check_table(rows)
    assert not res["ok"]
    assert "Français is missing on 1 of 2 lines: 2. Fill it in or remove that column." in res["problems"]
    assert [l["code"] for l in res["languages"]] == ["fr", "en", "es"]
    assert res["ignored"] == ["note"]


def test_xlsx_and_semicolon_csv():
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["speaker", "fr", "en"])
    ws.append(["A", "Oui", "Yes"])
    buf = io.BytesIO()
    wb.save(buf)
    assert check_table(read_rows("x.xlsx", buf.getvalue()))["ok"]
    semi = "speaker;Français;English\nA;Oui, bien sûr;Yes, of course\n".encode("cp1252")
    res = check_table(read_rows("s.csv", semi))
    assert res["ok"] and res["lines"][0]["text"]["fr"] == "Oui, bien sûr"


def simulate(lines, drop=0.15, seed=1):
    random.seed(seed)
    f = Follower(lines)
    t, shown, caught = 0.0, [], []
    for line in lines:
        ws = [w for w in line.split() if random.random() > drop]
        for k in range(0, len(ws), 2):
            f.add_text(" ".join(ws[k:k + 2]) + " ", now=t)
            t += 0.4
            if f.ready():
                r = f.update(now=t)
                if r and "line" in r:
                    shown.append(r["line"])
                    caught += r["skipped"]
        t += 0.8
    return shown, caught


def test_follower_moves_forward_through_the_script():
    lines = [r["Français"] for r in sample_rows()]
    shown, caught = simulate(lines)
    assert shown == sorted(shown), "captions must never go backwards"
    reached = set(shown) | set(caught)
    assert len(reached) / len(lines) > 0.85


def test_follower_ignores_off_script_chatter():
    lines = [r["Français"] for r in sample_rows()]
    f = Follower(lines)
    for i, piece in enumerate(["oh my god", "oh man", "this is an advert for shampoo", "buy now"]):
        f.add_text(piece + " ", now=i)
        assert not (f.update(now=i + 0.5) or {}).get("line")


def test_big_jump_is_held_until_confirmed():
    j = JumpCheck()
    assert j.decide(12, 2, 12, 5, 0.0) == (None, "jump_held")
    assert j.decide(13, 2, 13, 5, 1.0) == (13, "jump_confirmed")


def test_new_words_never_repeat():
    n = NewWords()
    out = [n.partial("Non"), n.partial("Non je te"), n.partial("Non, je te dis"),
           n.committed("Non, je te dis que non."), n.partial("Et")]
    assert "".join(out).split() == ["Non", "je", "te", "dis", "que", "non.", "Et"]


def test_guess_filter_and_segments():
    assert clean("Bob said shit 4165551234 to Marie", "en", set()) == \
        "Bob said [the AI chose not to say] [a number] to [someone]"
    assert "hell" in clean("to hell with it", "en", {"hell"})
    s = Segmenter()
    assert s.add("Bonjour madame. Comment ", 0.0) == ["Bonjour madame."]
    assert s.idle(0.5) == []
    assert s.idle(2.0) == ["Comment"]


def test_non_latin_language_columns():
    rows = [["speaker", "Français", "English", "中文", "العربية", "Українська", "日本語"],
            ["A", "Oui", "Yes", "是", "نعم", "Так", "はい"]]
    res = check_table(rows)
    assert res["ok"], res["problems"]
    assert [l["code"] for l in res["languages"]] == ["fr", "en", "ar", "ja", "uk", "zh"]


def long_play(n=200, seed=7):
    """A made-up play: common little words plus rarer ones, like real dialogue."""
    rnd = random.Random(seed)
    common = "je tu il elle nous vous on le la les un une de du des et mais ou donc que qui pas ne plus très bien avec pour dans sur".split()
    rare = ["".join(rnd.choice("bcdfglmnprstv") + rnd.choice("aeiou") for _ in range(rnd.randint(2, 4))) for _ in range(900)]
    return [" ".join(rnd.choice(common) if rnd.random() < 0.5 else rnd.choice(rare) for _ in range(rnd.randint(6, 14)))
            for _ in range(n)]


def speak(f, lines, start, stop, t, drop=0.15, seed=3):
    rnd = random.Random(seed)
    events = []
    for i in range(start, stop):
        ws = [w for w in lines[i].split() if rnd.random() > drop]
        for k in range(0, len(ws), 2):
            f.add_text(" ".join(ws[k:k + 2]) + " ", now=t)
            t += 0.4
            if f.ready():
                r = f.update(now=t)
                if r and "line" in r:
                    events.append((i, r["line"], r.get("action")))
        t += 0.8
    return events, t


def test_follower_finds_its_place_when_started_partway():
    lines = long_play()
    f = Follower(lines)
    events, _ = speak(f, lines, 120, 140, 0.0)
    assert events, "captions never found their place"
    spoken, first, action = events[0]
    assert action == "found_place" and 118 <= first <= spoken
    assert all(abs(shown - said) <= 2 for said, shown, _ in events), events
    assert spoken <= 124, "should find the place within a few lines"


def test_follower_catches_up_after_a_cut_scene():
    lines = long_play()
    f = Follower(lines)
    events, t = speak(f, lines, 0, 30, 0.0)
    assert events[-1][1] >= 27
    events, _ = speak(f, lines, 90, 110, t + 2)   # lines 30-89 cut tonight
    assert events and events[0][2] == "found_place"
    assert all(abs(shown - said) <= 2 for said, shown, _ in events), events


def test_lost_follower_ignores_chatter():
    lines = long_play()
    f = Follower(lines)
    chatter = ["bon alors on y va", "mais non pas du tout", "tu as vu le chat", "on se retrouve dans le hall",
               "elle est très bien la salle", "je ne sais plus du tout"] * 4
    for i, piece in enumerate(chatter):
        f.add_text(piece + " ", now=i)
        assert not (f.update(now=i + 0.5) or {}).get("line")


def sample_production():
    rows = sample_rows()
    return {"title": "Sample", "spoken": "fr",
            "languages": [{"code": "fr", "name": "Français"}, {"code": "en", "name": "English"}],
            "lines": [{"speaker": r["speaker"], "text": {"fr": r["Français"], "en": r["English"]}} for r in rows]}


def test_script_context_follows_position_or_heard_words():
    from app.guesses import script_context
    p = sample_production()
    lines = [l["text"]["fr"] for l in p["lines"]]
    ctx = script_context(p, lines, 10, "anything")
    assert ctx[0]["line"] == 8 and ctx[-1]["line"] == 19 and ctx[0]["en"] and ctx[0]["fr"]
    # before a position is found: around the line the heard words fit
    ctx = script_context(p, lines, -1, lines[20])
    assert any(r["fr"] == lines[20] for r in ctx)


def test_compare_ranks_a_model_that_follows_the_text_first():
    import asyncio
    from app.compare import compare
    p = sample_production()

    class FollowsText:
        def __init__(self, m):
            pass

        async def translate(self, texts, source, targets, context=None):
            heard = texts["heard"]
            best = max(context, key=lambda r: len(set(heard.split()) & set(r["fr"].split())))
            if len(set(heard.split()) & set(best["fr"].split())) < 3:
                return {t: {"heard": heard, "guess": ""} for t in targets}
            return {t: {"heard": best[t], "guess": ""} for t in targets}

        async def close(self):
            pass

    class Literal(FollowsText):
        async def translate(self, texts, source, targets, context=None):
            return {t: {"heard": texts["heard"], "guess": ""} for t in targets}

    makers = {"good/model": FollowsText, "literal/model": Literal}
    out = asyncio.run(compare(lambda m: makers[m](m), p, ["literal/model", "good/model"]))
    assert out["ranking"][0]["model"] == "good/model"
    assert out["ranking"][0]["score"] > out["ranking"][1]["score"]
    assert out["tests"] >= 5 and out["details"]["good/model"]["failed"] == 0


def test_word_delays_from_timestamps():
    from app.speech import word_delays
    n = NewWords()
    n.partial("If music", at=10.0)
    n.partial("If music be the", at=10.6)
    n.committed("If music be the food.", at=11.2)
    assert n.last_times == [10.0, 10.0, 10.6, 10.6, 11.2]
    marks = [(0.5 * k, 9.0 + 0.5 * k) for k in range(1, 10)]     # half a second of sound sent every 0.5 s
    stamped = [{"text": "If", "end": 0.4, "type": "word"}, {"text": " ", "type": "spacing"},
               {"text": "music", "end": 0.9, "type": "word"}, {"text": "be", "end": 1.2, "type": "word"},
               {"text": "the", "end": 1.4, "type": "word"}, {"text": "food.", "end": 1.9, "type": "word"}]
    d = word_delays(stamped, n.last_times, marks)
    assert [round(x, 2) for x in d] == [0.5, 0.0, 0.1, 0.1, 0.2]


def test_pieces_remember_when_they_began():
    s = Segmenter()
    assert s.add("Hello there ", 1.0) == []
    pieces = s.add("my friend. And ", 2.0)
    assert pieces == ["Hello there my friend."] and pieces[0].began == 1.0
    assert s.idle(5.0)[0].began == 2.0


def test_clear_match_only_when_the_speaker_follows_the_text():
    from app.guesses import clear_match
    from app.textmatch import Identifier
    lines = ["If music be the food of love, play on, give me excess of it.",
             "That strain again, it had a dying fall.",
             "O, it came o'er my ear like the sweet sound.",
             "Enough, no more, 'tis not so sweet now as it was before."]
    ident = Identifier(lines)
    assert clear_match("If music be the food of love", lines, 0, ident) == 0
    assert clear_match("music be the food of lov play on", lines, 0, ident) == 0      # one slip allowed
    assert clear_match("it came o'er my ear like", lines, 1, ident) == 2               # next line, identifying words
    assert clear_match("If music be the food of my heart and soul", lines, 0, ident) is None   # speaker changed it
    assert clear_match("If music be love, play on", lines, 0, ident) is None           # words skipped: a change
    assert clear_match("play on give", lines, 0, ident) is None                        # too short to be sure
    assert clear_match("If music be the food of love", lines, -1, ident) is None       # place not found yet


def test_follower_puts_right_misheard_words_and_short_lines():
    lines = ["Non, je te dis que je n'en veux rien faire, et que c'est à moi de parler.",
             "Peste du fou fieffé !", "Peste de la carogne !",
             "Que maudit soit l'heure et le jour où je m'avisai d'aller dire oui !"]
    f = Follower(lines)
    f.set_position(0)
    f.add_text("peste du fou fiefé ", now=1.0)          # accent lost and a letter missed
    r = f.update(now=1.2)
    assert r and r["line"] == 1
    f.add_text("peste la carogne ", now=2.0)            # short line, a word missed
    r = f.update(now=2.2)
    assert r and r["line"] == 2


def test_production_keeps_french_and_english_names(tmp_path):
    # Phones show a play's name before a language is chosen, so it needs both (19 November).
    from app.store import Store
    s = Store(tmp_path)
    p = s.create("Romeo and Juliet – balcony scene", title_fr="Roméo et Juliette – scène du balcon")
    assert s.get(p["id"])["title_fr"] == "Roméo et Juliette – scène du balcon"
    assert s.productions()[0]["title_fr"] == "Roméo et Juliette – scène du balcon"
    s.update(p["id"], title_fr="Tartuffe", title="Tartuffe", author="Molière")
    assert s.productions()[0]["title_fr"] == "Tartuffe" and s.productions()[0]["author"] == "Molière"
    # an older production saved before French names existed still lists, with no French name
    q = s.create("Old play"); path = s._path(q["id"])
    import json
    d = json.loads(path.read_text(encoding="utf-8")); del d["title_fr"], d["author"]; path.write_text(json.dumps(d), encoding="utf-8")
    assert [(x["title_fr"], x["author"]) for x in s.productions() if x["id"] == q["id"]] == [("", "")]


def test_forgotten_captions_stop_by_themselves(tmp_path):
    # 19 November: a demo kept running on silence unnoticed; "users will never remember the habit".
    import asyncio
    from app.main import _watch_forgotten
    from app.show import RUN_MAX_S, SILENCE_STOP_S, Show
    from app.store import Store

    class Clock:
        t = 1000.0
        def __call__(self):
            return self.t

    class FakeWs:
        closed = False
        def __init__(self):
            self.message = None
        async def close(self, code=None, message=b""):
            self.closed, self.message = True, message

    async def run():
        clock = Clock()
        store = Store(tmp_path)
        p = store.create("Sample", title_fr="Exemple")
        store.update(p["id"], **{k: v for k, v in sample_production().items() if k in ("languages", "lines")})
        show = Show(store, None, None, p["id"], clock=clock)
        show.load(p["id"])
        show.listen_task = asyncio.get_running_loop().create_future()      # pretend captions run
        show.run_began = show.last_words = clock.t
        assert show.forgotten() is None
        clock.t += SILENCE_STOP_S - 60
        show.on_text("bonjour")                                            # words heard: keep going
        clock.t += SILENCE_STOP_S - 60
        assert show.forgotten() is None
        clock.t += 61
        assert "nothing heard for 45 minutes" in show.forgotten()
        show.last_words = show.run_began + RUN_MAX_S                       # talking all along...
        clock.t = show.run_began + RUN_MAX_S
        assert "4 hours" in show.forgotten()                               # ...still stops at 4 hours
        ws, owner = FakeWs(), {}
        await asyncio.wait_for(_watch_forgotten(show, ws, owner, every=0.01), 1)
        assert ws.closed and b"4 hours" in ws.message and "4 hours" in owner["forgotten"]
        show.listen_task.cancel()

    asyncio.run(run())


async def _send_quiet(ws):
    import asyncio
    try:
        while not ws.closed:
            await ws.send_bytes(b"\0" * 640)
            await asyncio.sleep(0.05)
    except Exception:       # the server closed the link: expected
        pass


async def test_forgotten_captions_end_the_sound_link_with_a_reason(aiohttp_client, tmp_path, monkeypatch):
    # End to end: captions run on silence, stop by themselves, and the setup page is told why
    # (a close with a reason, so it does not reconnect); the reason stays on the status.
    import asyncio
    import app.main as main
    import app.show as show_mod
    from app.store import Store

    class QuietSpeech:            # a listening service that hears nothing
        async def run(self, audio, on_text, set_status, spoken, bias):
            set_status("listening", "")
            while await audio.get() is not None:
                pass

    class NoTranslator:
        async def close(self):
            pass

    monkeypatch.setattr(show_mod, "SILENCE_STOP_S", 0.3)
    monkeypatch.setattr(main, "FORGOTTEN_CHECK_S", 0.05)
    store = Store(tmp_path)
    p = store.create("Sample", title_fr="Exemple")
    store.update(p["id"], **{k: v for k, v in sample_production().items() if k in ("languages", "lines")})
    web_app = main.make_app(data_dir=str(tmp_path), password="testpassword123", speech=QuietSpeech(),
                            translator=NoTranslator())
    web_app["secure_cookies"] = False       # the test client uses plain http
    client = await aiohttp_client(web_app)
    await client.post("/login", data={"username": "admin", "password": "testpassword123", "next": "/setup"}, allow_redirects=False)
    ws = await client.ws_connect(f"/ws/audio?p={p['id']}")
    sender = asyncio.ensure_future(_send_quiet(ws))      # silence, as from a paused video
    msg = await asyncio.wait_for(ws.receive(), 3)
    while msg.type not in (main.WSMsgType.CLOSE, main.WSMsgType.CLOSED, main.WSMsgType.CLOSING):
        msg = await asyncio.wait_for(ws.receive(), 3)
    sender.cancel()
    assert "nothing heard for 45 minutes" in (msg.extra or "")
    await asyncio.sleep(0.2)
    state = await (await client.get(f"/state?p={p['id']}")).json()
    assert state["status"] == "stopped"
    overview = await (await client.get("/api/overview")).json()
    assert p["id"] not in overview.get("running", [])


def test_staff_see_words_heard_but_phones_do_not(tmp_path):
    # 10 December: with AI guesses off, the setup page said "Hearing: nothing yet" while captions moved.
    import asyncio
    from app.show import Show
    from app.store import Store

    class Clock:
        t = 1000.0
        def __call__(self):
            return self.t

    async def run():
        clock = Clock()
        store = Store(tmp_path)
        p = store.create("Sample", title_fr="Exemple")
        store.update(p["id"], **{k: v for k, v in sample_production().items() if k in ("languages", "lines")})
        show = Show(store, None, None, p["id"], clock=clock)
        show.load(p["id"])
        show.run_began = clock.t
        told = []
        show.listeners.add(lambda: told.append(1))
        show.on_text("bonjour madame")
        clock.t += 0.3
        show.on_text("comment allez-vous")          # too soon: staff not told again
        assert len(told) == 1
        clock.t += 1.0
        show.on_text("très bien")
        assert len(told) == 2
        assert show.snapshot(private=True)["heard_recent"] == "bonjour madame comment allez-vous très bien"
        assert "heard_recent" not in show.snapshot()          # phones get the script only

    asyncio.run(run())


def test_mistral_word_pieces_become_whole_words():
    # 10 December: Mistral sends pieces ("flam", "me"); the follower and setup page need "flamme".
    from app.speech import WordJoiner
    got = []
    j = WordJoiner(got.append)
    for piece in ["C", "'est", " à", " moi", " de", " v", "ives", " flam", "me", "."]:
        j.add(piece)
    assert " ".join(got).split() == ["C'est", "à", "moi", "de", "vives"]
    j.flush()                                   # a pause, or the end: the last word goes too
    assert " ".join(got).split()[-2:] == ["vives", "flamme."]
    sent = len(got)
    j.flush()
    assert len(got) == sent                     # nothing sent twice


def test_intermission_rests_then_wakes_on_sound(tmp_path):
    # 10 December: the stage manager's laptop runs captions unattended through an interval.
    import asyncio
    from app.show import REST_AFTER_S, Show
    from app.store import Store

    class Clock:
        t = 1000.0
        def __call__(self):
            return self.t

    class Speech:
        sessions = 0
        async def run(self, audio, on_text, set_status, spoken, bias):
            Speech.sessions += 1
            set_status("listening", "")
            while await audio.get() is not None:
                pass
            set_status("stopped", "")

    async def run():
        clock = Clock()
        store = Store(tmp_path)
        p = store.create("Sample", title_fr="Exemple")
        store.update(p["id"], **{k: v for k, v in sample_production().items() if k in ("languages", "lines")})
        show = Show(store, Speech(), None, p["id"], clock=clock)
        show.load(p["id"])
        await show.start()
        await asyncio.sleep(0.05)
        assert Speech.sessions == 1 and show.status == "listening"
        clock.t += REST_AFTER_S + 1                      # the interval: no words
        await asyncio.sleep(0.5)                         # the timer notices
        assert show.resting and show.listen_task.done()  # speech service closed, nothing charged
        assert show.listening() and show.status == "listening" and show.forgotten() is None
        assert show.snapshot(private=True)["resting"] is True
        show.feed(b"\0\0" * 320)                         # silence: stays resting
        await asyncio.sleep(0.05)
        assert show.resting and Speech.sessions == 1
        loud = (3000).to_bytes(2, "little", signed=True) * 320
        for _ in range(3):                               # the second act begins
            show.feed(loud)
            clock.t += 0.1
        await asyncio.sleep(0.05)
        assert not show.resting and Speech.sessions == 2 and show.status == "listening"
        await show.stop()
        assert show.status == "stopped" and not show.listening()

    asyncio.run(run())
