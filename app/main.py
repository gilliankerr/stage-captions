"""Odyssey phone captions: web server.

Public (no sign-in): the phone page, its live connection and the QR code.
Password protected: setup, captions upload, backup Next, and the audio link.
Nothing trusts a request because of where it comes from.
"""
import asyncio
import hashlib
import html
import hmac
import io
import json
import logging
import os
import re
import secrets
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import segno
from aiohttp import WSCloseCode, WSMsgType, web

from .compare import MODELS, compare
from .captions import check_table, language_name, read_rows
from .show import Show
from .speech import ElevenLabsRealtime, MistralRealtime, OpenRouterWindows, ScriptReplay
from .store import Store
from .translate import DeepLTranslator, MistralTranslator, NoTranslator, OpenRouterTranslator

STATIC = Path(__file__).parent / "static"
COOKIE = "odc_session"
SESSION_HOURS = 14
log = logging.getLogger("app")


# ---------- sign-in ----------
# Three roles, each with its own password (decided 10 December: "we can't use one password
# for all"). operator: runs captions and prints the sign. manager: the theatre's own person,
# adds plays, uploads caption tables, sets the operator password. admin: Odyssey only, the
# server's SETUP_PASSWORD; settings, keys and all passwords. A higher role can do everything
# a lower one can.
ROLES = ("operator", "manager", "admin")
RANK = {r: i for i, r in enumerate(ROLES)}


def _role_token(app, role):
    if role == "admin":
        return hashlib.sha256(("admin|" + app["password"]).encode()).hexdigest()[:16]
    return app["store"].password_token(role)


def _sign(secret, role, expires, token):
    return hmac.new(secret, f"setup|{role}|{expires}|{token}".encode(), hashlib.sha256).hexdigest()


def signed_in(request):
    """The role signed in, or None. A sign-in ends when that role's password changes."""
    raw = request.cookies.get(COOKIE, "")
    try:
        expires, role, sig = raw.split(".", 2)
        if role not in RANK or int(expires) <= time.time():
            return None
        token = _role_token(request.app, role)
        if token and hmac.compare_digest(sig, _sign(request.app["secret"], role, expires, token)):
            return role
    except ValueError:
        pass
    return None


def same_origin(request):
    origin = request.headers.get("Origin")
    if not origin:
        return True
    return urlparse(origin).netloc == request.host


def needs(least):
    """Pages and actions for this role and the roles above it."""
    def wrap(handler):
        async def wrapped(request):
            role = signed_in(request)
            if not role:
                if request.path.startswith(("/api/", "/ws/")):
                    raise web.HTTPUnauthorized(text="Please sign in.")
                raise web.HTTPFound("/login?next=" + quote(request.path))
            if RANK[role] < RANK[least]:
                if request.path.startswith(("/api/", "/ws/")):
                    raise web.HTTPForbidden(text=f"This needs the {least} sign-in.")
                raise web.HTTPFound("/login?role=" + least + "&next=" + quote(request.path))
            if request.method == "POST" and not same_origin(request):
                raise web.HTTPForbidden(text="Wrong origin.")
            request["role"] = role
            return await handler(request)
        return wrapped
    return wrap


private = needs("operator")      # anyone signed in
manager_only = needs("manager")
admin_only = needs("admin")


async def login_page(request):
    return html_page(request, "login.html")


# Wrong passwords: after WRONG_LIMIT within WRONG_WINDOW_S from one connection, that
# connection must wait until the window has passed. Other connections are not affected,
# so nobody can lock the operator or manager out from elsewhere.
WRONG_LIMIT, WRONG_WINDOW_S, WRONG_WAIT_S = 5, 15 * 60, 1.0


def client_address(request):
    """The guest's address, for counting wrong passwords only (never for trust). Elestio's
    proxy adds the real address as the last X-Forwarded-For entry; the app is not reachable
    except through that proxy."""
    forwarded = request.headers.get("X-Forwarded-For", "").split(",")[-1].strip()
    return forwarded or request.remote or "unknown"


def _hash(text):
    return hashlib.sha256(text.encode()).digest()


