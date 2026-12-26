"""Kopi costs and order money (docs/phase-5/DESIGN.md section 6).

Deterministic and pure: no model, no float, no I/O. Quantities are in an item's base unit (3 places), unit
costs have 6 places, movement values and HPP 4 places, and money is whole rupiah. Every rounding is
``ROUND_HALF_UP``. Inputs the API schemas already bound (quantities, percentages, prices) are checked again
here and refused with ``ValueError``; refusals a person can cause with valid input are
``CostingRejected`` with the API error code.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from typing import Literal

QUANTITY = Decimal("0.001")
COST = Decimal("0.000001")
VALUE = Decimal("0.0001")
RUPIAH = Decimal(1)
HUNDRED = Decimal(100)
ZERO = Decimal(0)

MAX_LINES = 50
MAX_LINE_QUANTITY = 999
MAX_UNIT_PRICE = Decimal(110_000_000)  # a price (<= 10 000 000) plus at most ten add-ons of <= 10 000 000
MAX_ORDER = Decimal(100_000_000_000)  # what an order's money columns hold (migration 0007)
MAX_PROMO_PERCENT = 90
MAX_FEE_PERCENT = Decimal(50)

DiscountKind = Literal["NONE", "PERSEN", "RUPIAH"]


class CostingRejected(ValueError):
    """Valid input that the rules of section 6 refuse. ``code`` is the API error code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Balance:
    on_hand: Decimal
    avg_cost: Decimal


@dataclass(frozen=True)
class Discount:
    kind: DiscountKind
    value: Decimal


@dataclass(frozen=True)
class LineTotals:
    line_total: Decimal
    promo: Decimal
    discount: Decimal
    net: Decimal
    platform_fee: Decimal


@dataclass(frozen=True)
class OrderTotals:
    subtotal: Decimal
    promo: Decimal
    discount: Decimal
    total: Decimal
    platform_fee: Decimal
    lines: tuple[LineTotals, ...]


def _round(value: Decimal, places: Decimal) -> Decimal:
    return value.quantize(places, rounding=ROUND_HALF_UP)


def _whole(value: Decimal) -> bool:
    return value.is_finite() and value == value.to_integral_value()


def _positive(quantity: Decimal) -> None:
    if not quantity.is_finite() or quantity <= 0:
        raise ValueError("a movement quantity is positive")


def receive(balance: Balance, quantity: Decimal, cost: Decimal) -> Balance:
    """Stock in at ``cost`` per base unit: the moving average when there is stock, else the incoming cost."""
    _positive(quantity)
    if not cost.is_finite() or cost < 0:
        raise ValueError("a unit cost is not negative")
    on_hand = _round(balance.on_hand + quantity, QUANTITY)
    if balance.on_hand <= 0:  # negative stock does not take part in the average
        return Balance(on_hand=on_hand, avg_cost=_round(cost, COST))
    average = (balance.on_hand * balance.avg_cost + quantity * cost) / (balance.on_hand + quantity)
    return Balance(on_hand=on_hand, avg_cost=_round(average, COST))


def issue(balance: Balance, quantity: Decimal) -> tuple[Balance, Decimal]:
    """Stock out at the average: the new balance (it may go below zero) and the movement's (negative)
    value."""
    _positive(quantity)
    value = _round(-(quantity * balance.avg_cost), VALUE)
    return Balance(on_hand=_round(balance.on_hand - quantity, QUANTITY), avg_cost=balance.avg_cost), value


def unit_cost(total: Decimal, quantity: Decimal) -> Decimal:
    """What one base unit of a received line cost."""
    _positive(quantity)
    return _round(total / quantity, COST)


def to_base(entered: Decimal, factor: Decimal) -> Decimal:
    """A quantity entered in purchase units, in base units."""
    _positive(factor)
    return _round(entered * factor, QUANTITY)


def usage[K](base: Mapping[K, Decimal], deltas: Iterable[Mapping[K, Decimal]]) -> dict[K, Decimal]:
    """Per item: the recipe's quantity plus the deltas of the selected options. Items that end at zero are not
    used at all (a swapped-out cup); an item below zero is refused."""
    used: dict[K, Decimal] = dict(base)
    for delta in deltas:
        for item, quantity in delta.items():
            used[item] = used.get(item, ZERO) + quantity
    if any(quantity < 0 for quantity in used.values()):
        raise CostingRejected("OPTION_USAGE_NEGATIVE")
    return {item: quantity for item, quantity in used.items() if quantity != 0}


