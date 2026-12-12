"""Content-Disposition for downloads (Review Focus 5): whatever the stored file name contains, the header has
no CR/LF, an ASCII fallback of at most 150 characters, and an RFC 8187 ``filename*``."""

from __future__ import annotations

import re
from urllib.parse import unquote

import pytest
from app.infrastructure.storage import content_disposition

RLO = chr(0x202E)  # right-to-left override (built from an escape: make unicode-scan refuses it in files)
ZWSP = chr(0x200B)

# filename*=UTF-8''<attr-chars>: RFC 8187 attr-char, percent-encoded octets.
EXTENDED = re.compile(r"filename\*=UTF-8''((?:[A-Za-z0-9!#$&+.^_`|~-]|%[0-9A-F]{2})+)$")
FALLBACK = re.compile(r'filename="([A-Za-z0-9._ -]*)"')


def _parts(header: str) -> tuple[str, str]:
    fallback = FALLBACK.search(header)
    extended = EXTENDED.search(header)
    assert fallback is not None, header
    assert extended is not None, header
    return fallback.group(1), unquote(extended.group(1), encoding="utf-8", errors="strict")


def test_header_injection_attempt_is_neutralised() -> None:
    header = content_disposition("attachment", 'naïve "x";\r\nSet-Cookie: a.mp4')
    assert "\r" not in header
    assert "\n" not in header
    assert header.startswith("attachment; ")
    fallback, original = _parts(header)
    assert fallback == "naive _x_ Set-Cookie_ a.mp4"
    assert original == 'naïve "x"; Set-Cookie: a.mp4'
    # Exactly the two parameters: the injected text never becomes a header or a parameter of its own.
    assert header.count(";") == 2


def test_long_names_are_bounded_and_keep_the_extension() -> None:
    header = content_disposition("attachment", "a" * 396 + ".mov")
    fallback, original = _parts(header)
    assert len(fallback) <= 150
    assert fallback.endswith(".mov")
    assert len(original) == 200
    assert original.endswith(".mov")


def test_non_ascii_names_get_a_readable_fallback() -> None:
    fallback, original = _parts(content_disposition("inline", "视频 🎬 final.mp4"))
    assert fallback == "final.mp4"
    assert original == "视频 🎬 final.mp4"
    fallback, original = _parts(content_disposition("inline", "视频.mp4"))
    assert (fallback, original) == ("file.mp4", "视频.mp4")


def test_invisible_and_bidi_characters_are_dropped() -> None:
    fallback, original = _parts(content_disposition("attachment", f"in{RLO}voice{ZWSP}.mp4"))
    assert original == "invoice.mp4"
    assert fallback == "invoice.mp4"


@pytest.mark.parametrize("name", [None, "", "   ", "\r\n", RLO, "..."])
def test_no_usable_name_means_no_filename_parameter(name: str | None) -> None:
    assert content_disposition("inline", name) == "inline"


def test_spaces_quotes_and_separators_are_encoded_in_the_extended_form() -> None:
    header = content_disposition("attachment", "my clip; 'v2' 100%.mp4")
    assert "filename*=UTF-8''my%20clip%3B%20%27v2%27%20100%25.mp4" in header


def test_only_inline_or_attachment() -> None:
    with pytest.raises(ValueError, match="inline or attachment"):
        content_disposition("form-data", "x.mp4")  # type: ignore[arg-type]
