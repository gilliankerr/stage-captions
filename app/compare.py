"""Compare translation models for AI guesses on the same test lines.

Hidden page /api/compare (signed in). Test lines come from the play chosen on the
setup page: some heard exactly, some with a word missed, some with a word misheard,
some only half heard, and one ad-lib that is not in the text. Each model gets the
same nearby uploaded lines that live AI guesses get. Scores compare its answer with
the uploaded text in every language (100 = the uploaded wording exactly).
"""
import asyncio
import statistics
import time
from difflib import SequenceMatcher

from .guesses import script_context
from .textmatch import words

MODELS = ["google/gemini-3.5-flash-lite", "google/gemini-3.1-flash-lite", "google/gemini-3.5-flash",
          "anthropic/claude-haiku-5.5", "deepseek/deepseek-v4-flash"]
AD_LIB = {"en": "Excuse me, has anyone seen my phone? I left it by the door.",
          "fr": "Excusez-moi, quelqu'un a vu mon téléphone ? Je l'ai laissé près de la porte."}
MISHEARD = {"en": "banana", "fr": "banane"}


def cases(production, count=8):
    """Test lines spread through the uploaded text. Returns [(kind, line or None, heard)]."""
    spoken = production["spoken"]
    rows = production["lines"]
    good = [i for i, r in enumerate(rows) if len(words(r["text"].get(spoken, ""))) >= 7]
    if not good:
        return []
    step = max(1, len(good) // count)
    picks = good[::step][:count]
    kinds = ["exact", "missed word", "misheard word", "half heard"]
    out = []
    for n, i in enumerate(picks):
        kind = kinds[n % len(kinds)]
        ws = rows[i]["text"][spoken].split()
        if kind == "missed word":
            ws = ws[:len(ws) // 2] + ws[len(ws) // 2 + 1:]
        elif kind == "misheard word":
            ws = ws[:len(ws) // 2] + [MISHEARD.get(spoken, "banana")] + ws[len(ws) // 2 + 1:]
        elif kind == "half heard":
            ws = ws[:max(3, len(ws) // 2)]
        out.append((kind, i, " ".join(ws)))
    out.append(("ad-lib", None, AD_LIB.get(spoken, AD_LIB["en"])))
    return out


def similarity(a, b):
    a, b = words(a), words(b)
    if not a and not b:
        return 1.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def score(production, kind, line, answer, code):
    """0-100 for one language. Half heard: the start of the uploaded line. Ad-lib: not an uploaded line."""
    text = answer.get(code, {}).get("heard", "")
    if not text:
        return 0
    rows = production["lines"]
    if line is None:   # ad-lib: must not be turned into some uploaded line
        nearest = max(similarity(text, r["text"].get(code, "")) for r in rows)
        return round(100 * (1 - nearest)) if nearest > 0.5 else 100
    target = rows[line]["text"].get(code, "")
    if kind == "half heard":
        tw = words(target)
        n = len(words(text))
        target = " ".join(tw[:max(n, 1)])
    return round(100 * similarity(text, target))


async def run_model(translator, production, tests):
    spoken = production["spoken"]
    codes = [l["code"] for l in production["languages"]]
    lines = [r["text"].get(spoken, "") for r in production["lines"]]
    results, times, failed, examples = [], [], 0, []
    for kind, line, heard in tests:
        current = line if line is not None else len(lines) // 2
        context = script_context(production, lines, current, heard)
        began = time.monotonic()
        try:
            answer = await translator.translate({"heard": heard, "guess": ""}, spoken, codes, context=context)
        except Exception as problem:
            failed += 1
            examples.append({"kind": kind, "heard": heard, "problem": str(problem)[:200]})
            continue
        times.append(time.monotonic() - began)
        scores = {c: score(production, kind, line, answer, c) for c in codes}
        results.append((kind, scores))
        examples.append({"kind": kind, "heard": heard, "scores": scores,
                         "answer": {c: answer.get(c, {}).get("heard", "") for c in codes}})
    by_lang = {c: round(statistics.mean(s[c] for _, s in results)) if results else 0 for c in codes}
    by_kind = {}
    for kind, s in results:
        by_kind.setdefault(kind, []).append(statistics.mean(s.values()))
    return {"score": round(statistics.mean(by_lang.values())) if results else 0,
            "score_by_language": by_lang,
            "score_by_kind": {k: round(statistics.mean(v)) for k, v in by_kind.items()},
            "typical_s": round(statistics.median(times), 2) if times else None,
            "slowest_s": round(max(times), 2) if times else None,
            "failed": failed, "examples": examples}


async def compare(make_translator, production, models):
    tests = cases(production)
    translators = [make_translator(m) for m in models]
    try:
        done = await asyncio.gather(*(run_model(t, production, tests) for t in translators))
    finally:
        for t in translators:
            await t.close()
    ranked = sorted(zip(models, done), key=lambda md: (-md[1]["score"], md[1]["typical_s"] or 99))
    return {"play": production["title"], "tests": len(tests),
            "ranking": [{"model": m, "score": d["score"], "typical_s": d["typical_s"], "failed": d["failed"]}
                        for m, d in ranked],
            "details": {m: d for m, d in ranked}}
