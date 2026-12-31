"""What of a question or a task is searched for."""

from __future__ import annotations

import uuid

import pytest
from app.domains.knowledge.passages import chosen
from app.domains.knowledge.search import EXCERPT_MAX, WORDS_MAX, Part, excerpt_of, typed_words, words_of


@pytest.mark.parametrize(
    ("asked", "words"),
    [
        ("Berapa takaran bubuk untuk Es Kopi Susu?", ["takaran", "bubuk", "es", "kopi", "susu"]),
        ("kopi KOPI Kopi", ["kopi"]),
        ("di yang dan atau", []),
        ("a & !(b | c):* <-> 'd' \\ <b>30 detik</b>", ["30", "detik"]),
        ("harga_promo mp4", ["harga", "promo", "mp4"]),
        ("  \u00a0 ", []),
        ("caf\u00e9", ["caf\u00e9"]),
    ],
)
def test_words_are_letters_and_digits_once_each_without_the_small_ones(asked: str, words: list[str]) -> None:
    assert words_of(asked) == words


def test_small_words_count_when_somebody_types_nothing_else() -> None:
    assert typed_words("tentang kami") == ["tentang", "kami"]
    assert typed_words("tentang kopi") == ["kopi"]
    assert typed_words(" !?") == []


def test_a_part_says_how_near_it_is_to_the_task() -> None:
    """It is shown where its document has it; when there is no room, the furthest goes first."""
    document = uuid.uuid4()

    def part(position: int, heading_worth: float) -> Part:
        worth = {"title_worth": 1.0, "heading_worth": heading_worth, "own_worth": heading_worth}
        return Part(uuid.uuid4(), document, position, "Gaya", f"Bagian {position}", 100, own_words=1, **worth)

    shown = chosen([part(0, 0.0), part(1, 0.5), part(2, 1.0)])
    assert [(one.position, rank) for one, rank in shown] == [(0, 2), (1, 1), (2, 0)]


def test_a_long_task_is_searched_by_its_first_words() -> None:
    assert len(words_of(" ".join(f"kata{n}" for n in range(500)))) == WORDS_MAX


def test_a_short_part_is_shown_whole_and_on_one_line() -> None:
    assert excerpt_of("Suhu kulkas:\n- tiga derajat", ["tiga"]) == "Suhu kulkas: - tiga derajat"


@pytest.mark.parametrize("asked", ["espresso", "pembilasan", "tidakada"])
def test_a_long_part_is_shown_around_the_word_and_cut_between_words(asked: str) -> None:
    filler = " ".join(["Kalimat pengisi saja."] * 30)
    shown = excerpt_of(f"{filler} Mesin espresso dibilas pagi. {filler}", [asked])
    assert ("Mesin espresso dibilas pagi." in shown) is (asked == "espresso")
    assert len(shown) <= EXCERPT_MAX + 4
    assert set(shown.split()) <= {
        "\u2026",
        "Kalimat",
        "pengisi",
        "saja.",
        "Mesin",
        "espresso",
        "dibilas",
        "pagi.",
    }


def test_a_part_without_spaces_is_cut_anyway() -> None:
    assert len(excerpt_of("x" * 1_200, ["x"])) == EXCERPT_MAX + 2
