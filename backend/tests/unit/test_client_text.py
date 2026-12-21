"""Client fields are refused, never rewritten, when they hold invisible characters or the wrong shape
(docs/phase-4/DESIGN.md section 7; invisible characters are built from escapes for `make unicode-scan`)."""

from __future__ import annotations

import pytest
from app.core.errors import FieldError, ValidationFailed
from app.domains.clients.text import (
    clean_client_fields,
    clean_email,
    clean_npwp,
    clean_phone,
    clean_reason,
)

RLO = "\u202e"
ZERO_WIDTH_SPACE = "\u200b"


def _codes(error: ValidationFailed) -> list[tuple[str, str]]:
    return [(e.field, e.code) for e in error.field_errors or []]


def test_a_phone_with_country_code_and_dashes_passes() -> None:
    assert clean_phone(" +62 812-3456-7890 ") == "+62 812-3456-7890"


@pytest.mark.parametrize("phone", ["0812;DROP", "12345", "0812" * 8, "+62 812\n345"])
def test_other_phones_are_refused(phone: str) -> None:
    with pytest.raises(ValidationFailed) as raised:
        clean_phone(phone)
    assert raised.value.field_errors == [FieldError(field="phone", code="invalid_phone")]


def test_npwp_keeps_digits_only() -> None:
    assert clean_npwp("01.234.567.8-901.000") == "012345678901000"
    assert clean_npwp("0123456789012345") == "0123456789012345"


@pytest.mark.parametrize("npwp", ["01.234.567.8-901", "01 234 567 8 901 000", "0123456789012345678", "NPWP"])
def test_other_npwp_are_refused(npwp: str) -> None:
    with pytest.raises(ValidationFailed) as raised:
        clean_npwp(npwp)
    assert _codes(raised.value) == [("npwp", "invalid_npwp")]


def test_an_email_is_trimmed() -> None:
    assert clean_email(" budi@kopi.test ") == "budi@kopi.test"


@pytest.mark.parametrize(
    "email", ["budi", "budi@", "@kopi.test", "budi@kopi", "bu di@kopi.test", "a" * 250 + "@k.id"]
)
def test_other_emails_are_refused(email: str) -> None:
    with pytest.raises(ValidationFailed) as raised:
        clean_email(email)
    assert _codes(raised.value) == [("email", "invalid_email")]


def test_client_fields_are_cleaned_together() -> None:
    fields = clean_client_fields(
        display_name=" PT Kopi Nusantara ",
        contact_name="Budi",
        phone="0812 3456 7890",
        email="budi@kopi.test",
        billing_address="Jl. Kopi 1\nJakarta",
        npwp="01.234.567.8-901.000",
        note=None,
    )
    assert fields.display_name == "PT Kopi Nusantara"
    assert fields.npwp == "012345678901000"
    assert fields.billing_address == "Jl. Kopi 1\nJakarta"
    assert fields.note is None


def test_empty_optional_fields_become_none() -> None:
    fields = clean_client_fields(display_name="Klien", contact_name="  ", phone="", email=None, npwp="")
    assert (fields.contact_name, fields.phone, fields.email, fields.npwp) == (None, None, None, None)


def test_every_bad_field_is_named() -> None:
    with pytest.raises(ValidationFailed) as raised:
        clean_client_fields(
            display_name=f"PT Kopi{RLO}Nusantara",
            contact_name="B" * 121,
            phone="0812;DROP",
            email="budi",
            billing_address="Jl. Kopi" + ZERO_WIDTH_SPACE,
            npwp="12",
            note="x" * 2001,
        )
    assert _codes(raised.value) == [
        ("display_name", "bidi_control_characters"),
        ("contact_name", "too_long"),
        ("phone", "invalid_phone"),
        ("email", "invalid_email"),
        ("billing_address", "invisible_characters"),
        ("npwp", "invalid_npwp"),
        ("note", "too_long"),
    ]


@pytest.mark.parametrize(
    ("name", "code"),
    [("", "too_short"), ("K" * 121, "too_long"), ("PT" + ZERO_WIDTH_SPACE, "invisible_characters")],
)
def test_the_display_name_is_required_and_visible(name: str, code: str) -> None:
    with pytest.raises(ValidationFailed) as raised:
        clean_client_fields(display_name=name)
    assert _codes(raised.value) == [("display_name", code)]


def test_a_reason_is_one_to_five_hundred_visible_characters() -> None:
    assert clean_reason(" Klien membatalkan ") == "Klien membatalkan"
    for reason, code in (("", "too_short"), ("x" * 501, "too_long"), (f"ok{RLO}", "bidi_control_characters")):
        with pytest.raises(ValidationFailed) as raised:
            clean_reason(reason)
        assert _codes(raised.value) == [("reason", code)]
