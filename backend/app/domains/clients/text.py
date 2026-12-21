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
ITEM_NAME_MAX = 120
ITEM_DESCRIPTION_MAX = 1000
ITEM_DESCRIPTION_LINES_MAX = 20
BUSINESS_NAME_MAX = 120
BANK_NAME_MAX = 60
ACCOUNT_HOLDER_MAX = 120
# Quote versions (Task 5). The line caps bound a printed quote to a few pages (documents.MAX_PAGES).
QUOTE_TITLE_MAX = 200
SCOPE_MAX = 4000
SCOPE_LINES_MAX = 80
EXCLUSIONS_MAX = 2000
EXCLUSIONS_LINES_MAX = 40
CLIENT_NOTE_MAX = 1000
CLIENT_NOTE_LINES_MAX = 20

_PHONE = re.compile(r"[0-9+() -]{6,30}", re.ASCII)
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_NPWP = re.compile(r"[0-9]{15,16}", re.ASCII)
_NPWP_SEPARATORS = str.maketrans("", "", ".-")
_BANK_ACCOUNT = re.compile(r"[0-9]{6,20}", re.ASCII)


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


def clean_line(value: str, *, field: str, max_length: int) -> str:
    """One visible line such as a title: trimmed, ``too_short`` when empty, ``too_long`` past the limit."""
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


# ---------------------------------------------------------------------- rate card items
def clean_item_name(value: str) -> str:
    """A rate card item's name: one visible line, 1-120 characters (``TextRejected`` otherwise)."""
    return _line(value, max_length=ITEM_NAME_MAX)


def clean_item_description(value: str) -> str | None:
    """A rate card item's description: at most 1000 characters on 20 lines; blank is ``None``."""
    if not value.strip():
        return None
    return _lines(value, max_length=ITEM_DESCRIPTION_MAX, max_lines=ITEM_DESCRIPTION_LINES_MAX)


# ---------------------------------------------------------------------- document profiles
@dataclass(frozen=True)
class ProfileFields:
    business_name: str
    address: str
    phone: str | None
    email: str | None
    npwp: str | None
    bank_name: str
    bank_account_number: str
    bank_account_holder: str


def _bank_account(value: str) -> str:
    """Digits only, as printed: a separator is refused, not removed, so what the Owner typed prints."""
    text = value.strip()
    if _BANK_ACCOUNT.fullmatch(text) is None:
        raise _Rejected("invalid_bank_account")
    return text


def clean_profile_fields(
    *,
    business_name: str,
    address: str,
    phone: str | None,
    email: str | None,
    npwp: str | None,
    bank_name: str,
    bank_account_number: str,
    bank_account_holder: str,
) -> ProfileFields:
    errors: list[FieldError] = []

    def run(field: str, clean: Callable[[str], str], value: str | None, *, required: bool) -> str | None:
        if value is None or (not required and not value.strip()):
            return None
        try:
            return clean(value)
        except (TextRejected, _Rejected) as rejected:
            errors.append(FieldError(field=field, code=rejected.code))
            return None

    cleaned = ProfileFields(
        business_name=run(
            "business_name", lambda v: _line(v, max_length=BUSINESS_NAME_MAX), business_name, required=True
        )
        or "",
        address=run(
            "address",
            lambda v: _lines(v, max_length=ADDRESS_MAX, max_lines=ADDRESS_LINES_MAX) or _too_short(),
            address,
            required=True,
        )
        or "",
        phone=run("phone", _phone, phone, required=False),
        email=run("email", _email, email, required=False),
        npwp=run("npwp", _npwp, npwp, required=False),
        bank_name=run("bank_name", lambda v: _line(v, max_length=BANK_NAME_MAX), bank_name, required=True)
        or "",
        bank_account_number=run("bank_account_number", _bank_account, bank_account_number, required=True)
        or "",
        bank_account_holder=run(
            "bank_account_holder",
            lambda v: _line(v, max_length=ACCOUNT_HOLDER_MAX),
            bank_account_holder,
            required=True,
        )
        or "",
    )
    if errors:
        raise ValidationFailed(field_errors=errors)
    return cleaned


@dataclass(frozen=True)
class QuoteText:
    title: str
    scope: str | None
    exclusions: str | None
    client_note: str | None


def clean_quote_text(
    *, title: str, scope: str | None, exclusions: str | None, client_note: str | None
) -> QuoteText:
    """A quote version's text, printed on its PDF: every bad field named at once."""
    errors: list[FieldError] = []

    def run(
        field: str, clean: Callable[[str], str], value: str | None, *, required: bool = False
    ) -> str | None:
        if value is None or (not required and not value.strip()):
            return None
        try:
            return clean(value)
        except TextRejected as rejected:
            errors.append(FieldError(field=field, code=rejected.code))
            return None

    cleaned = QuoteText(
        title=run("title", lambda v: _line(v, max_length=QUOTE_TITLE_MAX), title, required=True) or "",
        scope=run("scope", lambda v: _lines(v, max_length=SCOPE_MAX, max_lines=SCOPE_LINES_MAX), scope),
        exclusions=run(
            "exclusions",
            lambda v: _lines(v, max_length=EXCLUSIONS_MAX, max_lines=EXCLUSIONS_LINES_MAX),
            exclusions,
        ),
        client_note=run(
            "client_note",
            lambda v: _lines(v, max_length=CLIENT_NOTE_MAX, max_lines=CLIENT_NOTE_LINES_MAX),
            client_note,
        ),
    )
    if errors:
        raise ValidationFailed(field_errors=errors)
    return cleaned


def clean_note(value: str | None, *, field: str = "note", max_length: int = CLIENT_NOTE_MAX) -> str | None:
    """A free note on a decision (the client's answer): blank is ``None``."""
    if value is None or not value.strip():
        return None
    return _one(
        field, lambda text: _lines(text, max_length=max_length, max_lines=CLIENT_NOTE_LINES_MAX), value
    )


def _too_short() -> str:
    raise TextRejected("too_short")
