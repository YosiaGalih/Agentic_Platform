"""The money of kopi orders (docs/phase-5/DESIGN.md sections 5.3 to 5.5; IMPLEMENTATION_PLAN.md Task 10).

Derived in SQL, never stored: *received* is the sum of an order's ``TERCATAT`` payments, *refunded* the sum of
its ``COMPLETED`` refunds, *reserved* the sum of its ``REQUESTED``, ``APPROVED`` and ``COMPLETED`` refunds
(the part of the money received that no new refund and no payment reversal may take). The payment status:

* ``BELUM_BAYAR``: nothing refunded and less received than the total (a draft has no total yet);
* ``LUNAS``: nothing refunded and at least the total received;
* ``REFUND_SEBAGIAN``: something refunded, less than was received;
* ``REFUND_PENUH``: everything received was refunded.

Callers that change money (payments, refunds, cancellation) hold the order's row lock first, so the figures
they read here stay true until they commit. The views of an order's money and payments live here too, so the
order view and the payment service share them without importing each other.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import bindparam, select, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFound
from app.domains.kopi.order_status import OrderStatus
from app.infrastructure.models import KopiPayment

PAYABLE = frozenset({OrderStatus.DIKONFIRMASI, OrderStatus.SELESAI})


class PaymentStatus(StrEnum):
    BELUM_BAYAR = "BELUM_BAYAR"
    LUNAS = "LUNAS"
    REFUND_SEBAGIAN = "REFUND_SEBAGIAN"
    REFUND_PENUH = "REFUND_PENUH"


_ORDER_MONEY = text(
    """
    WITH paid AS (
        SELECT order_id, sum(amount) AS received
        FROM app.kopi_payments
        WHERE order_id = ANY(:order_ids) AND status = 'TERCATAT'
        GROUP BY order_id
    ), refunds AS (
        SELECT order_id,
               sum(amount) FILTER (WHERE status = 'COMPLETED') AS refunded,
               sum(amount) FILTER (WHERE status IN ('REQUESTED', 'APPROVED', 'COMPLETED')) AS reserved
        FROM app.kopi_refunds
        WHERE order_id = ANY(:order_ids)
        GROUP BY order_id
    ), figures AS (
        SELECT o.id, o.total,
               coalesce(p.received, 0) AS received,
               coalesce(r.refunded, 0) AS refunded,
               coalesce(r.reserved, 0) AS reserved
        FROM app.kopi_orders o
        LEFT JOIN paid p ON p.order_id = o.id
        LEFT JOIN refunds r ON r.order_id = o.id
        WHERE o.id = ANY(:order_ids)
    )
    SELECT id, total, received, refunded, reserved,
           CASE
               WHEN refunded > 0 AND refunded >= received THEN 'REFUND_PENUH'
               WHEN refunded > 0 THEN 'REFUND_SEBAGIAN'
               WHEN total IS NOT NULL AND received >= total THEN 'LUNAS'
               ELSE 'BELUM_BAYAR'
           END AS status
    FROM figures
    """
).bindparams(bindparam("order_ids", type_=ARRAY(UUID(as_uuid=True))))


@dataclass(frozen=True, slots=True)
class OrderMoney:
    total: Decimal | None
    received: Decimal
    refunded: Decimal
    reserved: Decimal
    status: PaymentStatus

    @property
    def remaining(self) -> Decimal | None:
        """What is still to be paid; ``None`` while the order has no total."""
        return None if self.total is None else max(self.total - self.received, Decimal(0))

    @property
    def refundable(self) -> Decimal:
        """What a new refund may still take."""
        return self.received - self.reserved


async def order_money(session: AsyncSession, order_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, OrderMoney]:
    """The money of every visible order among ``order_ids``, in one statement."""
    if not order_ids:
        return {}
    rows = await session.execute(_ORDER_MONEY, {"order_ids": list(order_ids)})
    return {
        row.id: OrderMoney(
            total=None if row.total is None else Decimal(row.total),
            received=Decimal(row.received),
            refunded=Decimal(row.refunded),
            reserved=Decimal(row.reserved),
            status=PaymentStatus(row.status),
        )
        for row in rows
    }


async def money_of(session: AsyncSession, order_id: uuid.UUID) -> OrderMoney:
    money = (await order_money(session, [order_id])).get(order_id)
    if money is None:
        raise NotFound()
    return money


# ---------------------------------------------------------------------- views
@dataclass(frozen=True)
class MoneyView:
    received: Decimal
    refunded: Decimal
    remaining: Decimal | None  # confirmed and finished orders only
    refundable: Decimal
    status: PaymentStatus


def money_view(money: OrderMoney, order_status: str) -> MoneyView:
    return MoneyView(
        received=money.received,
        refunded=money.refunded,
        remaining=money.remaining if OrderStatus(order_status) in PAYABLE else None,
        refundable=money.refundable,
        status=money.status,
    )


@dataclass(frozen=True)
class PaymentView:
    id: uuid.UUID
    order_id: uuid.UUID
    business_date: date
    method: str
    amount: Decimal
    reference: str | None
    status: str
    recorded_by: uuid.UUID
    recorded_at: datetime
    reversed_by: uuid.UUID | None
    reversed_at: datetime | None
    reverse_reason: str | None


def payment_view(row: KopiPayment) -> PaymentView:
    return PaymentView(
        id=row.id,
        order_id=row.order_id,
        business_date=row.business_date,
        method=row.method,
        amount=row.amount,
        reference=row.reference,
        status=row.status,
        recorded_by=row.recorded_by,
        recorded_at=row.recorded_at,
        reversed_by=row.reversed_by,
        reversed_at=row.reversed_at,
        reverse_reason=row.reverse_reason,
    )


async def order_payments(session: AsyncSession, order_id: uuid.UUID) -> tuple[PaymentView, ...]:
    """Every payment of the order, reversed ones included, in the order they were recorded."""
    rows = (
        await session.execute(
            select(KopiPayment)
            .where(KopiPayment.order_id == order_id)
            .order_by(KopiPayment.recorded_at, KopiPayment.id)
            .execution_options(populate_existing=True)
        )
    ).scalars()
    return tuple(payment_view(row) for row in rows)
