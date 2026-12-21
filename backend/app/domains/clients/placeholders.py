"""Text an agent drafts for a client (docs/phase-4/DESIGN.md section 10).

The model never writes a figure, a document number, a date of a document or a bank account: it writes a
placeholder from ``PLACEHOLDERS`` and the backend fills it from data the reader may see
(``drafts.ClientDraftService.fill``). Text is refused, never rewritten:

* ``INVISIBLE_CHARACTER``: control, bidi, zero-width, tag or private-use characters, variation selectors and
  blank letters (the rules of ``stock/text.py``); a line break where one line is expected.
* ``UNKNOWN_PLACEHOLDER``: ``{{...}}`` that is not exactly one of the ten names, or a stray ``{{`` or ``}}``.
* ``MONEY_IN_TEXT``: an amount: ``Rp`` or ``IDR`` before a digit, digits grouped in thousands
  (``1.500.000``, ``1,500,000``), or a number with an Indonesian magnitude word (``5 juta``, ``750rb``).
  Stricter than a person needs, on purpose: a false refusal costs a re-plan, a wrong figure in front of a
  client costs money.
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
_MONEY = re.compile(
    r"(?:\b(?:rp|idr)\.?\s?\d)"  # Rp 5.000, Rp5000, rp. 250000, IDR 2000
    r"|(?:(?<![\d.,])\d{1,3}(?:[.,]\d{3})+(?!\d))"  # 1.500.000 or 1,500,000 (not 10.30 or 31.01.2027)
    r"|(?:\b\d+(?:[.,]\d+)?\s?(?:juta|jt|ribu|rb|miliar|milyar|triliun)\b)",  # 5 juta, 750rb, 1,5 jt
    re.IGNORECASE,
)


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
    if _MONEY.search(_PLACEHOLDER.sub(" ", value)):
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
