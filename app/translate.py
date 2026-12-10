"""Live machine translation for AI guesses (OpenRouter or Mistral chat API).

Only the short heard text of AI guesses is translated, into the production's
other languages. Results are labelled machine translated on the phones.
"""
import json
import logging

import aiohttp

from .captions import language_name

log = logging.getLogger("translate")


class MistralTranslator:
    """Any OpenAI-style chat service: Mistral, or OpenRouter (see OpenRouterTranslator)."""
    extra = {}
    least_thinking = {}

    def __init__(self, api_key, model="mistral-small-latest", host="api.mistral.ai"):
        self.api_key = api_key
        self.model = model
        self.url = f"https://{host}/v1/chat/completions"
        self.must_think = set()
        self.label = f"Mistral: {model}"
        self._http = None

    async def translate(self, texts, source, targets, context=None):
        """texts: {"heard": str, "guess": str}. Returns {lang: {"heard":..., "guess":...}}.

        context: nearby lines of the uploaded text, [{"line", "speaker", <lang>: text}].
        With context, the model follows the uploaded text and its uploaded translations,
        keeps what the speaker really changed, and `targets` may include `source`
        (the heard text, corrected from the uploaded text)."""
        if not targets:
            return {}
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession()
        names = {t: language_name(t) for t in targets}
        reply = ("Reply with JSON only: an object whose keys are these language codes "
                 f"{json.dumps(names, ensure_ascii=False)}, each value an object with keys "
                 "\"heard\" and \"guess\" (empty string stays empty).\n\n")
        if context:
            prompt = (
                "You write live AI subtitles for a live event: a play, a sermon, a speech or a talk. "
                "The text was uploaded ahead of time with its translations. Below are the uploaded "
                "lines near where the speaker is, then the words a speech recogniser just heard "
                f"(spoken language: {language_name(source)}). The recogniser makes mistakes; bracketed "
                "placeholders such as [someone] stand for removed words.\n"
                "Rules:\n"
                "1. If the heard words are part of an uploaded line, write that part using the uploaded "
                "wording in each language, and the uploaded translation for the other languages. "
                "Correct recognition mistakes from the uploaded text.\n"
                "2. Keep real changes the speaker made (a word or phrase added, dropped or changed) and "
                "carry the same change into every language.\n"
                "3. Cover only what was heard: if only part of a line was heard, give only that part.\n"
                "4. If the heard words are not in the uploaded text (an ad-lib), translate them "
                "faithfully, and in the spoken language give them as heard.\n"
                "5. \"guess\": the rest of that same uploaded line after the heard words, in each "
                "language; empty if the line is finished or the words were not in the uploaded text. "
                "Never a following line.\n"
                "6. Translate bracketed placeholders; add nothing; do not explain.\n"
                + reply
                + "Uploaded lines:\n" + json.dumps(context, ensure_ascii=False)
                + "\n\nHeard:\n" + json.dumps(texts, ensure_ascii=False))
        else:
            prompt = (
                "Translate these short pieces of spoken words heard by a speech recogniser at a live event. "
                f"Source language: {language_name(source)}. Keep the tone, keep bracketed placeholders "
                "such as [someone] translated, do not add anything, do not explain. "
                + reply + json.dumps(texts, ensure_ascii=False))
        body = {"model": self.model, "temperature": 0.2, "response_format": {"type": "json_object"},
                "max_tokens": 800 if context else 400, "messages": [{"role": "user", "content": prompt}], **self.extra}
        if self.model in self.must_think:
            body.update(self.least_thinking)
        data = None
        for _ in range(2):
            async with self._http.post(self.url, json=body, timeout=aiohttp.ClientTimeout(total=8),
                                       headers={"Authorization": f"Bearer {self.api_key}"}) as r:
                if r.status < 400:
                    data = await r.json()
                    break
                problem = (await r.text())[:300]
            # Some models can't turn thinking off: ask for the least thinking instead, and remember.
            if r.status == 400 and "reasoning" in problem.lower() and self.least_thinking \
                    and self.model not in self.must_think:
                self.must_think.add(self.model)
                body.update(self.least_thinking)
                continue
            raise RuntimeError(f"{r.status}: {problem}")
        if data is None:
            raise RuntimeError(f"{r.status}: {problem}")
        content = data["choices"][0]["message"]["content"].strip()
        if content.startswith("```"):
            content = content.strip("`").split("\n", 1)[-1]
        out = json.loads(content)
        return {t: {"heard": str((out.get(t) or {}).get("heard", "")),
                    "guess": str((out.get(t) or {}).get("guess", ""))} for t in targets}

    async def close(self):
        if self._http:
            await self._http.close()


class OpenRouterTranslator(MistralTranslator):
    """OpenRouter. Asks for providers that do not keep or train on the text."""

    def __init__(self, api_key, model="google/gemini-3.5-flash-lite"):
        super().__init__(api_key, model)
        self.url = "https://openrouter.ai/api/v1/chat/completions"
        self.label = f"OpenRouter: {model}"
        # Fastest provider first (18 November: speed and accuracy before cost);
        # only providers that do not keep or train on the text.
        self.extra = {"provider": {"data_collection": "deny", "sort": "latency"}, "reasoning": {"enabled": False}}
        # For models that must think: as little as possible, kept out of the reply, with room for it.
        self.least_thinking = {"reasoning": {"effort": "minimal", "exclude": True}, "max_tokens": 1200}
        self.must_think = set()


class NoTranslator:
    """Used when no key is set, and in tests: marks text as untranslated."""
    label = "none (no translation key set)"

    async def translate(self, texts, source, targets, context=None):
        return {}

    async def close(self):
        pass


DEEPL_CODES = {"en": "EN-GB", "pt": "PT-PT", "zh": "ZH-HANS"}


class DeepLTranslator:
    """DeepL API (Free keys end in ':fx' and use api-free.deepl.com)."""
    label = "DeepL"

    def __init__(self, api_key):
        self.api_key = api_key
        host = "api-free.deepl.com" if api_key.endswith(":fx") else "api.deepl.com"
        self.url = f"https://{host}/v2/translate"
        self._http = None

    async def translate(self, texts, source, targets, context=None):
        targets = [t for t in targets if t != source]   # DeepL cannot use the uploaded text
        if not targets:
            return {}
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession()
        items = [texts.get("heard", ""), texts.get("guess", "")]
        out = {}
        for target in targets:
            body = {"text": [t or " " for t in items], "source_lang": source.upper(),
                    "target_lang": DEEPL_CODES.get(target, target.upper())}
            async with self._http.post(self.url, json=body, timeout=aiohttp.ClientTimeout(total=8),
                                       headers={"Authorization": f"DeepL-Auth-Key {self.api_key}"}) as r:
                r.raise_for_status()
                data = await r.json()
            tr = [t["text"].strip() for t in data["translations"]]
            out[target] = {"heard": tr[0], "guess": tr[1] if items[1] else ""}
        return out

    async def close(self):
        if self._http:
            await self._http.close()
