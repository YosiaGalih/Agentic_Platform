"""Validation of free text accepted from users (and, later, from agents and integrations).

Rejected: NUL and other C0/C1 control characters (single-line fields allow none; multi-line fields
allow tab and newlines) and Unicode bidirectional-override characters, which can make text render
differently from what is stored ("Trojan Source" style spoofing in approval screens).
"""

from __future__ import annotations

import re
import unicodedata

_CONTROL_SINGLE_LINE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_CONTROL_MULTI_LINE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_BIDI_CONTROLS = re.compile("[\u202a-\u202e\u2066-\u2069\u200e\u200f\u061c]")  # escapes: keep source ASCII
# Joiners keep emoji sequences and some scripts intact; every other format character is invisible.
_VISIBLE_FORMAT_CHARACTERS = frozenset("\u200c\u200d")


class TextRejected(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def clean_single_line(value: str, *, max_length: int, min_length: int = 1) -> str:
    text = unicodedata.normalize("NFC", value).strip()
    if _CONTROL_SINGLE_LINE.search(text):
        raise TextRejected("control_characters")
    if _BIDI_CONTROLS.search(text):
        raise TextRejected("bidi_control_characters")
    if len(text) < min_length:
        raise TextRejected("too_short")
    if len(text) > max_length:
        raise TextRejected("too_long")
    return text


def clean_multi_line(value: str, *, max_length: int) -> str:
    text = unicodedata.normalize("NFC", value).replace("\r\n", "\n").strip()
    if _CONTROL_MULTI_LINE.search(text):
        raise TextRejected("control_characters")
    if _BIDI_CONTROLS.search(text):
        raise TextRejected("bidi_control_characters")
    if len(text) > max_length:
        raise TextRejected("too_long")
    return text


def clean_visible_text(value: str, *, max_length: int, max_lines: int) -> str:
    """Short text drawn where people read it, such as a video overlay: what is stored is what is seen.

    Line breaks are the only control characters allowed. Bidi controls, other format characters (zero-width
    spaces, word joiners, byte order marks; the zero-width joiners aside) and line or paragraph separators
    are rejected, and so is text that is empty, longer than ``max_length`` or on more than ``max_lines``
    lines.
    """
    text = unicodedata.normalize("NFC", value).replace("\r\n", "\n").strip()
    for char in text:
        if char == "\n":
            continue
        category = unicodedata.category(char)
        if category in ("Cc", "Cs", "Zl", "Zp"):
            raise TextRejected("control_characters")
        if _BIDI_CONTROLS.match(char):
            raise TextRejected("bidi_control_characters")
        if category == "Cf" and char not in _VISIBLE_FORMAT_CHARACTERS:
            raise TextRejected("invisible_characters")
    if not text:
        raise TextRejected("too_short")
    if len(text) > max_length:
        raise TextRejected("too_long")
    if text.count("\n") >= max_lines:
        raise TextRejected("too_many_lines")
    return text


def strip_unsafe(value: str, *, max_length: int) -> str:
    """Make untrusted text (e.g. model output) safe to store and display: drop control and bidi
    characters instead of rejecting, and truncate. Rendering must still treat the result as text."""
    text = unicodedata.normalize("NFC", value).replace("\r\n", "\n")
    text = _BIDI_CONTROLS.sub("", _CONTROL_MULTI_LINE.sub("", text)).strip()
    return text if len(text) <= max_length else text[: max_length - 1] + "…"