def _with_waste(waste_percent: Decimal) -> Decimal:
    if not waste_percent.is_finite() or not ZERO <= waste_percent <= MAX_FEE_PERCENT:
        raise ValueError("a waste percentage is 0 to 50")
    return 1 + waste_percent / HUNDRED


def issue_quantity(per_unit: Decimal, waste_percent: Decimal, quantity: int) -> Decimal:
    """How much of an item ``quantity`` products take from stock, waste included."""
    if isinstance(quantity, bool) or quantity < 1:
        raise ValueError("a product quantity is at least 1")
    return _round(per_unit * _with_waste(waste_percent) * quantity, QUANTITY)


def racik_hpp[K](used: Mapping[K, Decimal], waste_percent: Decimal, avg: Mapping[K, Decimal]) -> Decimal:
    """The HPP of one made-to-order product: its usage, with waste, at the items' averages."""
    factor = _with_waste(waste_percent)
    return _round(sum((quantity * factor * avg[item] for item, quantity in used.items()), ZERO), VALUE)


def batch_quantity(per_batch: Decimal, batch_count: Decimal) -> Decimal:
    """A production recipe's quantity (a line, or the standard yield) for ``batch_count`` batches."""
    if not batch_count.is_finite() or batch_count <= 0:
        raise ValueError("a batch count is more than 0")
    return _round(per_batch * batch_count, QUANTITY)


def production_unit_cost(consumed_value: Decimal, actual_yield: Decimal) -> Decimal:
    """The cost of one unit a production batch made: what it consumed over what it actually yielded."""
    _positive(actual_yield)
    return _round(consumed_value / actual_yield, COST)


def adjusted_avg(avg: Decimal, percent: int) -> Decimal:
    """An average raised or lowered by ``percent`` (a what-if, never stored)."""
    return _round(avg * (100 + percent) / HUNDRED, COST)


def unit_margin(price: Decimal, fee_percent: Decimal, hpp: Decimal) -> Decimal:
    """What one unit leaves after the platform's cut and its HPP."""
    fee = _round(price * fee_percent / HUNDRED, RUPIAH)
    return _round(price - fee - hpp, VALUE)


def allocate(amount: Decimal, weights: Sequence[Decimal]) -> list[Decimal]:
    """Split whole rupiah over ``weights`` by the largest remainder (ties to the earlier line), so the parts
    always add up to ``amount``. With no weight at all, everything goes to the first line."""
    if not weights:
        raise ValueError("allocation needs at least one line")
    if not _whole(amount) or amount < 0 or any(not weight.is_finite() or weight < 0 for weight in weights):
        raise ValueError("allocation is of whole rupiah over non-negative weights")
    total = sum(weights, ZERO)
    if total == 0:
        return [amount, *(ZERO for _ in weights[1:])]
    exact = [Fraction(amount) * Fraction(weight) / Fraction(total) for weight in weights]
    shares = [int(share) for share in exact]  # floor: every share is non-negative
    left = int(amount) - sum(shares)
    order = sorted(range(len(weights)), key=lambda index: (-(exact[index] - shares[index]), index))
    for index in order[:left]:
        shares[index] += 1
    return [Decimal(share) for share in shares]


def _check_discount(discount: Discount) -> None:
    value = discount.value
    if discount.kind == "NONE":
        if value != 0:
            raise ValueError("no discount has no value")
    elif discount.kind == "PERSEN":
        if not _whole(value) or not 1 <= value <= 100:
            raise ValueError("a percent discount is a whole 1 to 100")
    elif discount.kind == "RUPIAH":
        if not _whole(value) or value < 1:
            raise ValueError("a rupiah discount is whole and positive")
    else:
        raise ValueError("unknown discount kind")


