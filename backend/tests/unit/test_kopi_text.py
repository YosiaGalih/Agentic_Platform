"""Kopi text rules (docs/phase-5/IMPLEMENTATION_PLAN.md, the text table): codes are refused, never rewritten;
names, reasons, notes and references are bounded and free of invisible characters."""

from __future__ import annotations

from decimal import Decimal

import pytest
from app.core.errors import AppError, ValidationFailed
from app.domains.kopi.quantities import (
    cost_text,
    parse_percent,
    parse_quantity,
    percent_text,
    quantity_text,
    value_text,
)
from app.domains.kopi.text import clean_code, clean_name, clean_note, clean_reason, clean_reference

RLO = "\u202e"  # built from an escape: no hidden characters in this file


def _code_of(error: ValidationFailed) -> str:
    assert error.field_errors
    return error.field_errors[0].code


@pytest.mark.parametrize(
    "value", ["kopi susu", "Kopi_Susu", "1KOPI", "K", "KOPI SUSU", "KOPI-SUSU", "A" * 31]
)
def test_bad_codes_are_refused_not_rewritten(value: str) -> None:
    with pytest.raises(ValidationFailed) as refused:
        clean_code(value, field="code")
    assert _code_of(refused.value) == "invalid_code"
    assert refused.value.field_errors
    assert refused.value.field_errors[0].field == "code"


def test_good_codes_are_kept() -> None:
    assert clean_code("KOPI_SUSU", field="code") == "KOPI_SUSU"
    assert clean_code("  G12 ", field="code") == "G12"
    assert clean_code("A" * 30, field="code") == "A" * 30


def test_product_codes_are_at_most_27_characters() -> None:
    assert clean_code("P" * 27, field="code", product=True) == "P" * 27
    with pytest.raises(ValidationFailed):
        clean_code("P" * 28, field="code", product=True)


def test_the_finished_goods_prefix_is_reserved() -> None:
    with pytest.raises(AppError) as refused:
        clean_code("PJ_KOPI", field="code")
    assert refused.value.code == "CODE_RESERVED"
    assert refused.value.status_code == 400


def test_names_reasons_notes_and_references() -> None:
    assert clean_name("  Kopi Susu Gula Aren ") == "Kopi Susu Gula Aren"
    with pytest.raises(ValidationFailed) as refused:
        clean_name(f"Kopi {RLO}Susu")
    assert _code_of(refused.value) == "bidi_control_characters"
    with pytest.raises(ValidationFailed) as refused:
        clean_reason("x" * 201)
    assert _code_of(refused.value) == "too_long"
    assert clean_reason("x" * 200) == "x" * 200
    with pytest.raises(ValidationFailed) as refused:
        clean_reason("   ")
    assert _code_of(refused.value) == "too_short"
    assert clean_note(None) is None
    assert clean_note("   ") is None
    assert clean_note("baris satu\nbaris dua") == "baris satu\nbaris dua"
    with pytest.raises(ValidationFailed):
        clean_note("\n".join(["x"] * 11))
    with pytest.raises(ValidationFailed):
        clean_note("x" * 501)
    assert clean_reference(" QRIS-123 ") == "QRIS-123"
    with pytest.raises(ValidationFailed):
        clean_reference("x" * 65)
    assert clean_reference("x" * 100, max_length=100) == "x" * 100


@pytest.mark.parametrize(
    ("text", "value"), [("0", "0.000"), ("12", "12.000"), ("0.5", "0.500"), ("12000.125", "12000.125")]
)
def test_quantities_parse_to_three_places(text: str, value: str) -> None:
    assert quantity_text(parse_quantity(text)) == value


@pytest.mark.parametrize("text", ["", "-1", "01", "1.2345", "1e3", " 1", "1.", "NaN", "123456789012"])
def test_bad_quantities_are_refused(text: str) -> None:
    with pytest.raises(ValueError, match="quantity"):
        parse_quantity(text)


def test_signed_quantities_and_number_texts() -> None:
    assert parse_quantity("-150", signed=True) == Decimal(-150)
    assert quantity_text(parse_quantity("-0", signed=True)) == "0.000"
    assert cost_text(Decimal("0.225")) == "0.225000"
    assert value_text(Decimal(-50)) == "-50.0000"
    assert percent_text(parse_percent("12.5")) == "12.50"
    assert parse_percent("0") == Decimal(0)
    for bad in ["100", "5.123", "-1", "05", ""]:
        with pytest.raises(ValueError, match="percentage"):
            parse_percent(bad)
