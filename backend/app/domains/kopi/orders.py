"""Kopi orders: drafts, confirmation, finishing and cancelling (docs/phase-5/DESIGN.md sections 5.3, 6, 7 and
12; plan Task 9).

* A draft holds what was ordered, never a price: every read of a draft (``DRAFT`` or ``MENUNGGU_DISKON``)
  prices it again from the newest price versions, the channel's promo of the business day, its fee and the
  unit's discount policy. Identical lines (same product and option set) are merged; the client names every
  ``PILIH_SATU`` choice itself, the server never fills in a default. Each selected option needs an add-on in
  the product's newest price version (``0`` is an add-on).
* Refusals: 400 ``OPTION_SELECTION_INVALID`` (``details.problems``), 400 ``OPTION_USAGE_NEGATIVE``,
  400 ``ORDER_TOO_LARGE`` / ``DISCOUNT_TOO_LARGE``, 409 ``PRODUCT_NOT_SELLABLE`` (``details.product_ids``)
  and 409 ``OPTION_PRICE_MISSING`` (``details.option_codes``). A draft that cannot be priced any more is
  still shown, with ``pricing_error`` and no totals.
* A manual discount above the policy waits for the Owner (``MENUNGGU_DISKON``, ``discounts.py``), who
  decides on the order as it stands: its ``payload_hash`` covers the channel, the customer, the lines, the
  discount and the totals, so any change makes the decision lapse.
* Confirming (``kopi.orders.manage`` and an ``Idempotency-Key``) refuses a passed business day, a discount
  that still needs approval and a total that is not the one the cashier saw (409 ``ORDER_TOTAL_CHANGED``
  with ``details.total``); then it locks the balances, numbers the order, writes the snapshot of every line
  (price, promo, discount and fee shares, and the HPP at the averages under the lock) and takes the stock.
  The same key with the same total returns the confirmed order again; the same key with another total is
  409 ``IDEMPOTENCY_KEY_REUSED``; another key finds the order confirmed (409 ``INVALID_ORDER_TRANSITION``).
* A confirmed order is finished when it is paid (Task 10), recorded as pay-later for a named customer, or
  sold on a marketplace (paid out by the platform). It is cancelled with or without its stock coming back:
  not made yet (``BELUM_DIBUAT``) reverses every movement at its own cost, already made (``SUDAH_DIBUAT``)
  keeps it used.
* HPP (per line and in total) is shown only to ``kopi.costs.read``. Records of other units are not found.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import cast

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import AppError, Conflict, FieldError, ValidationFailed
from app.domains.agents.canonical import payload_hash
from app.domains.audit.service import AuditEvent
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.pricing import rupiah_text
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi import costing, inventory
from app.domains.kopi.business_day import current_business_date
from app.domains.kopi.catalog import ProductKind, RecordStatus
from app.domains.kopi.channels import ChannelKind, active_promo, current_fees, current_policy
from app.domains.kopi.costing import CostingRejected, Discount, DiscountKind
from app.domains.kopi.day_close import ensure_open
from app.domains.kopi.menu import active_sale_recipes, order_channel
from app.domains.kopi.money import MoneyView, PaymentView, money_of, money_view, order_money, order_payments
from app.domains.kopi.numbering import next_order_number
from app.domains.kopi.order_status import DRAFT_STATUSES, OrderStatus
from app.domains.kopi.prices import ResolvedPrice, prices_on_channel
from app.domains.kopi.quantities import value_text
from app.domains.kopi.recipes import GroupRule, GroupView, OptionView, RecipeView
from app.domains.kopi.records import check_idempotency_key, event, key_reused
from app.domains.kopi.text import clean_note, clean_reason
from app.domains.kopi.units import changeable, require_kopi_unit, visible
from app.infrastructure.models import (
    KopiChannel,
    KopiChannelPromo,
    KopiCustomer,
    KopiDiscountApproval,
    KopiItem,
    KopiOrder,
    KopiOrderLine,
    KopiOrderLineOption,
    KopiOrderTransition,
    KopiProduct,
    KopiStockBalance,
    KopiStockMovement,
)

RESOURCE_TYPE = "kopi_order"
CURRENCY = "IDR"
MAX_OPTIONS_PER_LINE = 10
PROBLEMS = (
    "NOT_FOR_PRODUCT",
    "PILIH_SATU_MISSING",
    "PILIH_SATU_TWICE",
    "TOO_MANY_IN_GROUP",
    "TOO_MANY_OPTIONS",
    "OPTIONS_ON_STOK",
)
_HPP = costing.VALUE


class CancelStock(StrEnum):
    BELUM_DIBUAT = "BELUM_DIBUAT"  # not made yet: the stock comes back
    SUDAH_DIBUAT = "SUDAH_DIBUAT"  # already made: the stock stays used


# ---------------------------------------------------------------------- errors
def invalid_transition() -> Conflict:
    return Conflict("The order is not in a state that allows this.", code="INVALID_ORDER_TRANSITION")


def _field(field: str, code: str) -> ValidationFailed:
    return ValidationFailed(field_errors=[FieldError(field=field, code=code)])


def _costing_refusal(exc: CostingRejected) -> AppError:
    messages = {
        "OPTION_USAGE_NEGATIVE": "The selected options take away more of an item than the recipe uses.",
        "ORDER_TOO_LARGE": "The order is larger than one order may be.",
        "DISCOUNT_TOO_LARGE": "The discount is more than what is left to pay.",
    }
    return ValidationFailed(messages.get(exc.code, "The order cannot be priced."), code=exc.code)


# ---------------------------------------------------------------------- input
NO_DISCOUNT = Discount("NONE", Decimal(0))


def _price(product: _Product) -> ResolvedPrice:
    if product.price is None:  # PRODUCT_NOT_SELLABLE refused it already
        raise ValueError("an unpriced product reached pricing")
    return product.price


@dataclass(frozen=True)
class LineInput:
    product_id: uuid.UUID
    quantity: int
    option_ids: tuple[uuid.UUID, ...] = ()


@dataclass(frozen=True)
class OrderInput:
    channel_id: uuid.UUID
    lines: tuple[LineInput, ...]
    customer_id: uuid.UUID | None = None
    discount: Discount = NO_DISCOUNT
    note: str | None = None


def discount_input(kind: DiscountKind, value: str) -> Discount:
    """The discount a person entered (``value`` is whole rupiah or a whole percentage, as a string)."""
    amount = Decimal(value)
    if kind == "NONE":
        if amount != 0:
            raise _field("discount.value", "not_allowed")
    elif kind == "PERSEN":
        if not 1 <= amount <= 100:
            raise _field("discount.value", "out_of_range")
    elif amount < 1:
        raise _field("discount.value", "out_of_range")
    return Discount(kind, amount)


# ---------------------------------------------------------------------- pricing
@dataclass(frozen=True)
class PricedOption:
    option_id: uuid.UUID
    code: str
    name: str
    group_name: str
    add_on: Decimal


@dataclass(frozen=True)
class PricedLine:
    product_id: uuid.UUID
    product_code: str
    product_name: str
    product_kind: str
    quantity: int
    option_ids: tuple[uuid.UUID, ...]
    options: tuple[PricedOption, ...]
    price_id: uuid.UUID
    unit_price: Decimal
    recipe_id: uuid.UUID | None
    waste_percent: Decimal
    used: dict[uuid.UUID, Decimal]  # per product unit, before waste (STOK: its item, once)
    totals: costing.LineTotals

    def issues(self) -> dict[uuid.UUID, Decimal]:
        """What this line takes from stock, per item."""
        if self.product_kind == ProductKind.STOK:
            return {item_id: Decimal(self.quantity) for item_id in self.used}
        return {
            item_id: costing.issue_quantity(per_unit, self.waste_percent, self.quantity)
            for item_id, per_unit in self.used.items()
        }

    def hpp_unit(self, avg: dict[uuid.UUID, Decimal]) -> Decimal:
        if self.product_kind == ProductKind.STOK:
            (item_id,) = self.used
            return avg.get(item_id, Decimal(0)).quantize(_HPP, rounding=ROUND_HALF_UP)
        return costing.racik_hpp(
            self.used, self.waste_percent, {item: avg.get(item, Decimal(0)) for item in self.used}
        )


@dataclass(frozen=True)
class Pricing:
    channel: KopiChannel
    promo: KopiChannelPromo | None
    fee_percent: Decimal
    lines: tuple[PricedLine, ...]
    totals: costing.OrderTotals
    needs_approval: bool
    payload_hash: str

    def issues(self) -> dict[uuid.UUID, Decimal]:
        total: dict[uuid.UUID, Decimal] = {}
        for line in self.lines:
            for item_id, quantity in line.issues().items():
                total[item_id] = total.get(item_id, Decimal(0)) + quantity
        return total


@dataclass(frozen=True)
class _Product:
    row: KopiProduct
    price: ResolvedPrice | None
    recipe: RecipeView | None

    @property
    def sellable(self) -> bool:
        if self.row.status != RecordStatus.ACTIVE.value or self.price is None:
            return False
        return self.row.kind == ProductKind.STOK or self.recipe is not None


def _check_duplicates(lines: Sequence[LineInput]) -> None:
    errors = [
        FieldError(field=f"lines[{index}].option_ids", code="duplicate")
        for index, line in enumerate(lines)
        if len(set(line.option_ids)) != len(line.option_ids)
    ]
    if errors:
        raise ValidationFailed(field_errors=errors)


def _selection_problems(product: _Product, option_ids: Sequence[uuid.UUID]) -> builtins.list[str]:
    if product.row.kind == ProductKind.STOK:
        return ["OPTIONS_ON_STOK"] if option_ids else []
    if len(option_ids) > MAX_OPTIONS_PER_LINE:
        return ["TOO_MANY_OPTIONS"]
    if product.recipe is None:  # PRODUCT_NOT_SELLABLE refused it already
        raise ValueError("a RACIK product without an active recipe reached selection")
    groups = {option.id: group for group in product.recipe.groups for option in group.options}
    problems: set[str] = set()
    chosen: dict[str, int] = {}
    for option_id in option_ids:
        group = groups.get(option_id)
        if group is None:
            problems.add("NOT_FOR_PRODUCT")
        else:
            chosen[group.code] = chosen.get(group.code, 0) + 1
    for group in product.recipe.groups:
        count = chosen.get(group.code, 0)
        if group.rule == GroupRule.PILIH_SATU:
            if count == 0:
                problems.add("PILIH_SATU_MISSING")
            elif count > 1:
                problems.add("PILIH_SATU_TWICE")
        elif count > group.max_select:
            problems.add("TOO_MANY_IN_GROUP")
    return [problem for problem in PROBLEMS if problem in problems]


def _picked(
    recipe: RecipeView, option_ids: Sequence[uuid.UUID]
) -> builtins.list[tuple[GroupView, OptionView]]:
    """The selected options in the recipe's order."""
    wanted = set(option_ids)
    return [(group, option) for group in recipe.groups for option in group.options if option.id in wanted]


