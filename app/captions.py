"""Read and check caption tables (CSV or Excel).

One row per line. Required on every row: Français and English text. Any other
column named after a language (for example "Español" or "es") becomes an extra
language on the phones.

Character names go in the table too, beside each language: "speaker Français",
"speaker English", "speaker 中文" (21 November: staff prepare the tables, and
typing every name again after the upload made no sense). A plain "speaker" column
gives the name used where a language has none.
"""
import csv
import io
import re
import unicodedata

LANGUAGES = {
    "fr": "Français", "en": "English", "es": "Español", "de": "Deutsch", "it": "Italiano",
    "pt": "Português", "nl": "Nederlands", "pl": "Polski", "uk": "Українська", "ru": "Русский",
    "ar": "العربية", "fa": "فارسی", "zh": "中文", "ja": "日本語", "ko": "한국어", "hi": "हिन्दी",
    "pa": "ਪੰਜਾਬੀ", "ur": "اردو", "tl": "Tagalog", "vi": "Tiếng Việt", "tr": "Türkçe",
    "el": "Ελληνικά", "he": "עברית", "so": "Soomaali", "ht": "Kreyòl ayisyen", "iu": "ᐃᓄᒃᑎᑐᑦ",
}
ALIASES = {
    "french": "fr", "francais": "fr", "anglais": "en", "english": "en", "spanish": "es",
    "espanol": "es", "german": "de", "allemand": "de", "italian": "it", "italien": "it",
    "portuguese": "pt", "portugais": "pt", "dutch": "nl", "polish": "pl", "ukrainian": "uk",
    "russian": "ru", "arabic": "ar", "arabe": "ar", "persian": "fa", "farsi": "fa",
    "chinese": "zh", "chinois": "zh", "mandarin": "zh", "japanese": "ja", "korean": "ko",
    "hindi": "hi", "punjabi": "pa", "urdu": "ur", "tagalog": "tl", "filipino": "tl",
    "vietnamese": "vi", "turkish": "tr", "greek": "el", "hebrew": "he", "somali": "so",
    "haitian creole": "ht", "creole": "ht", "inuktitut": "iu", "espagnol": "es",
}
SPEAKER = {"speaker", "personnage", "character", "who", "role", "rôle", "nom", "name"}
IGNORED = {"note", "notes", "listen_for", "ref_time", "time", "id", "#", "line", "ligne", "cue"}
FIRST = ("fr", "en")          # listed first when a table has them
NAME_MAX = 60


def _plain(text):
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", text).strip().lower()


def language_name(code):
    return LANGUAGES.get(code, code)


def column_language(header):
    """The language code a column header names, or None."""
    raw = str(header or "").strip()
    plain = _plain(raw)
    for code, name in LANGUAGES.items():
        # Compare the name as written first: non-Latin names (中文, العربية) have no plain form.
        if raw.lower() == code or raw.casefold() == name.casefold() or (plain and plain == _plain(name)):
            return code
    plain = re.sub(r"\s*\(.*\)$", "", plain)
    return ALIASES.get(plain)


def speaker_column_language(header):
    """For a character-name column such as "speaker 中文" or "Personnage (Français)": its language
    code. "" for a plain speaker column, None for any other column."""
    raw = str(header or "").strip()
    m = re.match(r"(?i)^\s*(speaker|personnage|character|name|nom|role|rôle|who)\b[\s:·–-]*\(?\s*(.+?)\s*\)?\s*$", raw)
    if m and column_language(m.group(2)):
        return column_language(m.group(2))
    # checked second: the plain form drops non-Latin letters, so "speaker 中文" would look plain
    return "" if _plain(raw) in SPEAKER else None


def read_rows(filename, data):
    """Rows as lists of strings from CSV or XLSX bytes."""
    name = (filename or "").lower()
    if name.endswith(".xlsx") or data[:2] == b"PK":
        from openpyxl import load_workbook
        sheet = load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0]
        return [["" if v is None else str(v) for v in row] for row in sheet.iter_rows(values_only=True)]
    text = None
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("The file could not be read as text.")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return [row for row in csv.reader(io.StringIO(text), dialect)]