async def login(request):
    form = await request.post()
    nxt = str(form.get("next") or "/setup")
    if not nxt.startswith("/") or nxt.startswith("//") or "\\" in nxt:
        nxt = "/setup"
    back = "&next=" + quote(nxt, safe="/?=&")
    wrong, now, who = request.app["wrong"], time.monotonic(), client_address(request)
    recent = [t for t in wrong.get(who, []) if now - t < WRONG_WINDOW_S]
    if len(recent) >= WRONG_LIMIT:
        log.warning("sign-in refused: too many wrong passwords from one connection")
        await asyncio.sleep(WRONG_WAIT_S)
        raise web.HTTPFound("/login?locked=1" + back)
    role = str(form.get("username", "")).strip().lower()
    password = str(form.get("password", ""))
    if role == "admin":
        # Compare fixed-length hashes, so the time taken says nothing about the password's length.
        ok = hmac.compare_digest(_hash(password), _hash(request.app["password"]))
    elif role in RANK:
        ok = request.app["store"].check_password(role, password)
    else:
        ok = False
    if not ok:
        wrong[who] = recent + [now]
        if len(wrong) > 2000:      # keep memory small: forget connections with no recent tries
            for k in [k for k, v in wrong.items() if not v or now - v[-1] >= WRONG_WINDOW_S]:
                del wrong[k]
        await asyncio.sleep(WRONG_WAIT_S)
        raise web.HTTPFound("/login?wrong=1" + back)
    wrong.pop(who, None)
    expires = str(int(time.time() + SESSION_HOURS * 3600))
    resp = web.HTTPFound(nxt)
    sig = _sign(request.app["secret"], role, expires, _role_token(request.app, role))
    resp.set_cookie(COOKIE, f"{expires}.{role}.{sig}", httponly=True,
                    samesite="Strict", secure=request.app["secure_cookies"], max_age=SESSION_HOURS * 3600)
    raise resp


async def logout(request):
    resp = web.HTTPFound("/login")
    resp.del_cookie(COOKIE)
    raise resp


NO_STORE = {"Cache-Control": "no-store"}


async def staff_redirect(request):
    raise web.HTTPFound("/setup")


THEATRE_DEFAULT = "Odyssey Theatre"


def theatre_name(app):
    """Shown on every screen and the sign. Each copy of the app is one theatre (10 December:
    "where does it show the theatre?"). Admin setting, else THEATRE_NAME, else Odyssey."""
    return (app["store"].settings().get("theatre_name") or os.environ.get("THEATRE_NAME") or THEATRE_DEFAULT).strip()


def html_page(request, name):
    """A page from app/static with this copy's theatre name in place of Odyssey's."""
    text = (STATIC / name).read_text(encoding="utf-8")
    theatre = html.escape(theatre_name(request.app))
    text = text.replace("Odyssey phone captions", theatre + " phone captions").replace(THEATRE_DEFAULT, theatre)
    return web.Response(text=text, content_type="text/html", headers=NO_STORE)


def page(name):
    async def handler(request):
        return html_page(request, name)
    return handler



# ---------- one show per production ----------
def show_for(request, pid=None, required=True):
    """The live show for a production (created when first needed). Each production has
    its own listening, script position, AI guesses and phone audience."""
    app = request.app
    pid = pid or request.query.get("p") or app["store"].settings().get("active")
    if not pid:
        if required:
            raise web.HTTPNotFound(text="No production chosen.")
        return None
    shows = app["shows"]
    if pid not in shows:
        try:
            app["store"].get(pid)
        except KeyError:
            raise web.HTTPNotFound(text="No such production.")
        shows[pid] = Show(app["store"], app["speech"], app["translator"], pid)
    return shows[pid]


def refresh_show(request, pid, prod=None):
    """After a production is edited: reload its show unless captions are running. While they run,
    only the names change (phones show them at once); lines and languages wait for the next Start."""
    show = request.app["shows"].get(pid)
    if show and show.listening() and prod is not None and show.production:
        show.production = dict(show.production, **{k: prod.get(k, "") for k in ("title", "title_fr", "author", "author_fr")})
        show.publish()
    elif show and not show.listening():
        if prod is None:
            del request.app["shows"][pid]
        else:
            show.use_production(prod)


def live_list(app):
    out = []
    for p in app["store"].productions():
        show = app["shows"].get(p["id"])
        out.append({"id": p["id"], "title": p["title"], "title_fr": p.get("title_fr", ""), "author": p.get("author", ""), "author_fr": p.get("author_fr", ""), "count": p["count"],
                    "live": bool(show and show.listening())})
    return out


# ---------- public ----------
# Odyssey's own addresses (cc.odysseytheatre.ca, script.odysseytheatre.ca). When the setup page is
# opened at one of them, the QR code, sign and address use that one, so each production can be
# advertised under whichever name suits it (4 December: "we will use either depending on
# production"). Any other name falls back to PUBLIC_URL.
OWN_DOMAIN = "." + os.environ.get("OWN_DOMAIN", "odysseytheatre.ca").strip(". ").lower()


