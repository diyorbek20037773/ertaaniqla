"""Uzbek Latin, 1995 spelling → 2027 alphabet (Law OʻRQ-1184 of 21.10.2026, in force 22.04.2027).

The law replaces four letters and keeps the tutuq belgisi as a separate sign:

* oʻ → ö · gʻ → ğ · sh → ş · ch → ç   (Oʻzbekiston → Özbekiston, shahar → şahar, bogʻcha → boğça)
* ng was a letter of its own and is now plain n + g, which is already how it is written
* the tutuq belgisi stays as ʼ (U+02BC): maʼno, taʼlim; sʼh keeps s and h apart (Isʼhoq)

Content stays stored in the 1995 spelling (CMS, .po files, seed data); `UzLatin2027Middleware`
converts the visible text of `/uz/` pages on the way out, the same way `/oz/` makes Cyrillic
(D-049, D-115). Brand names, URLs, e-mail addresses, @handles, #hashtags, domain names,
[[placeholders]] and anything marked `translate="no"` / `data-no-translit` are left alone.
"""

from __future__ import annotations

import datetime as dt
import re
from functools import lru_cache
from typing import Any

from apps.core import uzcyrl

LAW_IN_FORCE = dt.date(2027, 4, 22)

# Latin words with sh/ch that are not Uzbek (they keep their spelling); lower-case.
KEEP_LATIN = uzcyrl.KEEP_LATIN | {
    "chrome",
    "fresh",
    "flash",
    "push",
    "touch",
    "smartwatch",
    "chat",
    "chatbot",
    "dashboard",
    "cache",
}

PROTECTED_RE = re.compile(
    uzcyrl.PROTECTED_RE.pattern
    + r"|[@#]\w+"  # Telegram @names and #hashtags
    + r"|\b[\w-]+(?:\.[\w-]+)*\.(?:uz|ru|com|org|net|io|me|info|gov)\b"  # bare domain names
)
WORD_RE = re.compile(
    r"[A-Za-zÖöĞğŞşÇç](?:[A-Za-zÖöĞğŞşÇç]|"
    + uzcyrl._APOS
    + r"(?=[A-Za-zÖöĞğŞşÇç])|(?<=[OoGg])"
    + uzcyrl._APOS
    + r")*"
)

_PAIRS = {
    ("o", uzcyrl.TURNED_COMMA): "ö",
    ("g", uzcyrl.TURNED_COMMA): "ğ",
    ("s", "h"): "ş",
    ("c", "h"): "ç",
}


def _is_all_caps(word: str) -> bool:
    letters = [c for c in word if c.lower() != c.upper()]  # cased letters; ʻ/ʼ have no case
    return len(letters) > 1 and all(c.isupper() for c in letters)


@lru_cache(maxsize=50_000)
def convert_word(word: str) -> str:
    """One Latin word in the 1995 spelling → the 2027 alphabet (case kept, ʻ/ʼ normalised)."""
    if word.lower() in KEEP_LATIN or uzcyrl.ROMAN_RE.match(word):
        return word
    normalised = uzcyrl._normalise(word)
    if not re.search(r"[sScC][hH]|" + uzcyrl.TURNED_COMMA, normalised):
        return normalised
    all_caps = _is_all_caps(word)
    out: list[str] = []
    i = 0
    while i < len(normalised):
        pair = (normalised[i].lower(), normalised[i + 1 : i + 2].lower())
        new = _PAIRS.get(pair)
        if new:
            out.append(new.upper() if normalised[i].isupper() or all_caps else new)
            i += 2
            continue
        out.append(normalised[i])
        i += 1
    return "".join(out)


def _convert_plain(text: str) -> str:
    return WORD_RE.sub(lambda m: convert_word(m.group(0)), text)


def convert(text: str) -> str:
    """Plain text in the 1995 spelling → 2027 alphabet; protected chunks untouched."""
    if not text or not re.search(r"[A-Za-z]", text):
        return text
    text = uzcyrl.ESCAPED_APOSTROPHE_RE.sub("'", text)
    parts: list[str] = []
    last = 0
    for match in PROTECTED_RE.finditer(text):
        parts.append(_convert_plain(text[last : match.start()]))
        parts.append(match.group(0))
        last = match.end()
    parts.append(_convert_plain(text[last:]))
    return "".join(parts)


def convert_html(html: str) -> str:
    """The visible text of an HTML document (same rules as the Cyrillic version)."""
    return uzcyrl.transliterate_html(html, convert)


def convert_json_value(value: Any, key: str = "") -> Any:
    return uzcyrl.transliterate_json_value(value, key, convert)


# --- back to the 1995 spelling (search queries typed in the new alphabet) -------------------

_TO_1995 = str.maketrans(
    {
        "ö": "o" + uzcyrl.TURNED_COMMA,
        "Ö": "O" + uzcyrl.TURNED_COMMA,
        "ğ": "g" + uzcyrl.TURNED_COMMA,
        "Ğ": "G" + uzcyrl.TURNED_COMMA,
        "ş": "sh",
        "Ş": "Sh",
        "ç": "ch",
        "Ç": "Ch",
    }
)


NEW_LETTERS = "ÖöĞğŞşÇç"


def to_1995(text: str) -> str:
    """2027 letters → the 1995 spelling the content is stored in (Özbek → Oʻzbek)."""
    if not any(c in NEW_LETTERS for c in text):
        return text
    return WORD_RE.sub(lambda m: _word_to_1995(m.group(0)), text)


def _word_to_1995(word: str) -> str:
    old = word.translate(_TO_1995)
    return old.upper() if _is_all_caps(word) else old


# --- switch -----------------------------------------------------------------------------------


def is_enabled(today: dt.date | None = None) -> bool:
    """`UZ_LATIN_2027`: "on", "off" or "auto" (= from the day the law is in force)."""
    from django.conf import settings
    from django.utils import timezone

    mode = str(getattr(settings, "UZ_LATIN_2027", "auto")).strip().lower()
    if mode in {"on", "1", "true", "yes"}:
        return True
    if mode in {"off", "0", "false", "no"}:
        return False
    return (today or timezone.localdate()) >= LAW_IN_FORCE