def check_table(rows, spoken=None):
    """Check a table. Returns a dict with ok, problems, notes, lines, languages, characters and preview.
    spoken: the language the actors speak; the table needs it, because captions move by matching
    the actors' words to that column."""
    rows = [r for r in rows if any(str(c).strip() for c in r)]
    result = {"ok": False, "problems": [], "notes": [], "lines": [], "languages": [], "ignored": [],
              "characters": [], "count": 0}
    if not rows:
        result["problems"].append("The file has no rows.")
        return result
    header = [str(h).strip() for h in rows[0]]
    columns, name_cols, speaker_col = {}, {}, None
    for i, h in enumerate(header):
        who = speaker_column_language(h)
        if who == "" and speaker_col is None:
            speaker_col = i
            continue
        if who and who not in name_cols:
            name_cols[who] = i
            continue
        code = column_language(h)
        if code and code not in columns:
            columns[code] = i
        elif h:
            result["ignored"].append(h)
    # Any theatre may caption in one language, Odyssey included (10 December: "all agencies should
    # be able to use one language only including odyssey"). French and English come first when present.
    if not columns:
        result["problems"].append("No language column. Name a column for the language of the captions, "
                                  "for example English or Français.")
    elif spoken and spoken not in columns:
        result["problems"].append(f"The actors speak {language_name(spoken)}, so the table needs a "
                                  f"{language_name(spoken)} column: the app follows the actors by matching "
                                  f"their words to it.")
    for code in name_cols:
        if code not in columns:
            result["ignored"].append(header[name_cols[code]])
    name_cols = {c: i for c, i in name_cols.items() if c in columns}
    body = rows[1:]
    order = [c for c in FIRST if c in columns] + sorted(c for c in columns if c not in FIRST)
    result["languages"] = [{"code": c, "name": language_name(c)} for c in order]
    missing = {c: [] for c in order}
    for n, row in enumerate(body, start=1):
        cell = lambda i: str(row[i]).strip() if i is not None and i < len(row) else ""
        texts = {c: cell(columns[c]) for c in order}
        for c in order:
            if not texts[c]:
                missing[c].append(n)
        names = {c: cell(name_cols[c])[:NAME_MAX] for c in order if c in name_cols and cell(name_cols[c])}
        # The character: the plain speaker column, otherwise its name in the first language that has one.
        speaker = cell(speaker_col)[:NAME_MAX] or next((names[c] for c in order if c in names), "")
        result["lines"].append({"n": n, "speaker": speaker, "names": names, "text": texts})
    result["count"] = len(body)
    if not body:
        result["problems"].append("The table has a heading row but no lines.")
    result["missing"] = {c: v for c, v in missing.items() if v}
    # Every language the table offers is needed on every line: never filled by machine translation.
    for c in order:
        if missing[c]:
            extra = " Fill it in or remove that column." if len(order) > 1 else ""
            result["problems"].append(_missing_text(language_name(c), missing[c], len(body)) + extra)
    result["characters"], result["notes"] = _characters(result["lines"], order, name_cols)
    result["ok"] = not result["problems"]
    return result


def _characters(lines, order, name_cols):
    """Each character once, with the name used most in each language, and plain notes about
    lines with no name and characters with two names in one language. Notes never block saving."""
    chars, notes = {}, []
    for line in lines:
        if line["speaker"]:
            per = chars.setdefault(line["speaker"], {c: {} for c in order})
            for c, name in line["names"].items():
                per[c][name] = per[c].get(name, 0) + 1
    out = [{"speaker": s, "names": {c: max(v, key=v.get) for c, v in per.items() if v}} for s, per in chars.items()]
    for c in order:
        if c not in name_cols:
            continue
        gaps = [l["n"] for l in lines if l["speaker"] and c not in l["names"]]
        if gaps:
            notes.append(f"{language_name(c)}: no character name on {_numbers(gaps)}. "
                         f"Phones show the name from the speaker column there, or the French name.")
        for s, per in chars.items():
            if len(per[c]) > 1:
                notes.append(f"{language_name(c)}: {s} has more than one name ("
                             + ", ".join(sorted(per[c], key=per[c].get, reverse=True)) + "). Use one name.")
    return out, notes


def _numbers(numbers):
    word = "line" if len(numbers) == 1 else "lines"
    return f"{word} " + ", ".join(str(n) for n in numbers[:10]) + (" …" if len(numbers) > 10 else "")


def _missing_text(name, numbers, total):
    if len(numbers) == total:
        return f"{name} is missing on all {total} lines."
    shown = ", ".join(str(n) for n in numbers[:10]) + (" …" if len(numbers) > 10 else "")
    return f"{name} is missing on {len(numbers)} of {total} lines: {shown}."


RTL = {"ar", "he", "fa", "ur", "ps", "yi"}
LATIN = {"fr", "en", "es", "de", "it", "pt", "nl", "pl", "tl", "vi", "tr", "so", "ht"}


def line_names(line, codes, old_names=None):
    """A line's character name in every language: from the table, else from names typed on the
    setup page before 21 November (kept until the next upload), else the speaker column."""
    speaker = line.get("speaker", "")
    typed = (old_names or {}).get(speaker) or {}
    given = line.get("names") or {}
    return {c: given.get(c) or typed.get(c) or speaker for c in codes}
