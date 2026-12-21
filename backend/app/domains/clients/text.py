"""Text of clients and client decisions (docs/phase-4/DESIGN.md section 7 and the plan's text bounds).

Refused, never rewritten: control, bidi-control and other invisible characters (``app.core.text``), and
phones, e-mails and NPWP of the wrong shape. Every refusal names its field (``FieldError``), and
``clean_client_fields`` names every bad field at once. Empty optional fields become ``None``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from app.core.errors import FieldError, ValidationFailed
from app.core.text import TextRejected, clean_multi_line, clean_single_line, clean_visible_text

DISPLAY_NAME_MAX = 120
CONTACT_NAME_MAX = 120
EMAIL_MAX = 254
ADDRESS_MAX = 500
NOTE_MAX = 2000
REASON_MAX = 500
ADDRESS_LINES_MAX = 10

_PHONE = re.compile(r"[0-9+() -]{6,30}", re.ASCII)
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_NPWP = re.compile(r"[0-9]{15,16}", re.ASCII)
_NPWP_SEPARATORS = str.maketrans("", "", ".-")


class _Rejected(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class ClientFields:
    display_name: str
    contact_name: str | None
    phone: str | None
    email: str | None
    billing_address: str | None
    npwp: str | None
    note: str | None


def _line(value: str, *, max_length: int, min_length: int = 1) -> str:
    """One visible line: no control, bidi or other invisible characters."""
    text = clean_single_line(value, max_length=max_length, min_length=min_length)
    return clean_visible_text(text, max_length=max_length, max_lines=1) if text else text


def _lines(value: str, *, max_length: int, max_lines: int) -> str:
    text = clean_multi_line(value, max_length=max_length)
    return clean_visible_text(text, max_length=max_length, max_lines=max_lines) if text else text


def _phone(value: str) -> str:
    text = value.strip()
    if _PHONE.fullmatch(text) is None:
        raise _Rejected("invalid_phone")
    return text


def _email(value: str) -> str:
    text = value.strip()
    if len(text) > EMAIL_MAX or _EMAIL.fullmatch(text) is None:
        raise _Rejected("invalid_email")
    return _line(text, max_length=EMAIL_MAX)


def _npwp(value: str) -> str:
    digits = value.strip().translate(_NPWP_SEPARATORS)
    if _NPWP.fullmatch(digits) is None:
        raise _Rejected("invalid_npwp")
    return digits


def _one(field: str, clean: Callable[[str], str], value: str) -> str:
    try:
        return clean(value)
    except (TextRejected, _Rejected) as rejected:
        raise ValidationFailed(field_errors=[FieldError(field=field, code=rejected.code)]) from None


def clean_phone(value: str, *, field: str = "phone") -> str:
    return _one(field, _phone, value)


def clean_email(value: str, *, field: str = "email") -> str:
    return _one(field, _email, value)


def clean_npwp(value: str, *, field: str = "npwp") -> str:
    return _one(field, _npwp, value)


def clean_reason(value: str, *, field: str = "reason", max_length: int = REASON_MAX) -> str:
    return _one(field, lambda text: _line(text, max_length=max_length), value)


def clean_client_fields(
    *,
    display_name: str,
    contact_name: str | None = None,
    phone: str | None = None,
    email: str | None = None,
    billing_address: str | None = None,
    npwp: str | None = None,
    note: str | None = None,
) -> ClientFields:
    errors: list[FieldError] = []

    def run(
        field: str, clean: Callable[[str], str], value: str | None, *, required: bool = False
    ) -> str | None:
        if value is None or (not required and not value.strip()):
            return None
        try:
            return clean(value)
        except (TextRejected, _Rejected) as rejected:
            errors.append(FieldError(field=field, code=rejected.code))
            return None

    cleaned = ClientFields(
        display_name=run(
            "display_name", lambda v: _line(v, max_length=DISPLAY_NAME_MAX), display_name, required=True
        )
        or "",
        contact_name=run("contact_name", lambda v: _line(v, max_length=CONTACT_NAME_MAX), contact_name),
        phone=run("phone", _phone, phone),
        email=run("email", _email, email),
        billing_address=run(
            "billing_address",
            lambda v: _lines(v, max_length=ADDRESS_MAX, max_lines=ADDRESS_LINES_MAX),
            billing_address,
        ),
        npwp=run("npwp", _npwp, npwp),
        note=run("note", lambda v: _lines(v, max_length=NOTE_MAX, max_lines=NOTE_MAX), note),
    )
    if errors:
        raise ValidationFailed(field_errors=errors)
    return cleaned