def public_url(request):
    host = (request.headers.get("X-Forwarded-Host") or request.host or "").split(",")[0].strip().lower()
    if host.endswith(OWN_DOMAIN) and re.fullmatch(r"[a-z0-9.-]+", host):
        return "https://" + host
    configured = request.app["public_url"]
    if configured:
        return configured.rstrip("/")
    scheme = request.headers.get("X-Forwarded-Proto", request.scheme)
    return f"{scheme}://{request.host}"


def phone_url(request, pid):
    return public_url(request) + (f"/p/{pid}" if pid else "/")


async def qr_svg(request):
    pid = request.query.get("p", "")
    if pid:
        try:
            request.app["store"].get(pid)
        except KeyError:
            raise web.HTTPNotFound()
    url = phone_url(request, pid)
    out = io.BytesIO()
    segno.make(url, error="m").save(out, kind="svg", scale=10, dark="#14181F", light="#FFFFFF", border=2,
                                    xmldecl=False, svgns=True)
    return web.Response(body=out.getvalue(), content_type="image/svg+xml", headers=NO_STORE)


async def state(request):
    return web.json_response(show_for(request).snapshot(), headers=NO_STORE)


async def plays(request):
    """Public list for the phone page's 'choose the play' screen (titles only)."""
    return web.json_response([{k: v for k, v in p.items() if k in ("id", "title", "title_fr", "author", "author_fr", "live")}
                              for p in live_list(request.app) if p["count"]], headers=NO_STORE)


async def phone_ws(request):
    ws = web.WebSocketResponse(heartbeat=15)
    show = show_for(request)
    await ws.prepare(request)
    show.phones.add(ws)
    await ws.send_str(json.dumps(show.snapshot(), ensure_ascii=False))
    try:
        last = 0
        async for msg in ws:   # phones only listen, apart from "shown" notes used to measure delay
            if msg.type != WSMsgType.TEXT or len(msg.data) > 40:
                continue
            try:
                seq = json.loads(msg.data).get("shown")
            except (ValueError, AttributeError):
                continue
            if isinstance(seq, int) and last < seq <= show.seq:
                last = seq
                show.ack(seq)
    finally:
        show.phones.discard(ws)
    return ws


# ---------- passwords ----------
PASSWORD_MIN = 10


def _can_set(role):
    """The admin sets the manager and operator passwords; the manager sets the operator's."""
    return [r for r in ("manager", "operator") if RANK[r] < RANK[role]]


@manager_only
async def passwords_info(request):
    store, me = request.app["store"], request["role"]
    return web.json_response({"role": me, "can_set": _can_set(me),
                              "set": {r: store.password_set(r) for r in ("manager", "operator")}},
                             headers=NO_STORE)


@manager_only
async def set_password(request):
    data = await request.json()
    role, password = str(data.get("role", "")), str(data.get("password", ""))
    if role not in _can_set(request["role"]):
        raise web.HTTPForbidden(text="You can't change that password.")
    if len(password) < PASSWORD_MIN:
        raise web.HTTPBadRequest(text=f"Use at least {PASSWORD_MIN} characters.")
    if hmac.compare_digest(_hash(password), _hash(request.app["password"])):
        raise web.HTTPBadRequest(text="Choose a password that is different from the admin password.")
    other = "manager" if role == "operator" else "operator"
    if request.app["store"].check_password(other, password):
        raise web.HTTPBadRequest(text=f"Choose a password that is different from the {other} password.")
    request.app["store"].set_password(role, password)
    log.info("%s password changed by the %s", role, request["role"])
    return web.json_response({"ok": True})


# ---------- private API ----------
@admin_only
async def timing(request):
    """Hidden page for testing models: translation times per play since its last Start.
    Not linked from any screen."""
    out = {}
    for pid, show in request.app["shows"].items():
        title = show.production["title"] if show.production else pid
        out[title] = show.timing()
    return web.json_response(out, headers=NO_STORE)


@admin_only
async def heard(request):
    """Hidden test record: what the speech service sent and where Script moved, current run only
    (server memory, cleared at each Start). /api/heard, optional ?p=<production>."""
    pid = request.query.get("p") or request.app["store"].settings().get("active")
    show = request.app["shows"].get(pid)
    if not show:
        raise web.HTTPNotFound(text="No run for that play yet.")
    return web.json_response(show.record(), headers=NO_STORE,
                             dumps=lambda o: json.dumps(o, ensure_ascii=False))


