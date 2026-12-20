"""Stock metadata text (docs/phase-3/DESIGN.md section 7): NFC, one line, no invisible or bidi characters, no
CSV formula prefix, no comma where a CSV list uses one, bounded. Invisible characters are built from escapes
(``make unicode-scan`` refuses them in tracked files)."""

from __future__ import annotations

import pytest
from app.domains.stock.text import (
    TextRejected,
    clean_category,
    clean_description,
    clean_keywords,
    clean_line,
    clean_note,
    clean_release_names,
    clean_title,
)

BIDI_OVERRIDE = chr(0x202E)
ZERO_WIDTH_SPACE = chr(0x200B)


def _code(call: object) -> str:
    with pytest.raises(TextRejected) as caught:
        call()  # type: ignore[operator]
    return caught.value.code


@pytest.mark.parametrize("value", ["=SUM(A1)", "+62 812 0000", "-x", "@x", "\tx", "\rx", "  =x"])
def test_formula_prefixes_are_refused_not_rewritten(value: str) -> None:
    assert _code(lambda: clean_title(value)) == "FORMULA_PREFIX"
    assert _code(lambda: clean_description(value)) == "FORMULA_PREFIX"
    assert _code(lambda: clean_keywords([value])) == "FORMULA_PREFIX"
    assert _code(lambda: clean_release_names([value])) == "FORMULA_PREFIX"


def test_a_formula_sign_inside_the_text_is_fine() -> None:
    assert clean_title("Kopi 2+1 gratis") == "Kopi 2+1 gratis"


def test_commas_are_refused_where_a_csv_list_uses_them() -> None:
    assert _code(lambda: clean_title("Sunset, beach")) == "COMMA_NOT_ALLOWED"
    assert _code(lambda: clean_keywords(["kopi, susu"])) == "COMMA_NOT_ALLOWED"
    assert _code(lambda: clean_release_names(["Budi, Ani"])) == "COMMA_NOT_ALLOWED"
    assert clean_description("Kopi hitam, panas, di meja kayu") == "Kopi hitam, panas, di meja kayu"


def test_keywords_are_lowercase_stripped_and_unique_in_first_order() -> None:
    assert clean_keywords(["Kopi", "kopi ", "KOPI", " Susu"]) == ["kopi", "susu"]


@pytest.mark.parametrize("char", [BIDI_OVERRIDE, ZERO_WIDTH_SPACE, "\x00", "\n", chr(0x2028)])
def test_invisible_control_and_bidi_characters_are_refused(char: str) -> None:
    assert _code(lambda: clean_title(f"Kopi{char}tumpah")) == "INVISIBLE_CHARACTER"
    assert _code(lambda: clean_keywords([f"ko{char}pi"])) == "INVISIBLE_CHARACTER"


def test_text_is_nfc_normalised() -> None:
    decomposed = "Cafe" + chr(0x0301)  # e + combining acute
    assert clean_title(decomposed) == "Caf" + chr(0x00E9)


def test_length_and_count_limits() -> None:
    assert clean_title("a" * 200) == "a" * 200
    assert _code(lambda: clean_title("a" * 201)) == "TOO_LONG"
    assert _code(lambda: clean_description("a" * 201)) == "TOO_LONG"
    assert _code(lambda: clean_title("   ")) == "EMPTY"
    assert len(clean_keywords([f"k{i}" for i in range(50)])) == 50
    assert _code(lambda: clean_keywords([f"k{i}" for i in range(51)])) == "TOO_MANY"
    assert _code(lambda: clean_keywords([])) == "EMPTY"
    assert _code(lambda: clean_keywords(["kopi", " "])) == "EMPTY"
    assert _code(lambda: clean_keywords(["k" * 51])) == "TOO_LONG"
    assert clean_release_names([]) == []
    assert _code(lambda: clean_release_names([f"Model {i}" for i in range(11)])) == "TOO_MANY"
    assert _code(lambda: clean_release_names(["r" * 101])) == "TOO_LONG"


def test_duplicate_keywords_do_not_count_towards_the_limit() -> None:
    assert len(clean_keywords([f"k{i}" for i in range(50)] + ["K0", "k1"])) == 50


def test_notes_keep_lines_and_may_be_empty() -> None:
    assert clean_note("  Kopi tumpah.\r\nMeja kayu.  ", max_length=1000) == "Kopi tumpah.\nMeja kayu."
    assert clean_note("   ", max_length=1000) is None
    assert clean_note(None, max_length=1000) is None
    assert _code(lambda: clean_note("a" * 1001, max_length=1000)) == "TOO_LONG"
    assert _code(lambda: clean_note(f"a{BIDI_OVERRIDE}b", max_length=1000)) == "INVISIBLE_CHARACTER"


def test_short_lines_such_as_the_ai_tool() -> None:
    assert clean_line(" Generator X ", max_length=60) == "Generator X"
    assert _code(lambda: clean_line("g" * 61, max_length=60)) == "TOO_LONG"
    assert _code(lambda: clean_line("", max_length=60)) == "EMPTY"


ZERO_WIDTH_NON_JOINER = chr(0x200C)
ZERO_WIDTH_JOINER = chr(0x200D)
HANGUL_FILLERS = [chr(0x115F), chr(0x1160), chr(0x3164), chr(0xFFA0)]


@pytest.mark.parametrize("char", [ZERO_WIDTH_NON_JOINER, ZERO_WIDTH_JOINER, *HANGUL_FILLERS])
def test_joiners_and_blank_letters_are_refused_like_other_invisible_characters(char: str) -> None:
    # DESIGN section 7: the make unicode-scan pattern refuses U+200B..U+200F; Hangul fillers draw nothing.
    for clean in (clean_title, clean_description, clean_category):
        with pytest.raises(TextRejected) as refused:
            clean(f"sun{char}set")
        assert refused.value.code == "INVISIBLE_CHARACTER"
    with pytest.raises(TextRejected) as refused:
        clean_line(f"Sora{char}", max_length=50)
    assert refused.value.code == "INVISIBLE_CHARACTER"
    with pytest.raises(TextRejected) as refused:
        clean_note(f"konsep{char}\nbaris dua", max_length=500)
    assert refused.value.code == "INVISIBLE_CHARACTER"


def test_an_invisible_character_cannot_hide_a_formula_or_a_duplicate_keyword() -> None:
    with pytest.raises(TextRejected):
        clean_title(f"{ZERO_WIDTH_NON_JOINER}+1")
    with pytest.raises(TextRejected):
        clean_title(f"{chr(0x3164)}=cmd")
    with pytest.raises(TextRejected):
        clean_keywords(["sunset", f"sun{ZERO_WIDTH_JOINER}set"])
    with pytest.raises(TextRejected):
        clean_release_names([f"Model{ZERO_WIDTH_JOINER} A"])
