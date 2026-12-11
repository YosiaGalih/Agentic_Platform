from __future__ import annotations

import pytest
from app.core.text import TextRejected, clean_multi_line, clean_single_line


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