@admin_only
async def compare_models(request):
    """Hidden page for choosing a model: the same test lines through each model, scored
    against the uploaded text. /api/compare, optional ?models=a,b and ?p=<production>."""
    tr = request.app["translator"]
    if not isinstance(tr, OpenRouterTranslator):
        raise web.HTTPConflict(text="Comparing models needs OPENROUTER_API_KEY in the server settings.")
    pid = request.query.get("p") or request.app["store"].settings().get("active")
    try:
        production = request.app["store"].get(pid)
    except (KeyError, TypeError):
        raise web.HTTPNotFound(text="Choose a play on the setup page first.")
    models = [m.strip() for m in request.query.get("models", "").split(",") if m.strip()] or MODELS
    if len(models) > 6 or not all(MODEL_NAME.fullmatch(m) for m in models):
        raise web.HTTPBadRequest(text="Give up to 6 OpenRouter model names, separated by commas.")
    result = await compare(lambda m: OpenRouterTranslator(tr.api_key, m), production, models)
    return web.json_response(result, headers=NO_STORE, dumps=lambda o: json.dumps(o, ensure_ascii=False, indent=1))


@private
async def overview(request):
    store = request.app["store"]
    show = show_for(request, required=False)
    return web.json_response({"productions": store.productions(), "settings": store.settings(),
                              "show": show.snapshot(private=True) if show else None,
                              "running": [p["id"] for p in live_list(request.app) if p["live"]],
                              "public_url": public_url(request),
                              "speech_ready": request.app["speech_ready"],
                              "translation": translate_info(request.app),
                              "role": request["role"], "theatre": theatre_name(request.app),
                              "practice": request.app["practice"]}, headers=NO_STORE)


@private
async def production_detail(request):
    try:
        return web.json_response(request.app["store"].get(request.match_info["pid"]), headers=NO_STORE)
    except KeyError:
        raise web.HTTPNotFound()


@private
async def set_active(request):
    """Remembers the production last chosen on the setup page (the default for new pages).
    It does not stop or change any production that is running."""
    data = await request.json()
    store = request.app["store"]
    try:
        prod = store.get(data.get("id"))
    except KeyError:
        raise web.HTTPNotFound()
    store.save_settings(active=prod["id"])
    return web.json_response({"ok": True})


@admin_only
async def save_settings(request):
    data = await request.json()
    allowed = {k: bool(v) for k, v in data.items() if k in ("ai_offered", "human_enabled", "noise_filter")}
    if "theatre_name" in data:
        name = " ".join(str(data["theatre_name"] or "").split())[:60]
        allowed["theatre_name"] = name or None
    if "translate_model" in data:
        model = (data["translate_model"] or "").strip() or None
        if model and not MODEL_NAME.fullmatch(model):
            raise web.HTTPBadRequest(text="That doesn't look like an OpenRouter model name, such as google/gemini-3.5-flash-lite.")
        allowed["translate_model"] = model
        use_translate_model(request.app, model)
    settings = request.app["store"].save_settings(**allowed)
    for show in request.app["shows"].values():
        show.publish()
    return web.json_response(settings)


MODEL_NAME = re.compile(r"~?[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._:-]{1,80}")

# One French and one English line, translated by "Try it" in Settings.
TRY_LINES = {"fr": {"heard": "Si la musique est l'aliment de l'amour, jouez encore.", "guess": ""},
             "en": {"heard": "If music be the food of love, play on.", "guess": ""}}


def translate_info(app):
    tr = app["translator"]
    return {"service": type(tr).__name__.replace("Translator", "").lower(),
            "model": getattr(tr, "model", None), "default": app.get("default_translate_model")}


def use_translate_model(app, model):
    """Switches the translation model for every production at once. None: the server default."""
    tr = app["translator"]
    if isinstance(tr, OpenRouterTranslator):
        tr.model = model or app["default_translate_model"]
        tr.label = f"OpenRouter: {tr.model}"      # shown at /api/timing and in the server log


