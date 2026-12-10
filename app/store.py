"""Productions and settings, kept as small JSON files in DATA_DIR (backed up by Elestio).

Scripts are stored only here, never in Git.
"""
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import tempfile
from pathlib import Path

DEFAULT_SETTINGS = {"active": None, "ai_offered": True, "human_enabled": False, "noise_filter": False,
                    "translate_model": None,
                    "theatre_name": None}   # None: THEATRE_NAME from the server settings   # None: use TRANSLATE_MODEL from the server settings
TITLE_MAX, YOUTUBE_MAX = 120, 300
log = logging.getLogger("store")



def _scrypt(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32).hex()


class Store:
    def __init__(self, root):
        self.root = Path(root)
        (self.root / "productions").mkdir(parents=True, exist_ok=True)
        self._settings = None       # kept in memory: read on every phone update
        self._summaries = {}        # file name -> (file version, summary) for the play list

    def _write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)

    def settings(self):
        if self._settings is None:
            path = self.root / "settings.json"
            try:
                data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            except ValueError:
                log.warning("settings.json could not be read; using the standard settings")
                data = {}
            self._settings = {**DEFAULT_SETTINGS, **data}
        return dict(self._settings)

    def save_settings(self, **changes):
        data = {**self.settings(), **{k: v for k, v in changes.items() if k in DEFAULT_SETTINGS}}
        self._write(self.root / "settings.json", data)
        self._settings = data
        return dict(data)

    # ---------- role passwords (operator, manager) ----------
    # Only a salted scrypt hash is kept, never the password. The admin password is the
    # server's SETUP_PASSWORD and is not stored here.
    def _passwords(self):
        path = self.root / "passwords.json"
        try:
            return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except ValueError:
            log.warning("passwords.json could not be read; role passwords need setting again")
            return {}

    def password_set(self, role):
        return role in self._passwords()

    def password_token(self, role):
        """Changes whenever the password changes, so older sign-ins stop working."""
        entry = self._passwords().get(role)
        return entry["salt"] if entry else None

    def set_password(self, role, password):
        salt = os.urandom(16).hex()
        data = self._passwords()
        data[role] = {"salt": salt, "hash": _scrypt(password, salt)}
        self._write(self.root / "passwords.json", data)
        try:
            os.chmod(self.root / "passwords.json", 0o600)
        except OSError:
            pass

    def check_password(self, role, password):
        entry = self._passwords().get(role)
        if not entry:
            _scrypt(password, "0" * 32)          # same work either way
            return False
        return hmac.compare_digest(_scrypt(password, entry["salt"]), entry["hash"])

    def _path(self, pid):
        if not re.fullmatch(r"[a-z0-9-]{1,40}", pid or ""):
            raise KeyError(pid)
        return self.root / "productions" / f"{pid}.json"

    def productions(self):
        """Summaries of every production. A file is read again only when it has changed;
        a damaged file is left out (and logged) rather than breaking the list for everyone."""
        out, seen = [], set()
        for p in sorted((self.root / "productions").glob("*.json")):
            seen.add(p.name)
            try:
                st = p.stat()
                version = (st.st_mtime_ns, st.st_size)
                cached = self._summaries.get(p.name)
                if cached and cached[0] == version:
                    out.append(dict(cached[1]))
                    continue
                d = json.loads(p.read_text(encoding="utf-8"))
                summary = {k: d.get(k) for k in ("id", "title", "title_fr", "author", "author_fr", "youtube", "spoken", "languages")} | \
                          {"count": len(d.get("lines", []))}
                summary["title"] = str(summary["title"] or d.get("id") or p.stem)
                summary["title_fr"] = str(summary["title_fr"] or "")
                summary["author"] = str(summary["author"] or "")
                summary["author_fr"] = str(summary["author_fr"] or "")
            except (OSError, ValueError, AttributeError) as problem:
                log.warning("production file %s could not be read: %s", p.name, problem)
                continue
            self._summaries[p.name] = (version, summary)
            out.append(dict(summary))
        for name in set(self._summaries) - seen:
            del self._summaries[name]
        # in the order staff see them: each play under its name in the language the actors speak
        return sorted(out, key=lambda d: ((d["spoken"] == "fr" and d["title_fr"]) or d["title"]).lower())

    def get(self, pid):
        path = self._path(pid)
        if not path.exists():
            raise KeyError(pid)
        return json.loads(path.read_text(encoding="utf-8"))

    def create(self, title, youtube="", spoken="fr", title_fr="", author="", author_fr=""):
        base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:30] or "play"
        pid = f"{base}-{secrets.token_hex(2)}"
        # title: the English name (also used on staff screens); title_fr: the French name.
        # Phones show a name only when both are given (19 November: screens before the
        # language is chosen must be bilingual).
        data = {"id": pid, "title": title.strip()[:TITLE_MAX], "title_fr": title_fr.strip()[:TITLE_MAX],
                "author": author.strip()[:TITLE_MAX], "author_fr": author_fr.strip()[:TITLE_MAX], "youtube": youtube.strip()[:YOUTUBE_MAX],
                "spoken": spoken, "languages": [], "lines": []}
        self._write(self._path(pid), data)
        return data

    def update(self, pid, **changes):
        data = self.get(pid)
        for k in ("title", "title_fr", "author", "author_fr", "youtube", "spoken", "languages", "lines", "names"):
            if k in changes:
                data[k] = changes[k]
        data["title"] = str(data.get("title") or "")[:TITLE_MAX]
        data["title_fr"] = str(data.get("title_fr") or "")[:TITLE_MAX]
        # author or speaker: "author" in English, "author_fr" in French (21 November: many
        # authors are different in French and English). An empty one uses the other.
        data["author"] = str(data.get("author") or "")[:TITLE_MAX]
        data["author_fr"] = str(data.get("author_fr") or "")[:TITLE_MAX]
        data["youtube"] = str(data.get("youtube") or "")[:YOUTUBE_MAX]
        self._write(self._path(pid), data)
        return data

    def delete(self, pid):
        path = self._path(pid)
        if path.exists():
            path.unlink()