async def _products(
    session: AsyncSession, business_unit_id: uuid.UUID, lines: Sequence[LineInput], channel_id: uuid.UUID
) -> dict[uuid.UUID, _Product]:
    ids = list(dict.fromkeys(line.product_id for line in lines))
    rows = {
        row.id: row
        for row in (
            await session.execute(
                select(KopiProduct).where(
                    KopiProduct.id.in_(ids), KopiProduct.business_unit_id == business_unit_id
                )
            )
        ).scalars()
    }
    unknown = [
        FieldError(field=f"lines[{index}].product_id", code="unknown")
        for index, line in enumerate(lines)
        if line.product_id not in rows
    ]
    if unknown:
        raise ValidationFailed(field_errors=unknown)
    recipes = await active_sale_recipes(session, [i for i in ids if rows[i].kind == ProductKind.RACIK])
    prices = await prices_on_channel(session, ids, channel_id)
    return {
        product_id: _Product(
            row=rows[product_id],
            price=prices.get(product_id),
            recipe=recipes.get(product_id),
        )
        for product_id in ids
    }


async def price_order(
    session: AsyncSession, business_unit_id: uuid.UUID, data: OrderInput, *, on: date
) -> Pricing:
    """The order priced now: every check of the module docstring, in the order listed there."""
    _check_duplicates(data.lines)
    channel = await order_channel(session, business_unit_id, data.channel_id)
    if data.customer_id is not None:
        await order_customer(session, business_unit_id, data.customer_id)
    products = await _products(session, business_unit_id, data.lines, channel.id)
    unsellable = [str(product_id) for product_id, product in products.items() if not product.sellable]
    if unsellable:
        raise Conflict(
            "A product on the order cannot be sold now.",
            code="PRODUCT_NOT_SELLABLE",
            details={"product_ids": unsellable},
        )
    problems: set[str] = set()
    errors: builtins.list[FieldError] = []
    for index, line in enumerate(data.lines):
        found = _selection_problems(products[line.product_id], line.option_ids)
        problems.update(found)
        errors.extend(FieldError(field=f"lines[{index}].option_ids", code=p.lower()) for p in found)
    if problems:
        raise ValidationFailed(
            "The selected options do not fit the product.",
            code="OPTION_SELECTION_INVALID",
            field_errors=errors,
            details={"problems": [problem for problem in PROBLEMS if problem in problems]},
        )
    missing: set[str] = set()
    for line in data.lines:
        product = products[line.product_id]
        if product.recipe is not None:
            add_ons = _price(product).add_ons
            missing.update(
                option.code
                for _, option in _picked(product.recipe, line.option_ids)
                if option.code not in add_ons
            )
    if missing:
        raise Conflict(
            "An option on the order has no price in the product's current price list.",
            code="OPTION_PRICE_MISSING",
            details={"option_codes": sorted(missing)},
        )

    merged: dict[tuple[uuid.UUID, frozenset[uuid.UUID]], tuple[int, LineInput]] = {}
    for index, line in enumerate(data.lines):
        content = (line.product_id, frozenset(line.option_ids))
        first, quantity = index, line.quantity
        if content in merged:
            first, seen = merged[content]
            quantity += seen.quantity
        if quantity > costing.MAX_LINE_QUANTITY:
            raise _field(f"lines[{first}].quantity", "out_of_range")
        merged[content] = (first, LineInput(line.product_id, quantity, line.option_ids))

    priced: builtins.list[
        tuple[_Product, LineInput, builtins.list[tuple[GroupView, OptionView]], dict[uuid.UUID, Decimal]]
    ] = []
    for _, line in merged.values():
        product = products[line.product_id]
        picked = _picked(product.recipe, line.option_ids) if product.recipe is not None else []
        if product.recipe is not None:
            try:
                used = costing.usage(
                    {item.item_id: item.quantity for item in product.recipe.lines},
                    [{delta.item_id: delta.delta for delta in option.deltas} for _, option in picked],
                )
            except CostingRejected as exc:
                raise _costing_refusal(exc) from None
        elif product.row.stock_item_id is not None:
            used = {product.row.stock_item_id: Decimal(1)}
        else:  # the database gives every STOK product its item
            raise ValueError("a STOK product without a stock item")
        priced.append((product, line, picked, used))

    promo = await active_promo(session, channel.id, on)
    fee = (await current_fees(session, [channel.id]))[channel.id].fee_percent
    unit_prices = []
    for product, _line, picked, _ in priced:
        price = _price(product)
        extra = sum((price.add_ons[option.code] for _, option in picked), Decimal(0))
        unit_prices.append(price.unit_price + extra)
    try:
        totals = costing.price_order(
            [(price, line.quantity) for price, (_, line, _, _) in zip(unit_prices, priced, strict=True)],
            promo_percent=0 if promo is None else int(promo.promo_percent),
            discount=data.discount,
            fee_percent=fee,
        )
    except CostingRejected as exc:
        raise _costing_refusal(exc) from None
    policy = await current_policy(session, business_unit_id)
    needs_approval = costing.needs_discount_approval(totals, policy, discount=data.discount)

    lines = tuple(
        PricedLine(
            product_id=product.row.id,
            product_code=product.row.code,
            product_name=product.row.name,
            product_kind=product.row.kind,
            quantity=line.quantity,
            option_ids=tuple(option.id for _, option in picked),
            options=tuple(
                PricedOption(
                    option_id=option.id,
                    code=option.code,
                    name=option.name,
                    group_name=group.name,
                    add_on=_price(product).add_ons[option.code],
                )
                for group, option in picked
            ),
            price_id=_price(product).price_id,
            unit_price=unit_price,
            recipe_id=product.recipe.id if product.recipe is not None else None,
            waste_percent=product.recipe.waste_percent if product.recipe is not None else Decimal(0),
            used=used,
            totals=line_totals,
        )
        for (product, line, picked, used), unit_price, line_totals in zip(
            priced, unit_prices, totals.lines, strict=True
        )
    )
    digest = payload_hash(
        {
            "channel_id": str(channel.id),
            "customer_id": None if data.customer_id is None else str(data.customer_id),
            "lines": [
                [str(line.product_id), line.quantity, sorted(str(option_id) for option_id in line.option_ids)]
                for line in lines
            ],
            "discount": {"kind": data.discount.kind, "value": rupiah_text(data.discount.value)},
            "totals": {
                "subtotal": rupiah_text(totals.subtotal),
                "promo": rupiah_text(totals.promo),
                "discount": rupiah_text(totals.discount),
                "total": rupiah_text(totals.total),
                "platform_fee": rupiah_text(totals.platform_fee),
            },
        }
    )
    return Pricing(
        channel=channel,
        promo=promo,
        fee_percent=fee,
        lines=lines,
        totals=totals,
        needs_approval=needs_approval,
        payload_hash=digest,
    )