@admin_only
async def try_translation(request):
    """Translates two sample lines with a model, without changing the setting. Shows time taken."""
    data = await request.json()
    tr = request.app["translator"]
    if not isinstance(tr, OpenRouterTranslator):
        raise web.HTTPConflict(text="Translation needs OPENROUTER_API_KEY in the server settings.")
    model = (data.get("model") or "").strip() or tr.model
    if not MODEL_NAME.fullmatch(model):
        raise web.HTTPBadRequest(text="That doesn't look like an OpenRouter model name, such as google/gemini-3.5-flash-lite.")
    test = OpenRouterTranslator(tr.api_key, model)
    results = []
    try:
        for source, target in (("en", "fr"), ("fr", "en")):
            started = time.monotonic()
            try:
                out = await test.translate(TRY_LINES[source], source, [target])
                results.append({"from": TRY_LINES[source]["heard"], "to": out[target]["heard"],
                                "seconds": round(time.monotonic() - started, 1)})
            except Exception as problem:  # shown to the person trying the model
                return web.json_response({"ok": False, "model": model, "problem": str(problem)[:300]})
    finally:
        await test.close()
    return web.json_response({"ok": True, "model": model, "results": results})


@private
async def mute(request):
    data = await request.json()
    show_for(request, data.get("p")).mute(data.get("muted", True))
    return web.json_response({"ok": True})


@private
async def cue(request):
    data = await request.json()
    show = show_for(request, data.get("p"))
    if not request.app["store"].settings().get("human_enabled"):
        raise web.HTTPForbidden(text="Human captioning is turned off in Settings.")
    if data.get("action") not in ("next", "back", "pause", "take", "handback"):
        raise web.HTTPBadRequest()
    show.cue(data["action"])
    return web.json_response({"ok": True})


@manager_only
async def create_production(request):
    data = await request.json()
    title = str(data.get("title", "")).strip()
    if not title:
        raise web.HTTPBadRequest(text="Give the production a name.")
    spoken = data.get("spoken") if data.get("spoken") in ("fr", "en") else "fr"
    return web.json_response(request.app["store"].create(title, str(data.get("youtube", "")), spoken,
                                                         str(data.get("title_fr", "")), str(data.get("author", "")),
                                                         str(data.get("author_fr", ""))))


@manager_only
async def update_production(request):
    data = await request.json()
    store = request.app["store"]
    pid = request.match_info["pid"]
    changes = {k: str(v).strip() for k, v in data.items() if k in ("title", "title_fr", "author", "author_fr", "youtube")}
    if data.get("spoken") in ("fr", "en"):
        changes["spoken"] = data["spoken"]
        try:
            have = [l["code"] for l in store.get(pid).get("languages", [])]
        except KeyError:
            raise web.HTTPNotFound()
        if have and data["spoken"] not in have:
            raise web.HTTPBadRequest(text=f"This play's caption table has no {language_name(data['spoken'])} "
                                          "column, so captions could not follow the actors. Upload a table with it first.")
    try:
        prod = store.update(pid, **changes)
    except KeyError:
        raise web.HTTPNotFound()
    refresh_show(request, pid, prod)
    return web.json_response(prod)


@manager_only
async def delete_production(request):
    store = request.app["store"]
    pid = request.match_info["pid"]
    show = request.app["shows"].get(pid)
    if show and show.listening():
        raise web.HTTPConflict(text="Captions are running for this production. Stop them first.")
    store.delete(pid)
    request.app["shows"].pop(pid, None)
    if store.settings().get("active") == pid:
        store.save_settings(active=None)
    return web.json_response({"ok": True})


@manager_only
async def check_upload(request):
    reader = await request.multipart()
    field = await reader.next()
    if field is None or field.name != "file":
        raise web.HTTPBadRequest(text="No file.")
    data = await field.read(decode=False)
    if len(data) > 5_000_000:
        raise web.HTTPRequestEntityTooLarge(max_size=5_000_000, actual_size=len(data))
    try:
        spoken = request.app["store"].get(request.match_info["pid"])["spoken"]
    except KeyError:
        raise web.HTTPNotFound()
    try:
        result = check_table(read_rows(field.filename, bytes(data)), spoken)
    except Exception as problem:
        return web.json_response({"ok": False, "problems": [f"The file could not be read: {problem}"],
                                  "lines": [], "languages": [], "count": 0})
    token = None
    if result["ok"]:
        token = secrets.token_urlsafe(12)
        pending = request.app["pending"]
        for old in [k for k, v in pending.items() if time.time() - v[2] > 3600]:
            del pending[old]           # checked but never saved: forget after an hour
        pending[token] = (request.match_info["pid"], result, time.time())
    preview = dict(result, lines=result["lines"][:8], token=token, filename=field.filename)
    return web.json_response(preview)


