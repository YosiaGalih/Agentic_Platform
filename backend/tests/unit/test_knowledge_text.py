"""How a document is cut into what is searched and shown to the AI, and which text a document may hold."""

from __future__ import annotations

import random

import pytest
from app.core.errors import ValidationFailed
from app.domains.knowledge.text import (
    BODY_MAX,
    SECTION_MAX,
    TITLE_MAX,
    Section,
    clean_body,
    clean_source,
    clean_title,
    cut,
)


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


def test_a_short_beginning_stays_with_what_it_introduces() -> None:
    """A piece may be all that the AI is shown of a section, so "Do this:" is never a piece of its own."""
    steps = "\n".join(f"- Langkah {number}: bilas, lap, lalu catat di papan dapur." for number in range(60))
    first, *_ = cut(f"# Menutup gerai\nIkuti urutan ini:\n\n{steps}")
    assert first.text.startswith("Ikuti urutan ini:\n\n- Langkah 0:")
    assert len(first.text) > SECTION_MAX / 2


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
    assert refused(f"# {'j' * (TITLE_MAX + 1)}\nIsi.") == "heading_too_long"


def test_text_pasted_from_word_or_a_web_page_is_kept_without_what_nobody_sees() -> None:
    assert clean_body("1.\tCuci tangan\n2.\tBilas") == "1. Cuci tangan\n2. Bilas"
    assert clean_body("Baris satu\x0bBaris dua\rBaris tiga") == "Baris satu\nBaris dua\nBaris tiga"
    assert clean_body("per\u00adsedia\u200ban \ufeffsusu\u200e") == "persediaan susu"
    assert clean_body("Dua\u202e takar") == "Dua takar"
    assert refused("\u200b\t\u2060") == "too_short"
    assert clean_title("Cara\tkerja \u200bkasir") == "Cara kerja kasir"
    assert clean_source(" rapat\u00a03 Desember\u200e ") == "rapat 3 Desember"
    assert clean_source("\u200b") is None
