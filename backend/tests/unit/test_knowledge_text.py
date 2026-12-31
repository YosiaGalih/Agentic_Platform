"""How a document is cut into what is searched and shown to the AI, and which text a document may hold."""

from __future__ import annotations

import random

import pytest
from app.core.errors import ValidationFailed
from app.domains.knowledge.text import BODY_MAX, SECTION_MAX, TITLE_MAX, Section, clean_body, cut


def refused(value: str) -> str:
    with pytest.raises(ValidationFailed) as caught:
        clean_body(value)
    (error,) = caught.value.field_errors
    assert error.field == "body"
    return error.code


def test_a_heading_starts_a_section_and_text_before_it_has_none() -> None:
    body = "Berlaku untuk semua.\n\n# Takaran\nDua takar bubuk.\n- susu dingin\n\n# Suhu\nEmpat derajat."
    assert cut(body) == [
        Section("", "Berlaku untuk semua."),
        Section("Takaran", "Dua takar bubuk.\n- susu dingin"),
        Section("Suhu", "Empat derajat."),
    ]


def test_a_heading_with_nothing_under_it_is_no_section() -> None:
    assert cut("# Pembuka\n\n# Takaran\nDua takar.") == [Section("Takaran", "Dua takar.")]
    assert cut("# Pembuka") == []


def test_only_a_hash_and_a_space_is_a_heading() -> None:
    assert cut("#promo hari ini\n## Bukan judul") == [Section("", "#promo hari ini\n## Bukan judul")]


def test_a_long_section_is_cut_where_a_paragraph_a_line_or_a_sentence_ends() -> None:
    one, two = "a" * 700, "b" * 700
    assert [part.text for part in cut(f"# J\n{one}\n\n{two}")] == [one, two]
    assert [part.text for part in cut(f"# J\n{one}\n{two}")] == [one, two]
    assert [part.text for part in cut(f"# J\n{one}. {two}")] == [f"{one}.", two]
    assert [part.text for part in cut(f"# J\n{one} {two}")] == [one, two]
    assert {part.heading for part in cut(f"# J\n{one}\n\n{two}")} == {"J"}


def test_one_endless_word_is_cut_too() -> None:
    parts = cut("x" * (2 * SECTION_MAX + 5))
    assert [len(part.text) for part in parts] == [SECTION_MAX, SECTION_MAX, 5]


@pytest.mark.parametrize("seed", range(200))
def test_every_section_is_text_of_the_document_and_nothing_written_is_lost(seed: int) -> None:
    dice = random.Random(seed)
    body = "".join(dice.choices("abcd .\n#-", k=dice.randrange(1, 5_000))).strip()
    parts = cut(body)
    at = 0
    for part in parts:
        assert 0 < len(part.text) <= SECTION_MAX
        assert part.text == part.text.strip()
        assert part.heading in body
        at = body.index(part.text, at) + len(part.text)
    written = "".join(line for line in body.split("\n") if not line.startswith("# "))
    assert "".join("".join(part.text.split()) for part in parts) == "".join(written.split())


def test_a_document_says_something_in_text_that_can_be_seen() -> None:
    assert clean_body("  # Takaran\r\nDua takar.  ") == "# Takaran\nDua takar."
    assert refused("   ") == "too_short"
    assert refused("# Hanya judul") == "no_text"
    assert refused("a" * (BODY_MAX + 1)) == "too_long"
    assert refused("Dua\u202etakar") == "bidi_control_characters"
    assert refused("Dua\u200btakar") == "invisible_characters"
    assert refused(f"# {'j' * (TITLE_MAX + 1)}\nIsi.") == "heading_too_long"