@manager_only
async def save_upload(request):
    data = await request.json()
    pending = request.app["pending"].pop(str(data.get("token")), None)
    pid = request.match_info["pid"]
    if not pending or pending[0] != pid or time.time() - pending[2] > 3600:
        raise web.HTTPBadRequest(text="Please check the file again.")
    store = request.app["store"]
    result = pending[1]
    lines = [{"speaker": l["speaker"], "names": l["names"], "text": l["text"]} for l in result["lines"]]
    # Character names now come only from the table; names typed on the setup page are dropped.
    prod = store.update(pid, lines=lines, languages=result["languages"], names={})
    refresh_show(request, pid, prod)
    return web.json_response({"ok": True, "count": len(lines)})


async def template(request):
    text = ("speaker Français,Français,speaker English,English\n"
            "Le Capitaine,\"Quel est ce pays, mon ami ?\",The Captain,\"What country, friend, is this?\"\n")
    return web.Response(text=text, content_type="text/csv", charset="utf-8",
                        headers={"Content-Disposition": "attachment; filename=caption-template.csv"})


# ---------- live links for setup pages ----------
@private
async def control_ws(request):
    """Setup and backup pages: live status (private snapshot)."""
    if not same_origin(request):
        raise web.HTTPForbidden()
    show = show_for(request)
    ws = web.WebSocketResponse(heartbeat=15)
    await ws.prepare(request)
    send = lambda: asyncio.ensure_future(_safe_send(ws, show.snapshot(private=True)))
    show.listeners.add(send)
    send()
    try:
        async for _ in ws:
            pass
    finally:
        show.listeners.discard(send)
    return ws


async def _safe_send(ws, data):
    try:
        if not ws.closed:
            await ws.send_str(json.dumps(data, ensure_ascii=False))
    except Exception:
        pass


AUDIO_GRACE_S = 20     # a dropped sound link may come back this long before captions stop
FORGOTTEN_CHECK_S = 15  # how often to look for forgotten captions (see Show.forgotten)
AUDIO_SILENT_S = 5     # an open sound link with no sound this long may be replaced by a reconnect


@private
async def audio_ws(request):
    """The setup page sends 16 kHz PCM sound here while captions run. Nothing is saved.

    Pressing Stop closes the link normally and stops captions at once. If the link drops
    (the show computer's internet blinks, the server restarts), the setup page reconnects
    by itself; captions keep going for AUDIO_GRACE_S seconds to give it time."""
    if not same_origin(request):
        raise web.HTTPForbidden()
    show = show_for(request)
    if not request.app["speech_ready"]:
        raise web.HTTPServiceUnavailable(text="The speech service key is not set.")
    pid = show.production["id"] if show.production else ""
    owner = request.app["audio"].setdefault(pid, {"ws": None, "grace": None, "stopping": False, "sound_at": 0})
    old = owner["ws"]
    if old is not None and not old.closed:
        if time.monotonic() - owner["sound_at"] < AUDIO_SILENT_S:
            raise web.HTTPConflict(text="Captions for this production are already running on another device.")
        # No sound on the old link for a while: it has dropped without the server noticing yet
        # (usually the same computer reconnecting). The new link takes over; captions continue.
        owner["ws"] = None
        await old.close(code=WSCloseCode.GOING_AWAY, message=b"Replaced by a new connection.")
    ws = web.WebSocketResponse(heartbeat=15, max_msg_size=256 * 1024)
    await ws.prepare(request)
    owner["ws"] = ws
    owner["sound_at"] = time.monotonic()
    grace, owner["grace"] = owner["grace"], None
    if grace and not grace.done():
        if owner["stopping"]:
            await grace            # a stop already under way: let it finish, then start again
        else:
            grace.cancel()         # back in time: carry on with the same run
    try:
        await show.start()         # does nothing if captions are still running
    except RuntimeError as problem:
        owner["ws"] = None
        await ws.close(message=str(problem).encode()[:120])
        return ws
    watch = asyncio.ensure_future(_watch_forgotten(show, ws, owner))
    try:
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                owner["sound_at"] = time.monotonic()
                show.feed(msg.data)
    finally:
        watch.cancel()
        forgotten = owner.pop("forgotten", False)
        if owner["ws"] is ws:
            owner["ws"] = None
            if ws.close_code == WSCloseCode.OK or forgotten:   # Stop pressed, or captions forgotten
                await show.stop(forgotten or "")
            else:
                owner["grace"] = asyncio.ensure_future(_stop_later(show, owner))
    return ws


async def _watch_forgotten(show, ws, owner, every=None):
    """Stop captions nobody is using: nothing heard for 10 minutes, or 3 hours in all. The setup
    page is told why and does not reconnect (a close with a reason ends it for good)."""
    while not ws.closed:
        await asyncio.sleep(every or FORGOTTEN_CHECK_S)
        reason = show.forgotten()
        if reason:
            log.info("captions stopped by themselves: %s", reason)
            owner["forgotten"] = reason
            await ws.close(code=WSCloseCode.GOING_AWAY, message=reason.encode()[:120])
            return


