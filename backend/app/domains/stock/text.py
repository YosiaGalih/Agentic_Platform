"""Text of stock metadata, ideas and content facts (docs/phase-3/DESIGN.md sections 5.3 and 7).

Everything here ends up in a marketplace CSV or on an approval screen, so it is refused, never rewritten:
- NFC; no control, format (bidi controls and zero-width characters; the joiners aside), surrogate, private-use
  or separator characters and no variation selectors (``INVISIBLE_CHARACTER``); one line except notes;
- CSV formula defence: a title, description, keyword or release name may not start with ``= + - @``, a tab
  or a carriage return, even after leading spaces (``FORMULA_PREFIX``);
- no comma where a CSV list uses one: titles (Adobe), keywords and release names (``COMMA_NOT_ALLOWED``);
- bounds from section 5.3 (``EMPTY``, ``TOO_LONG``, ``TOO_MANY``). Marketplace limits are the checklist's job.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

TITLE_MAX = 200
DESCRIPTION_MAX = 200
KEYWORD_MAX = 50
KEYWORDS_MAX = 50
RELEASE_NAME_MAX = 100
RELEASE_NAMES_MAX = 10
CATEGORY_MAX = 100

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_INVISIBLE_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Zl", "Zp"})
# Letters that draw nothing (Hangul fillers): not format characters, but as invisible as one. The joiners
# U+200C/U+200D are format characters (Cf) and are refused with the rest, as `make unicode-scan` does
# (DESIGN 7).
_BLANK_LETTERS = frozenset("\u115f\u1160\u3164\uffa0")
_VARIATION_SELECTORS = re.compile("[\u180b-\u180f\ufe00-\ufe0f\U000e0100-\U000e01ef]")


class TextRejected(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _check_characters(text: str, *, allowed: frozenset[str] = frozenset()) -> None:
    if _VARIATION_SELECTORS.search(text):
        raise TextRejected("INVISIBLE_CHARACTER")
    for char in text:
        if char in allowed:
            continue
        if char in _BLANK_LETTERS or unicodedata.category(char) in _INVISIBLE_CATEGORIES:
            raise TextRejected("INVISIBLE_CHARACTER")


def reject_invisible(text: str, *, allowed: frozenset[str] = frozenset()) -> None:
    """The character rule above, for other text an agent writes (client drafts): ``TextRejected``."""
    _check_characters(text, allowed=allowed)


def without_invisible(text: str) -> str:
    """The text without those characters, for what a model writes and people only read (video plans)."""
    return "".join(
        char
        for char in _VARIATION_SELECTORS.sub("", text)
        if char not in _BLANK_LETTERS and unicodedata.category(char) not in _INVISIBLE_CATEGORIES
    )


def _csv_cell(value: str, *, max_length: int, comma: bool) -> str:
    text = unicodedata.normalize("NFC", value)
    if text.lstrip(" ").startswith(_FORMULA_PREFIXES):
        raise TextRejected("FORMULA_PREFIX")
    _check_characters(text)
    text = text.strip()
    if not text:
        raise TextRejected("EMPTY")
    if text.startswith(_FORMULA_PREFIXES):
        raise TextRejected("FORMULA_PREFIX")
    if not comma and "," in text:
        raise TextRejected("COMMA_NOT_ALLOWED")
    if len(text) > max_length:
        raise TextRejected("TOO_LONG")
    return text


def clean_title(value: str) -> str:
    return _csv_cell(value, max_length=TITLE_MAX, comma=False)


def clean_description(value: str) -> str:
    return _csv_cell(value, max_length=DESCRIPTION_MAX, comma=True)


def clean_keywords(values: Iterable[str]) -> list[str]:
    """Lowercase, stripped, unique in first-seen order; 1 to 50 of them after duplicates are dropped."""
    keywords: list[str] = []
    for value in values:
        keyword = _csv_cell(value, max_length=KEYWORD_MAX, comma=False).lower()
        if keyword not in keywords:
            keywords.append(keyword)
            if len(keywords) > KEYWORDS_MAX:
                raise TextRejected("TOO_MANY")
    if not keywords:
        raise TextRejected("EMPTY")
    return keywords


def clean_category(value: str) -> str:
    """A marketplace category name or code: it lands in a package CSV cell, where several are comma-joined."""
    return _csv_cell(value, max_length=CATEGORY_MAX, comma=False)


def clean_release_names(values: Iterable[str]) -> list[str]:
    names = [_csv_cell(value, max_length=RELEASE_NAME_MAX, comma=False) for value in values]
    if len(names) > RELEASE_NAMES_MAX:
        raise TextRejected("TOO_MANY")
    return names


def clean_line(value: str, *, max_length: int) -> str:
    """A short single-line value that never reaches a CSV (the AI tool's name, an idea's title)."""
    text = unicodedata.normalize("NFC", value)
    _check_characters(text)
    text = text.strip()
    if not text:
        raise TextRejected("EMPTY")
    if len(text) > max_length:
        raise TextRejected("TOO_LONG")
    return text


def clean_note(value: str | None, *, max_length: int) -> str | None:
    """Multi-line text (a content note, a concept, a reason): line breaks and tabs are kept, blank is None."""
    if value is None:
        return None
    text = unicodedata.normalize("NFC", value).replace("\r\n", "\n")
    _check_characters(text, allowed=frozenset("\n\t"))
    text = text.strip()
    if not text:
        return None
    if len(text) > max_length:
        raise TextRejected("TOO_LONG")
    return text
