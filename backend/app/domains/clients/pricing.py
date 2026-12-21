"""Quote and payment money, in whole rupiah (docs/phase-4/DESIGN.md section 6).

Deterministic and pure: no model, no float. Amounts are ``Decimal`` whole rupiah, rounded ``ROUND_HALF_UP``
where a percentage makes a fraction; the DP is rounded and the final payment takes the rest, so the two always
add up to the total. At the API boundary money is a string matching ``^(0|[1-9][0-9]{0,10})$``.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

MIN_UNIT_PRICE = Decimal(1)
MAX_UNIT_PRICE = Decimal(1_000_000_000)
MAX_QUANTITY = 100
MAX_TOTAL = Decimal(10_000_000_000)
DP_STEP = 5
WITHHOLDING_RATES = (Decimal("0.02"), Decimal("0.04"))  # PPh 23 with and without the client's NPWP

_RUPIAH = re.compile(r"(0|[1-9][0-9]{0,10})", re.ASCII)
_HUNDRED = Decimal(100)
_ONE = Decimal(1)


class PricingRejected(ValueError):
    """The input is outside the bounds of section 6. ``code`` is the API error code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PricedLine:
    unit_price: Decimal
    quantity: int
    line_total: Decimal


@dataclass(frozen=True)
class QuoteTotals:
    subtotal: Decimal
    discount: Decimal
    total: Decimal
    dp_amount: Decimal
    final_amount: Decimal
    tax_mode: Literal["NONE"]
    tax_amount: Decimal


def _whole(value: Decimal) -> Decimal:
    return value.quantize(_ONE, rounding=ROUND_HALF_UP)


def _is_whole(value: Decimal) -> bool:
    return value.is_finite() and value == value.to_integral_value()


def price_line(unit_price: Decimal, quantity: int) -> PricedLine:
    if not _is_whole(unit_price) or not MIN_UNIT_PRICE <= unit_price <= MAX_UNIT_PRICE:
        raise PricingRejected("PRICE_OUT_OF_RANGE")
    if isinstance(quantity, bool) or not 1 <= quantity <= MAX_QUANTITY:
        raise PricingRejected("QUANTITY_OUT_OF_RANGE")
    return PricedLine(unit_price=unit_price, quantity=quantity, line_total=unit_price * quantity)


def price_quote(
    lines: Sequence[tuple[Decimal, int]], *, discount_percent: int, dp_percent: int, max_discount_percent: int
) -> QuoteTotals:
    """Totals of a quote whose lines are ``(unit_price, quantity)``; the discount is at most the rate card's
    ``max_discount_percent`` and the DP a multiple of 5 from 0 to 100."""
    if not 0 <= discount_percent <= max_discount_percent:
        raise PricingRejected("BAD_PERCENT")
    if not 0 <= dp_percent <= 100 or dp_percent % DP_STEP:
        raise PricingRejected("BAD_PERCENT")
    subtotal = sum((price_line(price, quantity).line_total for price, quantity in lines), Decimal(0))
    discount = _whole(subtotal * discount_percent / _HUNDRED)
    total = subtotal - discount
    if total > MAX_TOTAL:
        raise PricingRejected("TOTAL_OUT_OF_RANGE")
    if total <= 0:
        raise PricingRejected("ZERO_TOTAL")
    dp_amount = _whole(total * dp_percent / _HUNDRED)
    return QuoteTotals(
        subtotal=subtotal,
        discount=discount,
        total=total,
        dp_amount=dp_amount,
        final_amount=total - dp_amount,
        tax_mode="NONE",
        tax_amount=Decimal(0),
    )


def applied(cash: Decimal, withholding: Decimal) -> Decimal:
    """What a payment pays off on its invoice: the cash received plus the tax the client withheld."""
    return cash + withholding


def withholding_reference(applied_amount: Decimal) -> tuple[Decimal, Decimal]:
    """PPh 23 at 2 % and 4 % of the applied amount, for the person recording a payment to compare with."""
    low, high = WITHHOLDING_RATES
    return _whole(applied_amount * low), _whole(applied_amount * high)


def parse_rupiah(text: str) -> Decimal:
    if not isinstance(text, str) or _RUPIAH.fullmatch(text) is None:
        raise ValueError("not a whole rupiah amount")
    return Decimal(text)


def format_rupiah(value: Decimal) -> str:
    """``Rp 1.500.000``: whole rupiah with dots between thousands, as on Indonesian documents."""
    if not _is_whole(value):
        raise ValueError("not a whole rupiah amount")
    return "Rp " + f"{int(value):,}".replace(",", ".")


def rupiah_text(value: Decimal) -> str:
    """The API string of a stored amount (``1500000.00`` → ``"1500000"``); a fraction is a bug, not input."""
    if not _is_whole(value):
        raise ValueError("not a whole rupiah amount")
    return str(int(value))
