"""KOPI BUKA TUTUP menu and orders (docs/phase-5/DESIGN.md sections 5.3, 6, 7 and 11).

The menu needs ``kopi.orders.manage`` or ``kopi.catalog.read``; reading orders ``kopi.orders.read``; taking,
changing, confirming, finishing and cancelling them ``kopi.orders.manage``; deciding a discount above the
policy ``kopi.discounts.approve`` with step-up. A draft is priced again on every read (``is_preview``); a
confirmed order shows the snapshot taken when it was confirmed. HPP is shown only with ``kopi.costs.read``.
Confirming takes an ``Idempotency-Key``: the same key with the same total returns the confirmed order again.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Header

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.kopi_schemas import (
    DiscountDecisionIn,
    DiscountDecisionOut,
    DiscountOut,
    KopiPaymentOut,
    MenuGroupOut,
    MenuOptionOut,
    MenuOut,
    MenuProductOut,
    OrderCancelIn,
    OrderConfirmIn,
    OrderContentIn,
    OrderCreate,
    OrderFulfilIn,
    OrderLineOut,
    OrderListOut,
    OrderMoneyOut,
    OrderOptionOut,
    OrderOut,
    OrderStatusName,
    OrderSummaryOut,
    OrderTotalsOut,
    OrderUpdate,
    StockWarningOut,
)
from app.domains.clients.pricing import rupiah_text
from app.domains.kopi.discounts import Decision
from app.domains.kopi.menu import MenuView
from app.domains.kopi.money import MoneyView, PaymentView
from app.domains.kopi.order_status import OrderStatus
from app.domains.kopi.orders import CancelStock, LineInput, OrderInput, OrderView, discount_input
from app.domains.kopi.quantities import percent_text, quantity_text, value_text

router = APIRouter(prefix="/kopi", tags=["kopi"])

IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]


def _money(value: Decimal | None) -> str | None:
    return None if value is None else rupiah_text(value)


def _value(value: Decimal | None) -> str | None:
    return None if value is None else value_text(value)


def menu_out(menu: MenuView) -> MenuOut:
    return MenuOut(
        business_unit_id=menu.business_unit_id,
        channel_id=menu.channel_id,
        products=[
            MenuProductOut(
                id=product.id,
                code=product.code,
                name=product.name,
                kind=product.kind,
                unit_price=_money(product.unit_price),
                sellable=product.sellable,
                on_hand=None if product.on_hand is None else quantity_text(product.on_hand),
                groups=[
                    MenuGroupOut(
                        code=group.code,
                        name=group.name,
                        rule=group.rule,
                        max_select=group.max_select,
                        options=[
                            MenuOptionOut(
                                id=option.id,
                                code=option.code,
                                name=option.name,
                                is_default=option.is_default,
                                add_on=_money(option.add_on),
                            )
                            for option in group.options
                        ],
                    )
                    for group in product.groups
                ],
            )
            for product in menu.products
        ],
    )


def money_out(money: MoneyView) -> OrderMoneyOut:
    return OrderMoneyOut(
        received=rupiah_text(money.received),
        refunded=rupiah_text(money.refunded),
        remaining=_money(money.remaining),
        refundable=rupiah_text(money.refundable),
        status=money.status.value,
    )


def payment_out(payment: PaymentView) -> KopiPaymentOut:
    return KopiPaymentOut(
        id=payment.id,
        order_id=payment.order_id,
        business_date=payment.business_date,
        method=payment.method,
        amount=rupiah_text(payment.amount),
        reference=payment.reference,
        status=payment.status,
        recorded_by=payment.recorded_by,
        recorded_at=payment.recorded_at,
        reversed_by=payment.reversed_by,
        reversed_at=payment.reversed_at,
        reverse_reason=payment.reverse_reason,
    )


def order_out(order: OrderView) -> OrderOut:
    totals = order.totals
    decision = order.discount_decision
    return OrderOut(
        id=order.id,
        business_unit_id=order.business_unit_id,
        number=order.number,
        business_date=order.business_date,
        status=order.status,
        channel_id=order.channel_id,
        customer_id=order.customer_id,
        customer_name=order.customer_name,
        pay_later=order.pay_later,
        discount=DiscountOut(kind=order.discount.kind, value=rupiah_text(order.discount.value)),
        note=order.note,
        is_preview=order.is_preview,
        pricing_error=order.pricing_error,
        lines=[
            OrderLineOut(
                id=line.id,
                line_no=line.line_no,
                product_id=line.product_id,
                product_code=line.product_code,
                product_name=line.product_name,
                product_kind=line.product_kind,
                quantity=line.quantity,
                options=[
                    OrderOptionOut(
                        option_id=option.option_id,
                        option_code=option.option_code,
                        option_name=option.option_name,
                        group_name=option.group_name,
                        add_on=_money(option.add_on),
                    )
                    for option in line.options
                ],
                unit_price=_money(line.unit_price),
                line_total=_money(line.line_total),
                line_promo=_money(line.line_promo),
                line_discount=_money(line.line_discount),
                line_net=_money(line.line_net),
                line_fee=_money(line.line_fee),
                hpp_unit=_value(line.hpp_unit),
                hpp_total=_value(line.hpp_total),
            )
            for line in order.lines
        ],
        totals=(
            None
            if totals is None
            else OrderTotalsOut(
                subtotal=rupiah_text(totals.subtotal),
                promo_percent=totals.promo_percent,
                promo=rupiah_text(totals.promo),
                discount=rupiah_text(totals.discount),
                total=rupiah_text(totals.total),
                fee_percent=percent_text(totals.fee_percent),
                platform_fee=rupiah_text(totals.platform_fee),
                hpp_total=_value(totals.hpp_total),
            )
        ),
        needs_discount_approval=order.needs_discount_approval,
        payload_hash=order.payload_hash,
        stock_warnings=[
            StockWarningOut(
                item_id=warning.item_id,
                item_code=warning.item_code,
                item_name=warning.item_name,
                base_unit=warning.base_unit,
                after=quantity_text(warning.after),
            )
            for warning in order.stock_warnings
        ],
        discount_decision=(
            None
            if decision is None
            else DiscountDecisionOut(
                decision=decision.decision,
                reason=decision.reason,
                decided_by=decision.decided_by,
                decided_at=decision.decided_at,
                own_request=decision.own_request,
            )
        ),
        money=money_out(order.money),
        payments=[payment_out(payment) for payment in order.payments],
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


def _order_input(body: OrderContentIn) -> OrderInput:
    return OrderInput(
        channel_id=body.channel_id,
        customer_id=body.customer_id,
        lines=tuple(LineInput(line.product_id, line.quantity, tuple(line.option_ids)) for line in body.lines),
        discount=discount_input(body.discount.kind, body.discount.value),
        note=body.note,
    )


@router.get("/menu", response_model=MenuOut)
async def read_menu(
    business_unit_id: uuid.UUID,
    channel_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> MenuOut:
    """The products to sell on a channel now, with their options and prices."""
    menu = await services.kopi_menu.menu(
        uow, principal, business_unit_id=business_unit_id, channel_id=channel_id
    )
    return menu_out(menu)


@router.get("/orders", response_model=OrderListOut)
async def list_orders(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    business_date: date | None = None,
    status: OrderStatusName | None = None,
) -> OrderListOut:
    """The orders of a business day (today's by default), newest first."""
    orders = await services.kopi_orders.list(
        uow,
        principal,
        business_unit_id=business_unit_id,
        business_date=business_date,
        status=None if status is None else OrderStatus(status),
    )
    return OrderListOut(
        items=[
            OrderSummaryOut(
                id=order.id,
                business_unit_id=order.business_unit_id,
                number=order.number,
                business_date=order.business_date,
                status=order.status,
                channel_id=order.channel_id,
                customer_id=order.customer_id,
                total=_money(order.total),
                payment_status=order.payment_status,
                created_at=order.created_at,
                version=order.version,
            )
            for order in orders
        ]
    )


@router.post("/orders", status_code=201, response_model=OrderOut)
async def create_order(
    body: OrderCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> OrderOut:
    """Take an order as a draft; a discount above the policy makes it wait for the Owner."""
    order = await services.kopi_orders.create(uow, principal, body.business_unit_id, _order_input(body))
    await uow.commit()
    return order_out(order)


@router.get("/orders/{order_id}", response_model=OrderOut)
async def read_order(
    order_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> OrderOut:
    return order_out(await services.kopi_orders.get(uow, principal, order_id))


@router.put("/orders/{order_id}", response_model=OrderOut)
async def update_order(
    order_id: uuid.UUID, body: OrderUpdate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> OrderOut:
    """Replace what a draft holds; a decided discount lapses with any change."""
    order = await services.kopi_orders.update(
        uow, principal, order_id, _order_input(body), expected_version=body.expected_version
    )
    await uow.commit()
    return order_out(order)


@router.post("/orders/{order_id}/confirm", response_model=OrderOut)
async def confirm_order(
    order_id: uuid.UUID,
    body: OrderConfirmIn,
    idempotency_key: IdempotencyKey,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> OrderOut:
    """Confirm a draft at the total the cashier showed: number it, take its stock and keep its prices."""
    order = await services.kopi_orders.confirm(
        uow, principal, order_id, expected_total=Decimal(body.expected_total), idempotency_key=idempotency_key
    )
    await uow.commit()
    return order_out(order)


@router.post("/orders/{order_id}/fulfil", response_model=OrderOut)
async def fulfil_order(
    order_id: uuid.UUID, body: OrderFulfilIn, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> OrderOut:
    """Finish a confirmed order: paid, paid later by a named customer, or sold on a marketplace."""
    order = await services.kopi_orders.fulfil(
        uow, principal, order_id, pay_later=body.pay_later, customer_id=body.customer_id
    )
    await uow.commit()
    return order_out(order)


@router.post("/orders/{order_id}/cancel", response_model=OrderOut)
async def cancel_order(
    order_id: uuid.UUID, body: OrderCancelIn, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> OrderOut:
    """Cancel a draft, or a confirmed order with its stock back (not made yet) or not (already made)."""
    order = await services.kopi_orders.cancel(
        uow,
        principal,
        order_id,
        reason=body.reason,
        stock=None if body.stock is None else CancelStock(body.stock),
    )
    await uow.commit()
    return order_out(order)


@router.post("/orders/{order_id}/discount-approval", response_model=OrderOut)
async def decide_discount(
    order_id: uuid.UUID, body: DiscountDecisionIn, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> OrderOut:
    """Approve or reject a discount above the policy on the order as its payload_hash describes it."""
    order = await services.kopi_discounts.decide(
        uow,
        principal,
        order_id,
        decision=Decision(body.decision),
        payload_hash=body.payload_hash,
        reason=body.reason,
    )
    await uow.commit()
    return order_out(order)
