"""The words that go with a video. A person approves what they see, so a character nobody sees is refused;
the joiners inside an emoji are the exception, because without them the emoji falls apart.

The limits are ours: 2,200 characters with the hashtags, ten hashtags. Third parties report no lower ones for
Facebook and TikTok; the platforms' own pages could not be opened from where this was built."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from typing import Final

from app.domains.stock.text import TextRejected, clean_line, reject_invisible

CAPTION_MAX: Final = 2200
HASHTAGS_MAX: Final = 10
HASHTAG_MAX: Final = 50
ACCOUNT_MAX: Final = 100

_JOINER: Final = "\u200d"
_AS_EMOJI: Final = "\ufe0f"  # "draw the character before me as a picture"
_KEYCAP: Final = "\u20e3"
_KEYS: Final = frozenset("0123456789#*")
_SKIN: Final = frozenset(chr(code) for code in range(0x1F3FB, 0x1F400))
# Pictures that Unicode files under letters, punctuation or mathematics; the others are "other symbols" (So).
# frontend/src/lib/safeText.ts has the same list: what is accepted here can be copied there.
_OTHER_PICTURES: Final = frozenset("\u203c\u2049\u2139\u2194\u25fb\u25fc\u25fd\u25fe\u2934\u2935\u3030\u303d")
_HASHTAG: Final = re.compile(r"\w+")


def _is_picture(char: str) -> bool:
    return char in _OTHER_PICTURES or unicodedata.category(char) == "So"


def _without_joiners_of_emoji(text: str) -> str:
    kept: list[str] = []
    for position, char in enumerate(text):
        before = text[position - 1 : position]
        after = text[position + 1 : position + 2]
        if char == _AS_EMOJI and before and (_is_picture(before) or (before in _KEYS and after == _KEYCAP)):
            continue
        if (
            char == _JOINER
            and before
            and after
            and (_is_picture(before) or before in _SKIN or before == _AS_EMOJI)
            and _is_picture(after)
        ):
            continue
        kept.append(char)
    return "".join(kept)


def clean_caption(value: str) -> str:
    """NFC and as written otherwise; line breaks stay. How long it may be depends on the hashtags."""
    text = unicodedata.normalize("NFC", value).replace("\r\n", "\n").strip()
    reject_invisible(_without_joiners_of_emoji(text), allowed=frozenset("\n"))
    if not text:
        raise TextRejected("EMPTY")
    return text


def clean_hashtags(values: Iterable[str]) -> list[str]:
    """Words without their "#", each once whatever its capitals."""
    tags: dict[str, str] = {}
    for value in values:
        tag = unicodedata.normalize("NFC", value).strip().removeprefix("#")
        # Neither platform makes a link of a number.
        if len(tag) > HASHTAG_MAX or not _HASHTAG.fullmatch(tag) or tag.isdecimal():
            raise TextRejected("HASHTAG_INVALID")
        tags.setdefault(tag.casefold(), tag)
        if len(tags) > HASHTAGS_MAX:
            raise TextRejected("TOO_MANY")
    return list(tags.values())


def clean_account(value: str) -> str:
    return clean_line(value, max_length=ACCOUNT_MAX)


def post_text(caption: str, hashtags: Sequence[str]) -> str:
    """What a person copies, and what the approver read."""
    return caption if not hashtags else caption + "\n\n" + " ".join(f"#{tag}" for tag in hashtags)


def check_length(caption: str, hashtags: Sequence[str]) -> None:
    if len(post_text(caption, hashtags).encode("utf-16-le")) // 2 > CAPTION_MAX:
        raise TextRejected("TOO_LONG")