def price_order(
    lines: Sequence[tuple[Decimal, int]], *, promo_percent: int, discount: Discount, fee_percent: Decimal
) -> OrderTotals:
    """The totals of an order whose lines are ``(unit price, quantity)``.

    The channel promo is a percentage of the subtotal, the manual discount a percentage of (or rupiah from)
    what is left, the total what remains after both, and the platform fee a percentage of the total; each is
    whole rupiah and spread over the lines by the largest remainder, so the lines add up to the order."""
    if not 1 <= len(lines) <= MAX_LINES:
        raise ValueError("an order has 1 to 50 lines")
    for price, quantity in lines:
        if not _whole(price) or not 1 <= price <= MAX_UNIT_PRICE:
            raise ValueError("a unit price is whole rupiah")
        if isinstance(quantity, bool) or not 1 <= quantity <= MAX_LINE_QUANTITY:
            raise ValueError("a line quantity is 1 to 999")
    if isinstance(promo_percent, bool) or not 0 <= promo_percent <= MAX_PROMO_PERCENT:
        raise ValueError("a promo is 0 to 90 percent")
    if not fee_percent.is_finite() or not ZERO <= fee_percent <= MAX_FEE_PERCENT:
        raise ValueError("a platform fee is 0 to 50 percent")
    _check_discount(discount)

    line_totals = [price * quantity for price, quantity in lines]
    subtotal = sum(line_totals, ZERO)
    if subtotal > MAX_ORDER:
        raise CostingRejected("ORDER_TOO_LARGE")
    promo = _round(subtotal * promo_percent / HUNDRED, RUPIAH)
    left = subtotal - promo
    if discount.kind == "PERSEN":
        manual = _round(left * discount.value / HUNDRED, RUPIAH)
    elif discount.kind == "RUPIAH":
        if discount.value > left:
            raise CostingRejected("DISCOUNT_TOO_LARGE")
        manual = discount.value
    else:
        manual = ZERO
    total = left - manual
    fee = _round(total * fee_percent / HUNDRED, RUPIAH)

    promos = allocate(promo, line_totals)
    after_promo = [line - share for line, share in zip(line_totals, promos, strict=True)]
    discounts = allocate(manual, after_promo)
    nets = [line - share for line, share in zip(after_promo, discounts, strict=True)]
    fees = allocate(fee, nets)
    return OrderTotals(
        subtotal=subtotal,
        promo=promo,
        discount=manual,
        total=total,
        platform_fee=fee,
        lines=tuple(
            LineTotals(line_total=line, promo=p, discount=d, net=n, platform_fee=f)
            for line, p, d, n, f in zip(line_totals, promos, discounts, nets, fees, strict=True)
        ),
    )


def needs_discount_approval(totals: OrderTotals, max_manual_percent: int, *, discount: Discount) -> bool:
    """Whether a manual discount is above the unit's policy and needs another person's approval.

    A percent discount is compared as entered (10 % under a 10 % policy never needs approval, whatever the
    rounding of its rupiah); a rupiah discount by its share of what was left after the promo."""
    if isinstance(max_manual_percent, bool) or not 0 <= max_manual_percent <= 100:
        raise ValueError("a discount policy is 0 to 100 percent")
    if discount.kind == "NONE" or totals.discount == 0:
        return False
    if discount.kind == "PERSEN":
        return discount.value > max_manual_percent
    return totals.discount * HUNDRED > max_manual_percent * (totals.subtotal - totals.promo)


def expected_cash(
    modal: Decimal,
    payments: Decimal,
    refunds: Decimal,
    cash_out: Decimal,
    owner_in: Decimal,
    owner_out: Decimal,
) -> Decimal:
    """The cash a drawer should hold at day close: the float, cash taken, less cash refunds and cash paid out,
    plus Owner deposits, less Owner drawings."""
    return modal + payments - refunds - cash_out + owner_in - owner_out


def difference(expected: Decimal, counted: Decimal) -> Decimal:
    """Counted less expected: negative is short, positive is over."""
    return counted - expected


def whole_rupiah(value: Decimal) -> Decimal:
    """A value (an HPP of 4 places) to the whole rupiah a report file shows."""
    return _round(value, RUPIAH)


def gross_profit(net: Decimal, platform_fee: Decimal, hpp: Decimal) -> Decimal:
    """Net sales less the platform's cut less HPP, to the whole rupiah (before operating costs)."""
    return _round(net - platform_fee - hpp, RUPIAH)


def change_percent(current: Decimal, previous: Decimal) -> int | None:
    """How much ``current`` is above (or below) ``previous`` in whole percent; ``None`` without something
    above zero to compare with."""
    if previous <= 0:
        return None
    return int(_round((current - previous) * HUNDRED / previous, RUPIAH))
