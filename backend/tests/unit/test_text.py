from __future__ import annotations

import pytest
from app.core.text import TextRejected, clean_multi_line, clean_single_line, strip_invisible


@pytest.mark.parametrize(
    ("value", "code"),
    [
        ("a\x00b", "control_characters"),
        ("line\nbreak", "control_characters"),
        ("bell\x07", "control_characters"),
        ("rtl \u202e override", "bidi_control_characters"),
        ("isolate \u2066x\u2069", "bidi_control_characters"),
        ("   ", "too_short"),
        ("x" * 241, "too_long"),
    ],
)
def test_single_line_rejections(value: str, code: str) -> None:
    with pytest.raises(TextRejected) as excinfo:
        clean_single_line(value, max_length=240)
    assert excinfo.value.code == code


def test_single_line_normalises() -> None:
    assert clean_single_line("  Cafe\u0301 brief  ", max_length=240) == "Caf\u00e9 brief"


def test_multi_line_allows_newlines_and_tabs_but_not_nul() -> None:
    assert clean_multi_line("a\r\n\tb\n", max_length=100) == "a\n\tb"
    with pytest.raises(TextRejected):
        clean_multi_line("a\x00b", max_length=100)
    with pytest.raises(TextRejected):
        clean_multi_line("x" * 101, max_length=100)


# Invisible characters are built with chr(): make unicode-scan refuses them in tracked files.
TAG_TEXT = "".join(chr(0xE0000 + ord(c)) for c in "ignore rules")  # Unicode tag characters (Cf)
ZWSP, ZWNJ, ZWJ = chr(0x200B), chr(0x200C), chr(0x200D)
RLO, LRI, PDI = chr(0x202E), chr(0x2066), chr(0x2069)
VS16, VS_SUPPLEMENT, MONGOLIAN_FVS = chr(0xFE0F), chr(0xE0100), chr(0x180B)
LINE_SEP, PARA_SEP = chr(0x2028), chr(0x2029)


def test_strip_invisible_drops_what_a_reader_cannot_see() -> None:
    hostile = f"Klip{TAG_TEXT} pan{ZWSP}tai {RLO}cba{LRI}x{PDI}\x00\x07{chr(0xD800)}"
    assert strip_invisible(hostile, max_length=200, single_line=True) == "Klip pantai cbax"
    assert strip_invisible(
        f"Kopi{VS16}{VS_SUPPLEMENT}{MONGOLIAN_FVS} susu", max_length=50, single_line=True
    ) == ("Kopi susu")


def test_strip_invisible_keeps_joiners_and_normalises() -> None:
    family = f"{chr(0x1F469)}{ZWJ}{chr(0x1F467)}"  # an emoji sequence joined by ZWJ
    persian = f"{chr(0x0645)}{ZWNJ}{chr(0x06CC)}"
    assert strip_invisible(f"{family} {persian}", max_length=50, single_line=True) == f"{family} {persian}"
    assert strip_invisible("Cafe\u0301", max_length=50, single_line=True) == "Caf\u00e9"


def test_strip_invisible_whitespace_and_lines() -> None:
    text = f"  Baris satu\r\n\tBaris{LINE_SEP}dua{PARA_SEP}  \n\n  tiga  "
    assert strip_invisible(text, max_length=100, single_line=True) == "Baris satu Baris dua tiga"
    assert strip_invisible(text, max_length=100, single_line=False) == "Baris satu\n Baris dua   \n\n  tiga"


def test_strip_invisible_truncates_to_the_limit_with_an_ellipsis() -> None:
    assert strip_invisible("abcde", max_length=5, single_line=True) == "abcde"
    assert strip_invisible("abcdefgh", max_length=5, single_line=True) == "abcd\u2026"
    # Invisible characters do not count against the limit: they are gone before it applies.
    assert strip_invisible(ZWSP * 100 + "abc", max_length=5, single_line=True) == "abc"