async def _stop_later(show, owner):
    await asyncio.sleep(AUDIO_GRACE_S)
    if owner["ws"] is None:
        owner["stopping"] = True
        try:
            await show.stop()
        finally:
            owner["stopping"] = False


# ---------- app ----------
def content_policy(host):
    """What pages may load. Scripts only from this app (plus YouTube's player on the setup
    page, and the sound helper the setup page makes itself); live links only to this app;
    no other site may show these pages inside a frame. Inline styles are allowed (the pages
    use many); inline scripts are not."""
    return "; ".join([
        "default-src 'self'",
        "script-src 'self' blob: https://www.youtube.com https://s.ytimg.com",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: https://i.ytimg.com",
        "media-src 'self' data:",
        "font-src 'self'",
        f"connect-src 'self' wss://{host} ws://{host}",
        "frame-src https://www.youtube-nocookie.com https://www.youtube.com",
        "worker-src 'self' blob:",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ])


def _security_headers(request, resp_headers):
    resp_headers.setdefault("X-Content-Type-Options", "nosniff")
    resp_headers.setdefault("Referrer-Policy", "same-origin")
    resp_headers.setdefault("X-Frame-Options", "DENY")
    resp_headers.setdefault("Content-Security-Policy", content_policy(request.host))
    if request.headers.get("X-Forwarded-Proto", request.scheme) == "https":
        resp_headers.setdefault("Strict-Transport-Security", "max-age=15552000")
    # Pages, scripts and styles: browsers check for a newer copy every time, so phones and
    # the setup page never keep showing an old version after an update. Fonts may be kept.
    if not request.path.startswith("/static/fonts/"):
        resp_headers.setdefault("Cache-Control", "no-cache")


@web.middleware
async def headers(request, handler):
    try:
        resp = await handler(request)
    except web.HTTPException as problem:     # redirects and errors get the same protections
        _security_headers(request, problem.headers)
        raise
    if not getattr(resp, "prepared", False):   # live links are already under way
        _security_headers(request, resp.headers)
    return resp


def _add_sample(store):
    """Try-it mode: a short made-up scene, so there is something to run straight away."""
    path = Path(__file__).parent / "samples" / "red-umbrella.csv"
    result = check_table(read_rows(path.name, path.read_bytes()), "fr")
    prod = store.create("The Red Umbrella (practice scene)", "", "fr", title_fr="Le Parapluie rouge (scène d'essai)")
    lines = [{"speaker": l["speaker"], "names": l["names"], "text": l["text"]} for l in result["lines"]]
    store.update(prod["id"], lines=lines, languages=result["languages"], names={})
    store.save_settings(active=prod["id"])


