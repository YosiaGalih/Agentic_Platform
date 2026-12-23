"""Text an agent drafts for a client (docs/phase-4/DESIGN.md section 10).

The model never writes a figure, a document number, a date of a document or a bank account: it writes a
placeholder from ``PLACEHOLDERS`` and the backend fills it from data the reader may see
(``drafts.ClientDraftService.fill``). Text is refused, never rewritten:

* ``INVISIBLE_CHARACTER``: control, bidi, zero-width, tag or private-use characters, variation selectors and
  blank letters (the rules of ``stock/text.py``); a line break where one line is expected.
* ``UNKNOWN_PLACEHOLDER``: ``{{...}}`` that is not exactly one of the ten names, or a stray ``{{`` or ``}}``.
* ``MONEY_IN_TEXT``: anything the model could write in place of a placeholder, whatever the separators:
  a currency anywhere (``Rp``, ``IDR``, ``rupiah``, ``USD``, ``$``; the placeholders carry their own ``Rp``),
  digits grouped in thousands (``1.500.000``), a number with a magnitude (``5 juta``, ``750rb``,
  ``lima juta``, ``seratus ribu``, ``3500k``, ``1.5M``), or a long number (``15000000``, a bank account, a
  phone number, ``12 500 000``). In a message, a long number is four digits or more (so a year is refused
  too; a time such as ``10.30`` is not), and a document number (``INV/...``, ``PNW-...``, ``KWT ...``) or a
  day with a month name (``5 Januari``) is refused as well: due dates and numbers come from the backend. An
  intake field is read by the team and never sent, so there a long number is five digits or more and the
  client's own dates stay. Stricter than a person needs, on purpose: a false refusal costs a re-plan or a
  message written by hand; a figure or an account in front of a client costs money (final review I-1).
* ``EMPTY`` and ``TOO_LONG``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping

from app.domains.stock.text import TextRejected, reject_invisible

PLACEHOLDERS: tuple[str, ...] = (
    "nama_klien",
    "nomor_penawaran",
    "total_penawaran",
    "nomor_invoice",
    "jumlah_invoice",
    "sisa_tagihan",
    "jatuh_tempo",
    "rekening_tujuan",
    "kode_video",
    "tenggat",
)
MESSAGE_MAX = 2000

_PLACEHOLDER = re.compile(r"\{\{([a-z_]+)\}\}")
_MAGNITUDE = r"(?:juta|jt|ribu|rb|miliar|milyar|triliun)(?![a-z])"
_NUMBER_WORD = (
    r"\b(?:satu|dua|tiga|empat|lima|enam|tujuh|delapan|sembilan|sepuluh|sebelas|belas|puluh|ratus|seratus|se)"
)
# Public: the Kopi daily summary filter refuses the same amounts (kopi/placeholders.py).
MONEY_PATTERN = re.compile(
    "|".join(
        (
            r"(?<![a-z])(?:rp|idr|usd|sgd|eur|rupiah)(?![a-z])|[$\u20ac\u00a3\u00a5]",  # any currency
            r"(?<![\d.,])\d{1,3}(?:[.,]\d{3})+(?!\d)",  # 1.500.000 or 1,500,000 (not 10.30)
            r"\d\s*" + _MAGNITUDE,  # 5 juta, 750rb, 1,5 jt
            r"\d(?:[.,]\d+|\d+)\s?[km](?![a-z])",  # 3500k, 1.5M (a lone 4K stays)
            _NUMBER_WORD + r"\s*" + _MAGNITUDE,  # lima juta, seratus ribu, sejuta
        )
    ),
    re.IGNORECASE,
)
# Digits that belong together: 15000000, 7500000.00, 2.500, 0812 3456 7890, 12 500 000, 2026-2027.
_DIGIT_RUN = re.compile(r"\d+(?:[.,]\d+|[\s-]\d{3,})*")
_TIME = re.compile(r"(?:[01]?\d|2[0-3])[.:][0-5]\d")
_MONTH = (
    r"(?:januari|februari|maret|april|mei|juni|juli|agustus|september|oktober|november|desember"
    r"|jan|feb|mar|apr|jun|jul|agu|agt|aug|sep|sept|okt|oct|nov|des|dec)"
)
_MESSAGE_ONLY = re.compile(
    r"(?<![a-z])(?:pnw|inv|kwt)(?![a-z])\s*[-/#:.]?\s*\d"  # INV/2026/0042, PNW-7, KWT 12
    r"|\b\d{1,2}\s*" + _MONTH + r"(?![a-z])",  # 5 Januari, 31 Des
    re.IGNORECASE,
)
MESSAGE_LONG_NUMBER = 4  # digits; a year or any account, invoice or phone number in a message is refused
INTAKE_LONG_NUMBER = 5  # digits; an amount, account or phone number, but not the year the client named


class DraftTextRejected(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def placeholders_in(text: str) -> tuple[str, ...]:
    """The placeholders ``text`` names, each once, in the order they first appear."""
    return tuple(dict.fromkeys(_PLACEHOLDER.findall(text)))


def _check_placeholders(text: str) -> None:
    names = _PLACEHOLDER.findall(text)
    if any(name not in PLACEHOLDERS for name in names):
        raise DraftTextRejected("UNKNOWN_PLACEHOLDER")
    rest = _PLACEHOLDER.sub("", text)
    if "{{" in rest or "}}" in rest or "{{{" in text or "}}}" in text:
        raise DraftTextRejected("UNKNOWN_PLACEHOLDER")


def _has_long_number(text: str, digits: int) -> bool:
    for run in _DIGIT_RUN.finditer(text):
        found = run.group(0)
        if not _TIME.fullmatch(found) and sum(char.isdigit() for char in found) >= digits:
            return True
    return False


def _check(text: str, *, max_length: int, multi_line: bool, placeholders: bool) -> str:
    value = unicodedata.normalize("NFC", text).replace("\r\n", "\n")
    try:
        reject_invisible(value, allowed=frozenset("\n") if multi_line else frozenset())
    except TextRejected as exc:
        raise DraftTextRejected(exc.code) from exc
    value = value.strip()
    if not value:
        raise DraftTextRejected("EMPTY")
    if len(value) > max_length:
        raise DraftTextRejected("TOO_LONG")
    if placeholders:
        _check_placeholders(value)
    rest = _PLACEHOLDER.sub(" ", value)
    if (
        MONEY_PATTERN.search(rest)
        or _has_long_number(rest, MESSAGE_LONG_NUMBER if placeholders else INTAKE_LONG_NUMBER)
        or (placeholders and _MESSAGE_ONLY.search(rest))
    ):
        raise DraftTextRejected("MONEY_IN_TEXT")
    return value


def check_message_text(text: str) -> str:
    """A message to a client: up to ``MESSAGE_MAX`` characters on several lines, placeholders allowed."""
    return _check(text, max_length=MESSAGE_MAX, multi_line=True, placeholders=True)


def check_intake_text(text: str, *, max_length: int, multi_line: bool = False) -> str:
    """A field of an intake draft: no amount and no hidden character; one line unless ``multi_line``."""
    return _check(text, max_length=max_length, multi_line=multi_line, placeholders=False)


def fill_placeholders(text: str, values: Mapping[str, str]) -> str:
    """``text`` with each placeholder named in ``values`` replaced, in one pass: a value is put in as text and
    never filled in turn. Placeholders without a value stay as they are."""
    return _PLACEHOLDER.sub(lambda match: values.get(match.group(1), match.group(0)), text)
