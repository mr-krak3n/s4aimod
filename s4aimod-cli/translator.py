"""Text translation with the Google Translate web service (no key; it sends the texts to Google)."""

import json
import re
import time
import urllib.parse
import urllib.request

from .core.errors import S4Error
from .res import stbl

URL = "https://translate.googleapis.com/translate_a/single"

NAMES = {
    "chinese_simplified": "zh-CN", "chinese_traditional": "zh-TW", "zh": "zh-CN", "czech": "cs-CZ",
    "danish": "da-DK", "dutch": "nl-NL", "english": "en-US", "finnish": "fi-FI", "french": "fr-FR",
    "german": "de-DE", "italian": "it-IT", "japanese": "ja-JP", "korean": "ko-KR", "norwegian": "no-NO",
    "polish": "pl-PL", "portuguese": "pt-BR", "russian": "ru-RU", "spanish": "es-ES", "swedish": "sv-SE",
}

# what the game interprets and the translator must not touch: {0.SimFirstName}, {M0.he}, <b>, <font color="…">
_TOKEN = re.compile(r"\{[^{}]*\}|<[^<>]*>")
_MARK = re.compile(r"⟦\s*(\d+)\s*⟧")


def locale_code(text):
    """Language (es-ES, es or spanish) -> language code of an STBL."""
    return stbl.parse_locale(NAMES.get(text.lower(), text))


def google_code(code):
    """Language code of an STBL -> translator code."""
    name = stbl.LOCALES[code]
    return name if name.startswith("zh") else name.split("-")[0]


def fetch(text, source, target):
    """One request to the translator; `source` may be "auto"."""
    data = urllib.parse.urlencode({"client": "gtx", "dt": "t", "dj": "1", "sl": source, "tl": target,
                                   "q": text}).encode("ascii")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(URL, data), timeout=30) as r:
                doc = json.loads(r.read().decode("utf-8"))
            out = "".join(s.get("trans", "") for s in doc["sentences"])
            if out:
                return out
            error = "empty response"
        except (OSError, ValueError, LookupError, TypeError, AttributeError) as e:
            error = f"{type(e).__name__}: {e}"
        if attempt < 2:
            time.sleep(2 ** attempt)
    raise S4Error("TOOL_FAILED", f"the translator is not responding: {error}")


def _letters(text):
    return any(c.isalpha() for c in text)


def _part(text, source, target):
    """Translates keeping the spaces and line breaks at the ends."""
    core = text.strip()
    if not _letters(core):
        return text
    start = text.index(core)
    return text[:start] + fetch(core, source, target) + text[start + len(core):]


def needed(text):
    """Is there anything left to translate once the tokens are removed?"""
    return _letters(_TOKEN.sub("", text))


def translate(text, source, target):
    """Translates `text` leaving its tokens intact."""
    if not needed(text):
        return text
    tokens = _TOKEN.findall(text)
    if not tokens:
        return _part(text, source, target)
    numbers = iter(range(len(tokens)))
    out = _part(_TOKEN.sub(lambda m: f"⟦{next(numbers)}⟧", text), source, target)
    if sorted(int(n) for n in _MARK.findall(out)) == list(range(len(tokens))):
        return _MARK.sub(lambda m: tokens[int(m[1])], out)
    # the translator has damaged some mark: translated in pieces, with the tokens apart
    parts = _TOKEN.split(text)
    out = [_part(parts[0], source, target)]
    for token, part in zip(tokens, parts[1:]):
        out += [token, _part(part, source, target)]
    return "".join(out)
