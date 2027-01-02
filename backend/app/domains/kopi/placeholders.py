"""The daily summary an agent drafts for KOPI BUKA TUTUP (docs/phase-5/DESIGN.md section 10).

The model never writes a figure: it writes one of the ten ``PLACEHOLDERS`` and the backend fills it from the
daily report when a person with ``kopi.reports.read`` reads the draft (``drafts.KopiDraftService.fill``).
Text is refused, never rewritten:

* ``INVISIBLE_CHARACTER``: control, bidi, zero-width, tag or private-use characters and the rest of the rules
  of ``stock/text.py``; line breaks are allowed.
* ``UNKNOWN_PLACEHOLDER``: ``{{...}}`` that is not exactly one of the ten names, or a stray ``{{`` or ``}}``.
* ``MONEY_IN_TEXT``: any figure outside a placeholder: a character with a numeric value in any script
  (decimal digits, circled and Roman numerals, fractions, CJK numerals), a number or a percentage written in
  Indonesian words, also spelled together (``dua puluh``, ``seratus``, ``limapuluh``, ``separuh``,
  ``persen``; ``salah satu`` and ordinals such as ``kedua`` stay), ``%``, or anything the Phase 4 filter
  reads as an amount (``clients.placeholders.MONEY_PATTERN``: a currency, a number with a magnitude such as
  ``lima juta``). Stricter than the client message filter on purpose: every figure of the day is in the
  report, so the narrative needs none of its own.
* ``EMPTY``, and ``TOO_LONG`` above ``SUMMARY_MAX`` characters or ``SUMMARY_MAX_LINES`` lines.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping

from app.domains.clients.placeholders import MONEY_PATTERN, DraftTextRejected, fill_placeholders
from app.domains.stock.text import TextRejected, reject_invisible

__all__ = [
    "PLACEHOLDERS",
    "SUMMARY_MAX",
    "SUMMARY_MAX_LINES",
    "DraftTextRejected",
    "check_summary_text",
    "fill_summary",
    "says_a_figure",
]

PLACEHOLDERS: tuple[str, ...] = (
    "jumlah_pesanan",
    "penjualan_bersih",
    "potongan_platform",
    "hpp",
    "laba_kotor",
    "produk_terlaris",
    "kanal_terbesar",
    "selisih_kas",
    "stok_menipis",
    "waste",
)
SUMMARY_MAX = 1500
SUMMARY_MAX_LINES = 30

_PLACEHOLDER = re.compile(r"\{\{([a-z_]+)\}\}")
# Whole words, any case: counts, magnitudes, fractions and percentages in Indonesian. "satu" stays in
# "salah satu" ("one of"), which states no figure; ordinals ("kedua", "ketiga") are other words.
_NUMBER_WORDS = re.compile(
    r"(?<![^\W_])(?:(?<!salah )(?<!salah\t)satu|nol|dua|tiga|empat|lima|enam|tujuh|delapan|sembilan"
    r"|sepuluh|sebelas|belas(?:an)?|puluh(?:an)?|ratus(?:an)?|ribu(?:an)?|juta(?:an)?|mil[iy]ar(?:an)?"
    r"|triliun(?:an)?|seratus|seribu|sejuta|semiliar|setengah|separuh|sepertiga|seperempat|selusin|lusin(?:an)?"
    r"|[^\W_]*persen(?:an)?|percent"
    r"|(?:satu|dua|tiga|empat|lima|enam|tujuh|delapan|sembilan|se)(?:belas|puluh|ratus|ribu|juta)(?:an)?)"
    r"(?![^\W_])"
    # Spelled together, wherever it stands: "duapuluhribu", "diskonlimapuluh".
    r"|(?:satu|dua|tiga|empat|lima|enam|tujuh|delapan|sembilan)(?:belas|puluh|ratus|ribu|juta)"
    r"|(?:puluh|ratus)(?:ribu|juta)",
    re.IGNORECASE,
)
_NOTHING = re.compile(r"(?<![^\W_])kosong(?![^\W_])", re.IGNORECASE)
_PERCENT_SIGNS = frozenset("%\u066a\u2030\u2031\ufe6a\uff05")  # Arabic, per mille, small and full width


def _has_numeral(text: str) -> bool:
    """A character with a numeric value (``\\d`` alone misses circled, Roman and CJK numerals, fractions)."""
    return any(unicodedata.numeric(char, None) is not None for char in text)


def says_a_figure(text: str, *, nothing_counts: bool = True) -> bool:
    """A digit or numeral of any script, a number or percentage in words, ``%``, or an amount.
    ``nothing_counts``: "kosong" is a count too, as in a report of the stock."""
    return bool(
        _has_numeral(text)
        or not _PERCENT_SIGNS.isdisjoint(text)
        or _NUMBER_WORDS.search(text)
        or MONEY_PATTERN.search(text)
        or (nothing_counts and _NOTHING.search(text))
    )


def check_summary_text(text: str) -> str:
    """The narrative of a day: up to ``SUMMARY_MAX`` characters on at most ``SUMMARY_MAX_LINES`` lines,
    figures only as placeholders. Returns the text as it will be stored (NFC, trimmed)."""
    value = unicodedata.normalize("NFC", text).replace("\r\n", "\n")
    try:
        reject_invisible(value, allowed=frozenset("\n"))
    except TextRejected as exc:
        raise DraftTextRejected(exc.code) from exc
    value = value.strip()
    if not value:
        raise DraftTextRejected("EMPTY")
    if len(value) > SUMMARY_MAX or value.count("\n") >= SUMMARY_MAX_LINES:
        raise DraftTextRejected("TOO_LONG")
    names = _PLACEHOLDER.findall(value)
    rest = _PLACEHOLDER.sub(" ", value)
    if any(name not in PLACEHOLDERS for name in names) or "{" in rest or "}" in rest:
        raise DraftTextRejected("UNKNOWN_PLACEHOLDER")
    if says_a_figure(rest):
        raise DraftTextRejected("MONEY_IN_TEXT")
    return value


def fill_summary(text: str, values: Mapping[str, str]) -> str:
    """``text`` with each placeholder named in ``values`` replaced in one pass; a value is never filled in
    turn."""
    return fill_placeholders(text, values)
