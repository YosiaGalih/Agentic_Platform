"""Quote money is computed here, in whole rupiah with ROUND_HALF_UP, never by a model (docs/phase-4/DESIGN.md
section 6, CLAUDE.md rule 5)."""

from __future__ import annotations

import random
from decimal import Decimal

import pytest
from app.domains.clients.pricing import (
    PricingRejected,
    QuoteTotals,
    applied,
    format_rupiah,
    parse_rupiah,
    price_quote,
    rupiah_text,
    withholding_reference,
)

D = Decimal


def test_a_discounted_quote_splits_into_dp_and_final() -> None:
    totals = price_quote([(D(1500000), 1)], discount_percent=10, dp_percent=50, max_discount_percent=20)
    assert totals == QuoteTotals(
        subtotal=D(1500000),
        discount=D(150000),
        total=D(1350000),
        dp_amount=D(675000),
        final_amount=D(675000),
        tax_mode="NONE",
        tax_amount=D(0),
    )


def test_the_dp_rounds_half_up_and_the_final_takes_the_rest() -> None:
    totals = price_quote([(D(333333), 1)], discount_percent=0, dp_percent=50, max_discount_percent=20)
    assert (totals.dp_amount, totals.final_amount) == (D(166667), D(166666))


def test_lines_multiply_and_add_up() -> None:
    totals = price_quote(
        [(D(1500000), 2), (D(250000), 3)], discount_percent=5, dp_percent=30, max_discount_percent=20
    )
    assert totals.subtotal == D(3750000)
    assert totals.discount == D(187500)
    assert totals.total == D(3562500)
    assert totals.dp_amount == D(1068750)
    assert totals.final_amount == D(2493750)


@pytest.mark.parametrize(
    ("lines", "discount", "dp", "code"),
    [
        ([(D(1500000), 1)], 21, 50, "BAD_PERCENT"),
        ([(D(1500000), 1)], -1, 50, "BAD_PERCENT"),
        ([(D(1500000), 1)], 0, 56, "BAD_PERCENT"),
        ([(D(1500000), 1)], 0, 105, "BAD_PERCENT"),
        ([(D(1500000), 1)], 0, -5, "BAD_PERCENT"),
        ([(D(0), 1)], 0, 50, "PRICE_OUT_OF_RANGE"),
        ([(D(1000000001), 1)], 0, 50, "PRICE_OUT_OF_RANGE"),
        ([(D("1500000.50"), 1)], 0, 50, "PRICE_OUT_OF_RANGE"),
        ([(D(1500000), 0)], 0, 50, "QUANTITY_OUT_OF_RANGE"),
        ([(D(1500000), 101)], 0, 50, "QUANTITY_OUT_OF_RANGE"),
        ([(D(1000000000), 10), (D(1), 1)], 0, 50, "TOTAL_OUT_OF_RANGE"),
        ([], 0, 50, "ZERO_TOTAL"),
    ],
)
def test_out_of_range_input_is_refused(
    lines: list[tuple[Decimal, int]], discount: int, dp: int, code: str
) -> None:
    with pytest.raises(PricingRejected) as raised:
        price_quote(lines, discount_percent=discount, dp_percent=dp, max_discount_percent=20)
    assert raised.value.code == code


def test_the_largest_quote_is_allowed() -> None:
    totals = price_quote([(D(1000000000), 10)], discount_percent=0, dp_percent=100, max_discount_percent=20)
    assert (totals.total, totals.dp_amount, totals.final_amount) == (D(10000000000), D(10000000000), D(0))


def test_dp_and_final_always_add_up_to_the_total() -> None:
    rng = random.Random(20261221)  # a seeded generator: the property test is reproducible
    for _ in range(1000):
        lines = [(D(rng.randint(1, 20_000_000)), rng.randint(1, 100)) for _ in range(rng.randint(1, 5))]
        max_discount = rng.randint(0, 50)
        totals = price_quote(
            lines,
            discount_percent=rng.randint(0, max_discount),
            dp_percent=5 * rng.randint(0, 20),
            max_discount_percent=max_discount,
        )
        assert totals.dp_amount + totals.final_amount == totals.total
        assert totals.subtotal - totals.discount == totals.total
        for value in (totals.subtotal, totals.discount, totals.total, totals.dp_amount, totals.final_amount):
            assert value == value.to_integral_value()
            assert value >= 0


def test_a_payment_applies_cash_and_withholding() -> None:
    assert applied(D(1323000), D(27000)) == D(1350000)


@pytest.mark.parametrize(
    ("amount", "two", "four"),
    [(D(1350000), D(27000), D(54000)), (D(25), D(1), D(1)), (D(37), D(1), D(1)), (D(38), D(1), D(2))],
)
def test_the_pph23_reference_rounds_half_up(amount: Decimal, two: Decimal, four: Decimal) -> None:
    assert withholding_reference(amount) == (two, four)


@pytest.mark.parametrize(
    ("text", "value"), [("0", D(0)), ("1500000", D(1500000)), ("99999999999", D(99999999999))]
)
def test_rupiah_strings_parse(text: str, value: Decimal) -> None:
    assert parse_rupiah(text) == value


@pytest.mark.parametrize("text", ["", "01", "1.5", "1,500", "-1", "1e6", " 1", "100000000000", "١٢"])
def test_other_strings_are_not_rupiah(text: str) -> None:
    with pytest.raises(ValueError, match="rupiah"):
        parse_rupiah(text)


@pytest.mark.parametrize(
    ("value", "text"),
    [(D(0), "Rp 0"), (D(1500), "Rp 1.500"), (D(1500000), "Rp 1.500.000"), (D(10**10), "Rp 10.000.000.000")],
)
def test_rupiah_formats_with_dots(value: Decimal, text: str) -> None:
    assert format_rupiah(value) == text


def test_rupiah_text_is_the_api_string_of_a_stored_amount() -> None:
    assert rupiah_text(Decimal("1500000.00")) == "1500000"
    assert rupiah_text(Decimal("0.00")) == "0"
    assert parse_rupiah(rupiah_text(Decimal("10000000000.00"))) == Decimal(10_000_000_000)
    with pytest.raises(ValueError, match="not a whole rupiah amount"):
        rupiah_text(Decimal("1.50"))
