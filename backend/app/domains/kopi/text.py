"""Kopi text (docs/phase-5/IMPLEMENTATION_PLAN.md, the text table).

Refused, never rewritten: a code in lower case is not upper-cased, and control, bidi-control and other
invisible characters are rejected (``app.core.text``). Every refusal names its field (``FieldError``). The
``PJ_`` prefix belongs to the finished goods the system makes for a ``STOK`` product: a person's code with it
is a 400 ``CODE_RESERVED``.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from app.core.errors import FieldError, ValidationFailed
from app.core.text import TextRejected, clean_multi_line, clean_single_line, clean_visible_text

NAME_MAX = 120
REASON_MAX = 200
NOTE_MAX = 500
NOTE_LINES_MAX = 10
REFERENCE_MAX = 64
UNIT_NAME_MAX = 20
RESERVED_PREFIX = "PJ_"

CODE_PATTERN = re.compile(r"[A-Z][A-Z0-9_]{1,29}", re.ASCII)
PRODUCT_CODE_PATTERN = re.compile(r"[A-Z][A-Z0-9_]{1,26}", re.ASCII)


class CodeReserved(ValidationFailed):
    code, message = "CODE_RESERVED", "Codes starting with PJ_ are kept for finished goods."


def _one(field: str, clean: Callable[[str], str], value: str) -> str:
    try:
        return clean(value)
    except TextRejected as rejected:
        raise ValidationFailed(field_errors=[FieldError(field=field, code=rejected.code)]) from None


def _line(value: str, *, max_length: int) -> str:
    text = clean_single_line(value, max_length=max_length)
    return clean_visible_text(text, max_length=max_length, max_lines=1)


def clean_code(value: str, *, field: str, product: bool = False) -> str:
    text = value.strip()
    if (PRODUCT_CODE_PATTERN if product else CODE_PATTERN).fullmatch(text) is None:
        raise ValidationFailed(field_errors=[FieldError(field=field, code="invalid_code")])
    if text.startswith(RESERVED_PREFIX):
        raise CodeReserved(field_errors=[FieldError(field=field, code="reserved")])
    return text


def clean_name(value: str, *, field: str = "name", max_length: int = NAME_MAX) -> str:
    return _one(field, lambda text: _line(text, max_length=max_length), value)


def clean_reason(value: str, *, field: str = "reason") -> str:
    return _one(field, lambda text: _line(text, max_length=REASON_MAX), value)


def clean_reference(value: str, *, field: str = "reference", max_length: int = REFERENCE_MAX) -> str:
    return _one(field, lambda text: _line(text, max_length=max_length), value)


def clean_note(value: str | None, *, field: str = "note") -> str | None:
    """A free note: blank is ``None``; at most 500 characters on at most 10 lines."""
    if value is None or not value.strip():
        return None

    def _lines(text: str) -> str:
        cleaned = clean_multi_line(text, max_length=NOTE_MAX)
        return clean_visible_text(cleaned, max_length=NOTE_MAX, max_lines=NOTE_LINES_MAX)

    return _one(field, _lines, value)