async def order_customer(
    session: AsyncSession, business_unit_id: uuid.UUID, customer_id: uuid.UUID
) -> KopiCustomer:
    """One of the unit's ACTIVE customers (400 ``customer_id`` ``unknown`` or ``archived``). Held until the
    order is written: nobody is erased in between."""
    customer = (
        await session.execute(
            select(KopiCustomer)
            .where(KopiCustomer.id == customer_id, KopiCustomer.business_unit_id == business_unit_id)
            .with_for_update(key_share=True, read=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if customer is None:
        raise _field("customer_id", "unknown")
    if customer.status != RecordStatus.ACTIVE.value:
        raise _field("customer_id", "archived")
    return customer


async def stored_input(session: AsyncSession, order: KopiOrder) -> OrderInput:
    """What a stored order holds, as the input it was made from."""
    lines = (
        (
            await session.execute(
                select(KopiOrderLine)
                .where(KopiOrderLine.order_id == order.id)
                .order_by(KopiOrderLine.line_no)
            )
        )
        .scalars()
        .all()
    )
    options = await _line_options(session, [line.id for line in lines])
    return OrderInput(
        channel_id=order.channel_id,
        customer_id=order.customer_id,
        lines=tuple(
            LineInput(line.product_id, line.quantity, tuple(o.option_id for o in options.get(line.id, [])))
            for line in lines
        ),
        discount=stored_discount(order),
        note=order.note,
    )


def stored_discount(order: KopiOrder) -> Discount:
    kind = cast(DiscountKind, order.discount_kind)  # the database allows only the three kinds
    return Discount(kind, order.discount_value if order.discount_value is not None else Decimal(0))


async def _line_options(
    session: AsyncSession, line_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, builtins.list[KopiOrderLineOption]]:
    if not line_ids:
        return {}
    rows = (
        (
            await session.execute(
                select(KopiOrderLineOption)
                .where(KopiOrderLineOption.line_id.in_(line_ids))
                .order_by(
                    KopiOrderLineOption.group_name, KopiOrderLineOption.option_code, KopiOrderLineOption.id
                )
            )
        )
        .scalars()
        .all()
    )
    grouped: dict[uuid.UUID, builtins.list[KopiOrderLineOption]] = {}
    for row in rows:
        grouped.setdefault(row.line_id, []).append(row)
    return grouped


# ---------------------------------------------------------------------- views
@dataclass(frozen=True)
class OptionLineView:
    option_id: uuid.UUID
    option_code: str | None
    option_name: str | None
    group_name: str | None
    add_on: Decimal | None


@dataclass(frozen=True)
class OrderLineView:
    id: uuid.UUID | None
    line_no: int
    product_id: uuid.UUID
    product_code: str | None
    product_name: str | None
    product_kind: str | None
    quantity: int
    options: tuple[OptionLineView, ...]
    unit_price: Decimal | None
    line_total: Decimal | None
    line_promo: Decimal | None
    line_discount: Decimal | None
    line_net: Decimal | None
    line_fee: Decimal | None
    hpp_unit: Decimal | None  # kopi.costs.read only
    hpp_total: Decimal | None


@dataclass(frozen=True)
class TotalsView:
    subtotal: Decimal
    promo_percent: int | None
    promo: Decimal
    discount: Decimal
    total: Decimal
    fee_percent: Decimal
    platform_fee: Decimal
    hpp_total: Decimal | None  # kopi.costs.read only


@dataclass(frozen=True)
class StockWarning:
    item_id: uuid.UUID
    item_code: str
    item_name: str
    base_unit: str
    after: Decimal


@dataclass(frozen=True)
class DecisionView:
    decision: str
    reason: str | None
    decided_by: uuid.UUID
    decided_at: datetime
    own_request: bool


@dataclass(frozen=True)
class OrderView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    number: str | None
    business_date: date
    status: str
    channel_id: uuid.UUID
    customer_id: uuid.UUID | None
    customer_name: str | None
    pay_later: bool
    discount: Discount
    note: str | None
    is_preview: bool
    pricing_error: str | None
    lines: tuple[OrderLineView, ...]
    totals: TotalsView | None
    needs_discount_approval: bool
    payload_hash: str | None
    stock_warnings: tuple[StockWarning, ...]
    discount_decision: DecisionView | None
    money: MoneyView
    payments: tuple[PaymentView, ...]
    created_by: uuid.UUID
    created_at: datetime
    confirmed_by: uuid.UUID | None
    confirmed_at: datetime | None
    fulfilled_at: datetime | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    cancel_stock: str | None
    updated_at: datetime
    version: int


@dataclass(frozen=True)
class OrderSummary:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    number: str | None
    business_date: date
    status: str
    channel_id: uuid.UUID
    customer_id: uuid.UUID | None
    total: Decimal | None  # confirmed orders only
    payment_status: str
    created_at: datetime
    version: int


async def _averages(session: AsyncSession, item_ids: builtins.list[uuid.UUID]) -> dict[uuid.UUID, Decimal]:
    if not item_ids:
        return {}
    rows = await session.execute(
        select(KopiStockBalance.item_id, KopiStockBalance.avg_cost).where(
            KopiStockBalance.item_id.in_(item_ids)
        )
    )
    return {row.item_id: row.avg_cost for row in rows}


async def _warnings(session: AsyncSession, pricing: Pricing) -> tuple[StockWarning, ...]:
    issues = pricing.issues()
    if not issues:
        return ()
    rows = (
        await session.execute(
            select(KopiItem, KopiStockBalance.on_hand)
            .join(KopiStockBalance, KopiStockBalance.item_id == KopiItem.id, isouter=True)
            .where(KopiItem.id.in_(issues))
            .order_by(KopiItem.code)
        )
    ).all()
    warnings = []
    for item, on_hand in rows:
        after = (on_hand or Decimal(0)) - issues[item.id]
        if after < 0:
            warnings.append(
                StockWarning(
                    item_id=item.id,
                    item_code=item.code,
                    item_name=item.name,
                    base_unit=item.base_unit,
                    after=after,
                )
            )
    return tuple(warnings)


async def _decision(session: AsyncSession, order: KopiOrder, digest: str | None) -> DecisionView | None:
    """For a draft, the decision on the order as it stands; afterwards, the last one taken before it moved
    on."""
    statement = select(KopiDiscountApproval).where(KopiDiscountApproval.order_id == order.id)
    if order.status in DRAFT_STATUSES:
        if digest is None:
            return None
        statement = statement.where(KopiDiscountApproval.payload_hash == digest)
    row = (
        await session.execute(statement.order_by(KopiDiscountApproval.decided_at.desc()).limit(1))
    ).scalar_one_or_none()
    if row is None:
        return None
    return DecisionView(
        decision=row.decision,
        reason=row.reason,
        decided_by=row.decided_by,
        decided_at=row.decided_at,
        own_request=row.own_request,
    )


async def order_view(
    session: AsyncSession, principal: Principal, order: KopiOrder, *, today: date | None = None
) -> OrderView:
    show_costs = principal.can_in_business_unit(Permission.KOPI_COSTS_READ, order.business_unit_id)
    customer_name = (
        (
            await session.execute(select(KopiCustomer.name).where(KopiCustomer.id == order.customer_id))
        ).scalar_one_or_none()
        if order.customer_id is not None
        else None
    )
    rows = (
        (
            await session.execute(
                select(KopiOrderLine)
                .where(KopiOrderLine.order_id == order.id)
                .order_by(KopiOrderLine.line_no)
            )
        )
        .scalars()
        .all()
    )
    options = await _line_options(session, [row.id for row in rows])
    preview = order.status in DRAFT_STATUSES
    pricing: Pricing | None = None
    pricing_error: str | None = None
    warnings: tuple[StockWarning, ...] = ()
    if preview:
        try:
            pricing = await price_order(
                session, order.business_unit_id, await stored_input(session, order), on=order.business_date
            )
        except AppError as exc:
            pricing_error = exc.code
        else:
            warnings = await _warnings(session, pricing)
    lines: builtins.list[OrderLineView] = []
    totals: TotalsView | None = None
    if pricing is not None:
        avg = (
            await _averages(session, list({i for line in pricing.lines for i in line.used}))
            if show_costs
            else {}
        )
        hpp_sum = Decimal(0)
        for row, line in zip(rows, pricing.lines, strict=True):
            hpp_unit = line.hpp_unit(avg) if show_costs else None
            hpp_total = hpp_unit * line.quantity if hpp_unit is not None else None
            hpp_sum += hpp_total or 0
            lines.append(
                OrderLineView(
                    id=row.id,
                    line_no=row.line_no,
                    product_id=line.product_id,
                    product_code=line.product_code,
                    product_name=line.product_name,
                    product_kind=line.product_kind,
                    quantity=line.quantity,
                    options=tuple(
                        OptionLineView(o.option_id, o.code, o.name, o.group_name, o.add_on)
                        for o in line.options
                    ),
                    unit_price=line.unit_price,
                    line_total=line.totals.line_total,
                    line_promo=line.totals.promo,
                    line_discount=line.totals.discount,
                    line_net=line.totals.net,
                    line_fee=line.totals.platform_fee,
                    hpp_unit=hpp_unit,
                    hpp_total=hpp_total,
                )
            )
        totals = TotalsView(
            subtotal=pricing.totals.subtotal,
            promo_percent=None if pricing.promo is None else int(pricing.promo.promo_percent),
            promo=pricing.totals.promo,
            discount=pricing.totals.discount,
            total=pricing.totals.total,
            fee_percent=pricing.fee_percent,
            platform_fee=pricing.totals.platform_fee,
            hpp_total=hpp_sum if show_costs else None,
        )
    else:
        products = {
            p.id: p
            for p in (
                await session.execute(
                    select(KopiProduct).where(KopiProduct.id.in_([r.product_id for r in rows]))
                )
            ).scalars()
        }
        for row in rows:
            snapshot = row.product_code is not None
            product = products.get(row.product_id)
            lines.append(
                OrderLineView(
                    id=row.id,
                    line_no=row.line_no,
                    product_id=row.product_id,
                    product_code=row.product_code if snapshot else (product.code if product else None),
                    product_name=row.product_name if snapshot else (product.name if product else None),
                    product_kind=row.product_kind if snapshot else (product.kind if product else None),
                    quantity=row.quantity,
                    options=tuple(
                        OptionLineView(o.option_id, o.option_code, o.option_name, o.group_name, o.add_on)
                        for o in options.get(row.id, [])
                    ),
                    unit_price=row.unit_price,
                    line_total=row.line_total,
                    line_promo=row.line_promo,
                    line_discount=row.line_discount,
                    line_net=row.line_net,
                    line_fee=row.line_fee,
                    hpp_unit=row.hpp_unit if show_costs else None,
                    hpp_total=row.hpp_total if show_costs else None,
                )
            )
        if order.total is not None and order.subtotal is not None and order.fee_percent is not None:
            totals = TotalsView(
                subtotal=order.subtotal,
                promo_percent=order.promo_percent,
                promo=order.promo_amount or Decimal(0),
                discount=order.discount_amount or Decimal(0),
                total=order.total,
                fee_percent=order.fee_percent,
                platform_fee=order.platform_fee or Decimal(0),
                hpp_total=order.hpp_total if show_costs else None,
            )
    digest = pricing.payload_hash if pricing is not None else None
    return OrderView(
        id=order.id,
        business_unit_id=order.business_unit_id,
        number=order.number,
        business_date=order.business_date,
        status=order.status,
        channel_id=order.channel_id,
        customer_id=order.customer_id,
        customer_name=customer_name,
        pay_later=order.pay_later,
        discount=stored_discount(order),
        note=order.note,
        is_preview=preview,
        pricing_error=pricing_error,
        lines=tuple(lines),
        totals=totals,
        needs_discount_approval=pricing.needs_approval if pricing is not None else False,
        payload_hash=digest,
        stock_warnings=warnings,
        discount_decision=await _decision(session, order, digest),
        money=money_view(await money_of(session, order.id), order.status),
        payments=await order_payments(session, order.id),
        created_by=order.created_by,
        created_at=order.created_at,
        confirmed_by=order.confirmed_by,
        confirmed_at=order.confirmed_at,
        fulfilled_at=order.fulfilled_at,
        cancelled_at=order.cancelled_at,
        cancel_reason=order.cancel_reason,
        cancel_stock=order.cancel_stock,
        updated_at=order.updated_at,
        version=order.version,
    )


# ---------------------------------------------------------------------- service
def record_transition(
    session: AsyncSession,
    principal: Principal,
    order: KopiOrder,
    before: OrderStatus | None,
    after: OrderStatus,
    now: datetime,
    *,
    reason: str | None = None,
) -> None:
    """Appends one row to the order's status history (``kopi_order_transitions`` takes no update)."""
    session.add(
        KopiOrderTransition(
            id=uuid.uuid4(),
            business_unit_id=order.business_unit_id,
            order_id=order.id,
            from_status=None if before is None else before.value,
            to_status=after.value,
            actor_id=principal.user_id,
            reason=reason,
            created_at=now,
        )
    )


class OrderService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def create(
        self, uow: UnitOfWork, principal: Principal, business_unit_id: uuid.UUID, data: OrderInput
    ) -> OrderView:
        await self._authorizer.units_for(
            principal, Permission.KOPI_ORDERS_MANAGE, business_unit_id, action="kopi.order.create"
        )
        session = uow.session
        await require_kopi_unit(session, business_unit_id)
        note = clean_note(data.note)
        today = await current_business_date(session, business_unit_id, self._clock)
        await ensure_open(uow, principal, business_unit_id, today, action="kopi.order.create")
        pricing = await price_order(session, business_unit_id, data, on=today)
        status = OrderStatus.MENUNGGU_DISKON if pricing.needs_approval else OrderStatus.DRAFT
        now = self._clock.now()
        order = KopiOrder(
            id=uuid.uuid4(),
            business_unit_id=business_unit_id,
            business_date=today,
            channel_id=pricing.channel.id,
            customer_id=data.customer_id,
            pay_later=False,
            status=status.value,
            discount_kind=data.discount.kind,
            discount_value=None if data.discount.kind == "NONE" else data.discount.value,
            note=note,
            currency_code=CURRENCY,
            created_by=principal.user_id,
            created_at=now,
            updated_at=now,
            version=1,
        )
        session.add(order)
        await session.flush()
        await self._write_lines(session, order, pricing)
        self._transition(session, principal, order, None, status, now)
        await session.flush()
        uow.record(self._event(principal, order, "kopi.order.created", {"status": status.value}))
        return await order_view(session, principal, order)

    async def update(
        self,
        uow: UnitOfWork,
        principal: Principal,
        order_id: uuid.UUID,
        data: OrderInput,
        *,
        expected_version: int,
    ) -> OrderView:
        session = uow.session
        order = await self._changeable(session, principal, order_id, "kopi.order.update")
        await self._open(uow, principal, order, "kopi.order.update")
        if order.status not in DRAFT_STATUSES:
            raise invalid_transition()
        if order.version != expected_version:
            raise Conflict(
                "The order was changed by someone else. Reload it and try again.", code="STALE_ORDER"
            )
        note = clean_note(data.note)
        pricing = await price_order(session, order.business_unit_id, data, on=order.business_date)
        line_ids = select(KopiOrderLine.id).where(KopiOrderLine.order_id == order.id)
        await session.execute(delete(KopiOrderLineOption).where(KopiOrderLineOption.line_id.in_(line_ids)))
        await session.execute(delete(KopiOrderLine).where(KopiOrderLine.order_id == order.id))
        await self._write_lines(session, order, pricing)
        now = self._clock.now()
        before = OrderStatus(order.status)
        status = OrderStatus.MENUNGGU_DISKON if pricing.needs_approval else OrderStatus.DRAFT
        order.channel_id = pricing.channel.id
        order.customer_id = data.customer_id
        order.discount_kind = data.discount.kind
        order.discount_value = None if data.discount.kind == "NONE" else data.discount.value
        order.note = note
        order.status = status.value
        order.updated_at = now
        order.version += 1
        await session.flush()
        if status is not before:
            self._transition(session, principal, order, before, status, now)
            await session.flush()
        uow.record(self._event(principal, order, "kopi.order.updated", {"status": status.value}))
        return await order_view(session, principal, order)

    async def confirm(
        self,
        uow: UnitOfWork,
        principal: Principal,
        order_id: uuid.UUID,
        *,
        expected_total: Decimal,
        idempotency_key: str,
    ) -> OrderView:
        check_idempotency_key(idempotency_key)
        session = uow.session
        order = await self._changeable(session, principal, order_id, "kopi.order.confirm")
        fingerprint = payload_hash({"order_id": str(order.id), "expected_total": rupiah_text(expected_total)})
        if order.confirm_idempotency_key == idempotency_key:
            if order.confirm_fingerprint != fingerprint:
                raise key_reused()
            return await order_view(session, principal, order)
        await self._open(uow, principal, order, "kopi.order.confirm")
        if order.status not in DRAFT_STATUSES:
            raise invalid_transition()
        today = await current_business_date(session, order.business_unit_id, self._clock)
        if order.business_date != today:
            raise Conflict(
                "The order's business day has passed. Cancel it and take the order again.",
                code="ORDER_DAY_PASSED",
            )
        pricing = await price_order(
            session, order.business_unit_id, await stored_input(session, order), on=today
        )
        if pricing.needs_approval and not await _approved(session, order, pricing.payload_hash):
            raise Conflict("The discount waits for the Owner's approval.", code="DISCOUNT_ABOVE_POLICY")
        if pricing.totals.total != expected_total:
            raise Conflict(
                "The order's total has changed. Check it with the customer and confirm again.",
                code="ORDER_TOTAL_CHANGED",
                details={"total": [rupiah_text(pricing.totals.total)]},
            )

        issues = pricing.issues()
        locked = await inventory.balances(session, issues, lock=True)
        avg = {item_id: balance.avg_cost for item_id, balance in locked.items()}
        number = await next_order_number(session, order.business_unit_id, order.business_date)
        now = self._clock.now()
        rows = (
            (
                await session.execute(
                    select(KopiOrderLine)
                    .where(KopiOrderLine.order_id == order.id)
                    .order_by(KopiOrderLine.line_no)
                )
            )
            .scalars()
            .all()
        )
        options = await _line_options(session, [row.id for row in rows])
        hpp_total = Decimal(0)
        for row, line in zip(rows, pricing.lines, strict=True):
            hpp_unit = line.hpp_unit(avg)
            hpp_total += hpp_unit * line.quantity
            row.product_code = line.product_code
            row.product_name = line.product_name
            row.product_kind = line.product_kind
            row.price_id = line.price_id
            row.unit_price = line.unit_price
            row.line_total = line.totals.line_total
            row.line_promo = line.totals.promo
            row.line_discount = line.totals.discount
            row.line_net = line.totals.net
            row.line_fee = line.totals.platform_fee
            row.recipe_id = line.recipe_id
            row.hpp_unit = hpp_unit
            row.hpp_total = hpp_unit * line.quantity
            priced = {option.option_id: option for option in line.options}
            for stored in options.get(row.id, []):
                option = priced[stored.option_id]
                stored.option_code = option.code
                stored.option_name = option.name
                stored.group_name = option.group_name
                stored.add_on = option.add_on
        await session.flush()  # the lines are priced while their order is still a draft

        before = OrderStatus(order.status)
        totals = pricing.totals
        order.number = number
        order.subtotal = totals.subtotal
        order.promo_id = pricing.promo.id if pricing.promo is not None else None
        order.promo_percent = int(pricing.promo.promo_percent) if pricing.promo is not None else None
        order.promo_amount = totals.promo
        order.discount_amount = totals.discount
        order.total = totals.total
        order.fee_percent = pricing.fee_percent
        order.platform_fee = totals.platform_fee
        order.hpp_total = hpp_total
        order.confirm_idempotency_key = idempotency_key
        order.confirm_fingerprint = fingerprint
        order.confirmed_by = principal.user_id
        order.confirmed_at = now
        order.status = OrderStatus.DIKONFIRMASI.value
        order.updated_at = now
        order.version += 1
        await session.flush()

        moves = [
            inventory.MovementInput(
                item_id=item_id,
                kind=(
                    inventory.MovementKind.PENJUALAN_STOK
                    if item_id in _stock_items(pricing)
                    else inventory.MovementKind.PEMAKAIAN_PESANAN
                ),
                quantity=-quantity,
            )
            for item_id, quantity in sorted(issues.items(), key=lambda pair: str(pair[0]))
            if quantity != 0
        ]
        await inventory.post(
            session,
            unit_id=order.business_unit_id,
            business_date=order.business_date,
            source_type=inventory.SourceType.ORDER,
            source_id=order.id,
            recorded_by=principal.user_id,
            moves=moves,
            now=now,
        )
        self._transition(session, principal, order, before, OrderStatus.DIKONFIRMASI, now)
        await session.flush()
        uow.record(
            self._event(
                principal,
                order,
                "kopi.order.confirmed",
                {
                    "number": number,
                    "total": rupiah_text(totals.total),
                    "platform_fee": rupiah_text(totals.platform_fee),
                    "hpp_total": value_text(hpp_total),
                },
            )
        )
        return await order_view(session, principal, order)

    async def fulfil(
        self,
        uow: UnitOfWork,
        principal: Principal,
        order_id: uuid.UUID,
        *,
        pay_later: bool = False,
        customer_id: uuid.UUID | None = None,
    ) -> OrderView:
        session = uow.session
        order = await self._changeable(session, principal, order_id, "kopi.order.fulfil")
        await self._open(uow, principal, order, "kopi.order.fulfil")
        if order.status != OrderStatus.DIKONFIRMASI:
            raise invalid_transition()
        channel = (
            await session.execute(select(KopiChannel).where(KopiChannel.id == order.channel_id))
        ).scalar_one()
        if pay_later and channel.kind != ChannelKind.LANGSUNG:
            raise _field("pay_later", "not_for_marketplace")
        if customer_id is not None:
            await order_customer(session, order.business_unit_id, customer_id)
        customer = customer_id if customer_id is not None else order.customer_id
        if channel.kind == ChannelKind.LANGSUNG and not pay_later:
            money = await money_of(session, order.id)
            if order.total is None or money.received < order.total:
                raise Conflict(
                    "The order is not paid yet.",
                    code="UNPAID_ORDER",
                    details={"remaining": [rupiah_text(money.remaining or Decimal(0))]},
                )
        if pay_later and customer is None:
            raise ValidationFailed("A pay-later order names its customer.", code="PAY_LATER_NEEDS_CUSTOMER")
        now = self._clock.now()
        order.customer_id = customer
        order.pay_later = pay_later
        order.status = OrderStatus.SELESAI.value
        order.fulfilled_by = principal.user_id
        order.fulfilled_at = now
        order.updated_at = now
        order.version += 1
        await session.flush()
        self._transition(session, principal, order, OrderStatus.DIKONFIRMASI, OrderStatus.SELESAI, now)
        await session.flush()
        uow.record(
            self._event(
                principal, order, "kopi.order.fulfilled", {"number": order.number, "pay_later": pay_later}
            )
        )
        return await order_view(session, principal, order)

    async def cancel(
        self,
        uow: UnitOfWork,
        principal: Principal,
        order_id: uuid.UUID,
        *,
        reason: str,
        stock: CancelStock | None = None,
    ) -> OrderView:
        session = uow.session
        order = await self._changeable(session, principal, order_id, "kopi.order.cancel")
        await self._open(uow, principal, order, "kopi.order.cancel")
        before = OrderStatus(order.status)
        if before not in DRAFT_STATUSES and before is not OrderStatus.DIKONFIRMASI:
            raise invalid_transition()
        cleaned = clean_reason(reason)
        if before in DRAFT_STATUSES and stock is not None:
            raise _field("stock", "not_for_draft")
        if before is OrderStatus.DIKONFIRMASI and stock is None:
            raise _field("stock", "required")
        if (await money_of(session, order.id)).received > 0:
            raise Conflict(
                "Reverse the payments of the order before cancelling it.", code="ORDER_HAS_PAYMENTS"
            )
        now = self._clock.now()
        if stock is CancelStock.BELUM_DIBUAT:
            taken = (
                (
                    await session.execute(
                        select(KopiStockMovement)
                        .where(
                            KopiStockMovement.source_type == inventory.SourceType.ORDER.value,
                            KopiStockMovement.source_id == order.id,
                        )
                        .order_by(KopiStockMovement.seq)
                    )
                )
                .scalars()
                .all()
            )
            today = await current_business_date(session, order.business_unit_id, self._clock)
            if today != order.business_date:  # the reversal movements are dated today
                await ensure_open(uow, principal, order.business_unit_id, today, action="kopi.order.cancel")
            await inventory.post(
                session,
                unit_id=order.business_unit_id,
                business_date=today,
                source_type=inventory.SourceType.ORDER_CANCEL,
                source_id=order.id,
                recorded_by=principal.user_id,
                moves=[
                    inventory.MovementInput(
                        item_id=movement.item_id,
                        kind=inventory.MovementKind.PEMBALIKAN,
                        quantity=-movement.quantity,
                        unit_cost=movement.unit_cost,
                    )
                    for movement in taken
                ],
                now=now,
            )
        order.status = OrderStatus.DIBATALKAN.value
        order.cancelled_by = principal.user_id
        order.cancelled_at = now
        order.cancel_reason = cleaned
        order.cancel_stock = None if stock is None else stock.value
        order.updated_at = now
        order.version += 1
        await session.flush()
        self._transition(session, principal, order, before, OrderStatus.DIBATALKAN, now, reason=cleaned)
        await session.flush()
        uow.record(
            self._event(
                principal,
                order,
                "kopi.order.cancelled",
                {
                    "number": order.number,
                    "from_status": before.value,
                    "stock": None if stock is None else stock.value,
                },
            )
        )
        return await order_view(session, principal, order)

    async def get(self, uow: UnitOfWork, principal: Principal, order_id: uuid.UUID) -> OrderView:
        order = await visible(
            uow.session,
            principal,
            KopiOrder,
            order_id,
            Permission.KOPI_ORDERS_READ,
            authorizer=self._authorizer,
            action="kopi.order.read",
        )
        return await order_view(uow.session, principal, order)

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        business_date: date | None = None,
        status: OrderStatus | None = None,
    ) -> builtins.list[OrderSummary]:
        units = await self._authorizer.units_for(
            principal, Permission.KOPI_ORDERS_READ, business_unit_id, action="kopi.order.list"
        )
        session = uow.session
        summaries: builtins.list[OrderSummary] = []
        for unit in sorted(units, key=str):
            day = business_date or await current_business_date(session, unit, self._clock)
            statement = select(KopiOrder).where(
                KopiOrder.business_unit_id == unit, KopiOrder.business_date == day
            )
            if status is not None:
                statement = statement.where(KopiOrder.status == status.value)
            orders = (
                (await session.execute(statement.order_by(KopiOrder.created_at.desc(), KopiOrder.id)))
                .scalars()
                .all()
            )
            money = await order_money(session, [order.id for order in orders])
            for order in orders:
                summaries.append(
                    OrderSummary(
                        id=order.id,
                        business_unit_id=order.business_unit_id,
                        number=order.number,
                        business_date=order.business_date,
                        status=order.status,
                        channel_id=order.channel_id,
                        customer_id=order.customer_id,
                        total=order.total,
                        payment_status=money[order.id].status.value,
                        created_at=order.created_at,
                        version=order.version,
                    )
                )
        return summaries

    # ------------------------------------------------------------------ helpers
    @staticmethod
    async def _open(uow: UnitOfWork, principal: Principal, order: KopiOrder, action: str) -> None:
        """The order's business day takes no change once it is closed (409 ``DAY_CLOSED``)."""
        await ensure_open(uow, principal, order.business_unit_id, order.business_date, action=action)

    async def _changeable(
        self, session: AsyncSession, principal: Principal, order_id: uuid.UUID, action: str
    ) -> KopiOrder:
        return await changeable(
            session,
            principal,
            KopiOrder,
            order_id,
            Permission.KOPI_ORDERS_MANAGE,
            read=Permission.KOPI_ORDERS_READ,
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )

    @staticmethod
    async def _write_lines(session: AsyncSession, order: KopiOrder, pricing: Pricing) -> None:
        for number, line in enumerate(pricing.lines, start=1):
            row = KopiOrderLine(
                id=uuid.uuid4(),
                business_unit_id=order.business_unit_id,
                order_id=order.id,
                line_no=number,
                product_id=line.product_id,
                quantity=line.quantity,
                option_key=",".join(sorted(str(option_id) for option_id in line.option_ids)),
            )
            session.add(row)
            await session.flush()
            for option in line.options:
                session.add(
                    KopiOrderLineOption(
                        id=uuid.uuid4(),
                        business_unit_id=order.business_unit_id,
                        line_id=row.id,
                        option_id=option.option_id,
                    )
                )
        await session.flush()

    @staticmethod
    def _transition(
        session: AsyncSession,
        principal: Principal,
        order: KopiOrder,
        before: OrderStatus | None,
        after: OrderStatus,
        now: datetime,
        *,
        reason: str | None = None,
    ) -> None:
        record_transition(session, principal, order, before, after, now, reason=reason)

    @staticmethod
    def _event(
        principal: Principal, order: KopiOrder, action: str, metadata: dict[str, object]
    ) -> AuditEvent:
        return event(
            principal,
            action=action,
            resource_type=RESOURCE_TYPE,
            resource_id=order.id,
            business_unit_id=order.business_unit_id,
            metadata={"order_id": str(order.id), **metadata},
        )


def _stock_items(pricing: Pricing) -> set[uuid.UUID]:
    return {
        item_id for line in pricing.lines if line.product_kind == ProductKind.STOK for item_id in line.used
    }


async def _approved(session: AsyncSession, order: KopiOrder, digest: str) -> bool:
    return (
        await session.execute(
            select(KopiDiscountApproval.id).where(
                KopiDiscountApproval.order_id == order.id,
                KopiDiscountApproval.payload_hash == digest,
                KopiDiscountApproval.decision == "APPROVED",
            )
        )
    ).first() is not None