def make_app(data_dir=None, password=None, speech=None, translator=None, public=None):
    data_dir = data_dir or os.environ.get("DATA_DIR", "/data")
    password = password or os.environ.get("SETUP_PASSWORD", "")
    if len(password) < 10:
        raise SystemExit("Set SETUP_PASSWORD (at least 10 characters).")
    service = os.environ.get("SPEECH_SERVICE", "mistral")
    if speech is None:
        if service == "openrouter" and os.environ.get("OPENROUTER_API_KEY"):
            speech = OpenRouterWindows(os.environ["OPENROUTER_API_KEY"],
                                       os.environ.get("STT_MODEL", "nvidia/nemotron-3.5-asr-streaming-multilingual-0.6b"))
        elif service == "elevenlabs" and os.environ.get("ELEVENLABS_API_KEY"):
            speech = ElevenLabsRealtime(os.environ["ELEVENLABS_API_KEY"],
                                        os.environ.get("ELEVENLABS_MODEL", "scribe_v3_live"),
                                        os.environ.get("ELEVENLABS_HOST", "api.elevenlabs.io"),
                                        keyterms=os.environ.get("ELEVENLABS_KEYTERMS", "1") == "1",
                                        zero_retention=os.environ.get("ELEVENLABS_ZERO_RETENTION") == "1")
        elif service == "mistral" and os.environ.get("MISTRAL_API_KEY"):
            speech = MistralRealtime(os.environ["MISTRAL_API_KEY"],
                                     os.environ.get("MISTRAL_STT_MODEL", "voxtral-mini-transcribe-realtime-3-0"),
                                     os.environ.get("MISTRAL_HOST", "api.mistral.ai"),
                                     int(os.environ.get("STREAMING_DELAY_MS", "480")))
    practice = speech is None and os.environ.get("TRY_IT") == "1"
    if practice:      # try-it mode: plays the script back, listens to nothing (never by accident)
        speech = ScriptReplay()
        log.warning("TRY_IT=1: practice mode. Captions are played back from the script, not heard.")
    default_model = os.environ.get("TRANSLATE_MODEL", "google/gemini-3.5-flash-lite")
    if translator is None:
        if os.environ.get("OPENROUTER_API_KEY"):
            translator = OpenRouterTranslator(os.environ["OPENROUTER_API_KEY"], default_model)
        elif os.environ.get("DEEPL_API_KEY"):
            translator = DeepLTranslator(os.environ["DEEPL_API_KEY"])
        elif os.environ.get("MISTRAL_API_KEY"):
            translator = MistralTranslator(os.environ["MISTRAL_API_KEY"],
                                           os.environ.get("MISTRAL_TRANSLATE_MODEL", "mistral-small-latest"),
                                           os.environ.get("MISTRAL_HOST", "api.mistral.ai"))
        else:
            translator = NoTranslator()
    app = web.Application(middlewares=[headers], client_max_size=6_000_000)
    store = Store(data_dir)
    app["store"] = store
    app["password"] = password
    app["secret"] = (os.environ.get("SESSION_SECRET") or secrets.token_hex(32)).encode()
    app["secure_cookies"] = os.environ.get("INSECURE_COOKIES") != "1"
    app["public_url"] = public if public is not None else os.environ.get("PUBLIC_URL", "")
    app["speech_ready"] = speech is not None
    app["practice"] = practice
    if practice and not store.productions():
        _add_sample(store)
    app["pending"] = {}
    app["wrong"] = {}               # connection -> times of recent wrong passwords
    app["audio"] = {}               # production id -> the device sending its sound
    app["shows"] = {}               # production id -> its live show
    app["speech"] = speech
    app["translator"] = translator
    app["default_translate_model"] = default_model
    use_translate_model(app, store.settings().get("translate_model"))

    async def on_cleanup(app):
        for owner in app["audio"].values():
            if owner.get("grace") and not owner["grace"].done():
                owner["grace"].cancel()
        for show in app["shows"].values():
            await show.stop()
        await translator.close()

    app.on_cleanup.append(on_cleanup)
    r = app.router
    r.add_get("/", page("phone.html"))
    r.add_get("/p/{pid}", page("phone.html"))
    r.add_get("/plays", plays)
    r.add_get("/state", state)
    r.add_get("/ws", phone_ws)
    r.add_get("/qr.svg", qr_svg)
    r.add_get("/help", page("help.html"))
    r.add_get("/login", login_page)
    r.add_post("/login", login)
    r.add_get("/logout", logout)
    r.add_get("/setup", private(page("setup.html")))
    # Easy addresses for staff who forget /setup (20 November).
    for alias in ("/staff", "/admin"):
        r.add_get(alias, staff_redirect)
    r.add_get("/setup/captions", manager_only(page("captions.html")))
    r.add_get("/setup/passwords", manager_only(page("passwords.html")))
    r.add_get("/api/passwords", passwords_info)
    r.add_post("/api/passwords", set_password)
    r.add_get("/setup/sign", private(page("sign.html")))
    r.add_get("/next", private(page("next.html")))
    r.add_get("/setup/template.csv", manager_only(template))
    r.add_get("/api/overview", overview)
    r.add_get("/api/timing", timing)
    r.add_get("/api/compare", compare_models)
    r.add_get("/api/heard", heard)
    r.add_get("/api/productions/{pid}", production_detail)
    r.add_post("/api/active", set_active)
    r.add_post("/api/settings", save_settings)
    r.add_post("/api/try-translation", try_translation)
    r.add_post("/api/mute", mute)
    r.add_post("/api/cue", cue)
    r.add_post("/api/productions", create_production)
    r.add_post("/api/productions/{pid}", update_production)
    r.add_post("/api/productions/{pid}/delete", delete_production)
    r.add_post("/api/productions/{pid}/check", check_upload)
    r.add_post("/api/productions/{pid}/save", save_upload)
    r.add_get("/ws/control", control_ws)
    r.add_get("/ws/audio", audio_ws)
    r.add_static("/static", STATIC, append_version=False)
    return app


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    web.run_app(make_app(), port=int(os.environ.get("PORT", "8080")), access_log=None)


if __name__ == "__main__":
    main()
