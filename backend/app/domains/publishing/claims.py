"""What a person should read twice before a post goes online: health effects, "the best", certificates, and
something given away (docs/phase-8/DESIGN.md section 6). Words are found, not judged: nothing is refused, for
a word may be true, and a claim may be made without any of these words."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from typing import Final


class Claim(StrEnum):
    HEALTH = "HEALTH"
    SUPERLATIVE = "SUPERLATIVE"
    CERTIFIED = "CERTIFIED"
    OFFER = "OFFER"


@dataclass(frozen=True)
class FoundClaim:
    kind: Claim
    words: tuple[str, ...]  # as they stand in the text, in lower case, each once


def _words(*ways: str) -> re.Pattern[str]:
    return re.compile(r"(?<![^\W_])(?:" + "|".join(ways) + r")(?![^\W_])")


_PATTERNS: Final = (
    (
        Claim.HEALTH,
        _words(
            r"(?:me)?nyehatkan",
            r"sehat",
            r"kesehatan",
            r"(?:me)?nyembuhkan",
            r"mengobati",
            r"obat",
            r"(?:ber)?khasiat(?:nya)?",
            r"detoks?(?:ifikasi)?",
            r"diet",
            r"(?:pe)?langsing(?:kan)?",
            r"imun(?:itas)?",
            r"kolesterol",
            r"diabetes",
            r"antioksidan",
            r"menurunkan (?:berat badan|tekanan darah|gula darah)",
            r"mencegah (?:penyakit|kanker|penuaan)",
            r"bebas (?:gula|kafein|lemak|pengawet)",
        ),
    ),
    (
        Claim.SUPERLATIVE,
        _words(
            r"terbaik",
            r"nomor (?:satu|1)",
            r"no\.? ?1",
            r"paling [^\W\d_]+",
            r"satu-satunya",
            r"ter(?:murah|enak|nikmat|lezat|sehat|favorit|laris|populer)",
            r"juara",
            r"dijamin",
        ),
    ),
    (Claim.CERTIFIED, _words(r"halal", r"bpom", r"organik", r"(?:ber)?sertifi(?:kat|kasi)")),
    (
        Claim.OFFER,
        _words(
            r"gratis",
            r"diskon",
            r"cashback",
            r"potongan(?: harga)?",
            r"promo",
            r"bonus",
            r"hadiah",
            r"undian",
            r"giveaway",
            r"voucher",
            r"voucer",
            r"kupon(?:mu)?",
            r"buy one get one",
            r"free",
        ),
    ),
)
_INNER_CAPITAL: Final = re.compile(r"(?<=[^\W\d_])(?=[A-Z][a-z])")


def words_apart(text: str) -> str:
    """The words of a hashtag one by one, written ``#KopiTerbaik`` or ``#kopi_terbaik``."""
    return _INNER_CAPITAL.sub(" ", unicodedata.normalize("NFKC", text)).replace("_", " ")


def claims_in(text: str) -> list[FoundClaim]:
    """In the order of ``Claim``. The words of a hashtag count."""
    readable = words_apart(text).casefold()
    found = []
    for kind, pattern in _PATTERNS:
        words = dict.fromkeys(match[0] for match in pattern.finditer(readable))
        if words:
            found.append(FoundClaim(kind, tuple(words)))
    return found
