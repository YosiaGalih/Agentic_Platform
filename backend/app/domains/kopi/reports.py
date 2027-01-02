"""Kopi reports (docs/phase-5/DESIGN.md section 5.8; IMPLEMENTATION_PLAN.md Task 13).

For ``kopi.reports.read`` (Finance, the Owner). Every figure is summed by PostgreSQL from what was recorded:
the price, promo, discount, fee and HPP snapshots an order line took at confirmation, the stock movements with
their value at the time, the payments, refunds and drawer entries of the date. Nothing is recomputed from
today's prices or costs, so an old report stays as it was (section 16); only ``current_stock`` is the
position now, and it says so.

Sales are the ``DIKONFIRMASI`` and ``SELESAI`` orders of the business date. Gross profit is net sales less the
platform fee less HPP, to the whole rupiah, and is not net profit (``CAVEAT``). The daily report is
``provisional`` until the date is closed and ``final`` after; a closed date takes no new rows (Task 12).

Payments by method: cash, QRIS and transfer as the day close computes them, with what was counted once the
date is closed; marketplace money as recorded less marketplace refunds completed that date, and
``verified_by_payout`` when every marketplace payment of the date belongs to an order a recorded payout of
its channel covers (``None`` without marketplace payments).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import FieldError, ValidationFailed
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.business_day import current_business_date
from app.domains.kopi.costing import difference, gross_profit
from app.domains.kopi.day_close import close_view, day_parts
from app.domains.kopi.payouts import PayoutView, payouts_of
from app.domains.kopi.records import check_period, event
from app.domains.kopi.report_csv import CAVEAT, PeriodCsvRow, period_csv
from app.domains.kopi.units import require_kopi_unit
from app.infrastructure.models import KopiDayClose

__all__ = ["CAVEAT", "DailyReport", "PeriodReport", "ReportService", "gross_profit"]

RESOURCE_TYPE = "kopi_report"
ROWS_LIMIT = 200
FINAL = "final"
PROVISIONAL = "provisional"
METHODS = ("TUNAI", "QRIS", "TRANSFER", "MARKETPLACE")
AVERAGE_DAYS = 7
AVERAGE_NEEDS = 3  # days with orders; fewer say too little about a usual day


# ---------------------------------------------------------------------- views
@dataclass(frozen=True, slots=True)
class Figures:
    gross: Decimal
    promo: Decimal
    discount: Decimal
    net: Decimal
    platform_fee: Decimal
    hpp: Decimal

    @property
    def gross_profit(self) -> Decimal:
        return gross_profit(self.net, self.platform_fee, self.hpp)


@dataclass(frozen=True, slots=True)
class Summary:
    order_count: int
    figures: Figures


@dataclass(frozen=True, slots=True)
class ProductSales:
    product_code: str
    product_name: str
    quantity: int
    figures: Figures


@dataclass(frozen=True, slots=True)
class ChannelSales:
    channel_code: str
    channel_name: str
    order_count: int
    figures: Figures


@dataclass(frozen=True, slots=True)
class DaySales:
    business_date: date
    status: str
    order_count: int
    figures: Figures


@dataclass(frozen=True, slots=True)
class MethodTotal:
    method: str
    expected: Decimal
    counted: Decimal | None
    difference: Decimal | None
    verified_by_payout: bool | None


@dataclass(frozen=True, slots=True)
class CashEntry:
    id: uuid.UUID
    kind: str
    amount: Decimal
    reason: str
    status: str
    recorded_at: datetime


@dataclass(frozen=True, slots=True)
class UnpaidOrder:
    order_id: uuid.UUID
    number: str | None
    channel_code: str
    total: Decimal
    received: Decimal
    pay_later: bool


@dataclass(frozen=True, slots=True)
class CompletedRefund:
    order_id: uuid.UUID
    order_number: str | None
    method: str
    amount: Decimal
    reason: str


@dataclass(frozen=True, slots=True)
class StockUse:
    """Waste (``source`` ``WASTE`` or ``ORDER_CANCEL``, positive) or an adjustment (``source`` ``None``,
    signed): quantity in base units and value at the time of the movement."""

    source: str | None
    item_code: str
    item_name: str
    base_unit: str
    quantity: Decimal
    value: Decimal


@dataclass(frozen=True, slots=True)
class StockLevel:
    item_code: str
    item_name: str
    base_unit: str
    on_hand: Decimal
    min_stock: Decimal


@dataclass(frozen=True, slots=True)
class CurrentStock:
    """The position when the report was read, not on the report's date."""

    as_of: datetime
    low_stock: tuple[StockLevel, ...]
    negative_stock: tuple[StockLevel, ...]


@dataclass(frozen=True, slots=True)
class DailyReport:
    business_unit_id: uuid.UUID
    business_date: date
    status: str
    summary: Summary
    by_product: tuple[ProductSales, ...]
    by_channel: tuple[ChannelSales, ...]
    payments_by_method: tuple[MethodTotal, ...]
    cash_movements: tuple[CashEntry, ...]
    unpaid_orders: tuple[UnpaidOrder, ...]
    refunds_completed: tuple[CompletedRefund, ...]
    waste: tuple[StockUse, ...]
    adjustments: tuple[StockUse, ...]
    current_stock: CurrentStock
    average_net: Decimal | None = None  # a day's net sales over the days with orders of the week before
    is_today: bool = True  # the unit's current business date
    truncated: tuple[str, ...] = ()  # the lists above cut at ROWS_LIMIT rows, by field name
    caveat: str = CAVEAT


@dataclass(frozen=True, slots=True)
class SalesDay:
    """The unit's current business date, and whether it was closed already."""

    today: date
    closed: bool

    @property
    def last_whole(self) -> date:
        """The last business date that takes no more sales."""
        return self.today if self.closed else self.today - timedelta(days=1)


@dataclass(frozen=True, slots=True)
class PeriodReport:
    business_unit_id: uuid.UUID
    start: date
    end: date
    summary: Summary
    by_day: tuple[DaySales, ...]
    by_product: tuple[ProductSales, ...]
    payouts: tuple[PayoutView, ...]
    caveat: str = CAVEAT


@dataclass(frozen=True, slots=True)
class ReportCsv:
    filename: str
    content: bytes
    rows: int


# ---------------------------------------------------------------------- the figures (SQL)
_SUMMARY = text(
    """
    SELECT count(*) AS order_count,
           coalesce(sum(o.subtotal), 0) AS gross, coalesce(sum(o.promo_amount), 0) AS promo,
           coalesce(sum(o.discount_amount), 0) AS discount, coalesce(sum(o.total), 0) AS net,
           coalesce(sum(o.platform_fee), 0) AS platform_fee, coalesce(sum(o.hpp_total), 0) AS hpp
    FROM app.kopi_orders o
    WHERE o.business_unit_id = :unit AND o.business_date BETWEEN :start AND :end
      AND o.status IN ('DIKONFIRMASI', 'SELESAI')
    """
)

_AVERAGE_NET = text(
    """
    SELECT avg(net) FROM (
        SELECT sum(o.total) AS net
        FROM app.kopi_orders o
        WHERE o.business_unit_id = :unit AND o.business_date BETWEEN :start AND :end
          AND o.status IN ('DIKONFIRMASI', 'SELESAI')
        GROUP BY o.business_date
    ) sales_days
    HAVING count(*) >= :needed
    """
)

_BY_PRODUCT = text(
    """
    SELECT l.product_code, l.product_name, sum(l.quantity) AS quantity,
           sum(l.line_total) AS gross, sum(l.line_promo) AS promo, sum(l.line_discount) AS discount,
           sum(l.line_net) AS net, sum(l.line_fee) AS platform_fee, sum(l.hpp_total) AS hpp
    FROM app.kopi_order_lines l JOIN app.kopi_orders o ON o.id = l.order_id
    WHERE o.business_unit_id = :unit AND o.business_date BETWEEN :start AND :end
      AND o.status IN ('DIKONFIRMASI', 'SELESAI')
    GROUP BY l.product_code, l.product_name
    ORDER BY l.product_code, l.product_name
    """
)

_BY_CHANNEL = text(
    """
    SELECT c.code AS channel_code, c.name AS channel_name, count(*) AS order_count,
           sum(o.subtotal) AS gross, sum(o.promo_amount) AS promo, sum(o.discount_amount) AS discount,
           sum(o.total) AS net, sum(o.platform_fee) AS platform_fee, sum(o.hpp_total) AS hpp
    FROM app.kopi_orders o JOIN app.kopi_channels c ON c.id = o.channel_id
    WHERE o.business_unit_id = :unit AND o.business_date BETWEEN :start AND :end
      AND o.status IN ('DIKONFIRMASI', 'SELESAI')
    GROUP BY c.code, c.name
    ORDER BY c.code, c.name
    """
)

_BY_DAY = text(
    """
    SELECT o.business_date, count(*) AS order_count,
           sum(o.subtotal) AS gross, sum(o.promo_amount) AS promo, sum(o.discount_amount) AS discount,
           sum(o.total) AS net, sum(o.platform_fee) AS platform_fee, sum(o.hpp_total) AS hpp,
           EXISTS (
               SELECT 1 FROM app.kopi_day_closes d
               WHERE d.business_unit_id = :unit AND d.business_date = o.business_date
           ) AS closed
    FROM app.kopi_orders o
    WHERE o.business_unit_id = :unit AND o.business_date BETWEEN :start AND :end
      AND o.status IN ('DIKONFIRMASI', 'SELESAI')
    GROUP BY o.business_date
    ORDER BY o.business_date
    """
)

_CSV_ROWS = text(
    """
    SELECT o.business_date, l.product_code, l.product_name, c.name AS channel_name,
           sum(l.quantity) AS quantity,
           sum(l.line_total) AS gross, sum(l.line_promo) AS promo, sum(l.line_discount) AS discount,
           sum(l.line_net) AS net, sum(l.line_fee) AS platform_fee, sum(l.hpp_total) AS hpp
    FROM app.kopi_order_lines l
    JOIN app.kopi_orders o ON o.id = l.order_id
    JOIN app.kopi_channels c ON c.id = o.channel_id
    WHERE o.business_unit_id = :unit AND o.business_date BETWEEN :start AND :end
      AND o.status IN ('DIKONFIRMASI', 'SELESAI')
    GROUP BY o.business_date, l.product_code, l.product_name, c.code, c.name
    ORDER BY o.business_date, l.product_code, l.product_name, c.code
    """
)

# Marketplace money of the date and whether a payout of its channel covers each payment's order.
_MARKETPLACE = text(
    """
    WITH paid AS (
        SELECT p.amount, EXISTS (
            SELECT 1 FROM app.kopi_marketplace_payouts po
            WHERE po.business_unit_id = :unit AND po.channel_id = o.channel_id
              AND o.business_date BETWEEN po.period_start AND po.period_end
        ) AS covered
        FROM app.kopi_payments p JOIN app.kopi_orders o ON o.id = p.order_id
        WHERE p.business_unit_id = :unit AND p.business_date = :day AND p.status = 'TERCATAT'
          AND p.method = 'MARKETPLACE'
    )
    SELECT
        coalesce((SELECT sum(amount) FROM paid), 0) AS paid,
        coalesce((
            SELECT sum(amount) FROM app.kopi_refunds
            WHERE business_unit_id = :unit AND completed_business_date = :day AND status = 'COMPLETED'
              AND method = 'MARKETPLACE'
        ), 0) AS refunded,
        (SELECT count(*) FROM paid) AS payments,
        (SELECT count(*) FROM paid WHERE covered) AS covered
    """
)

_CASH = text(
    """
    SELECT id, kind, amount, reason, status, recorded_at FROM app.kopi_cash_movements
    WHERE business_unit_id = :unit AND business_date = :day
    ORDER BY recorded_at, id
    LIMIT :limit
    """
)

# Received counts payments recorded on or before the date, so a later payment does not change the day.
_UNPAID = text(
    """
    WITH received AS (
        SELECT p.order_id, sum(p.amount) AS amount FROM app.kopi_payments p
        WHERE p.business_unit_id = :unit AND p.status = 'TERCATAT' AND p.business_date <= :day
        GROUP BY p.order_id
    )
    SELECT o.id AS order_id, o.number, c.code AS channel_code, o.total,
           coalesce(received.amount, 0) AS received, o.pay_later
    FROM app.kopi_orders o
    JOIN app.kopi_channels c ON c.id = o.channel_id
    LEFT JOIN received ON received.order_id = o.id
    WHERE o.business_unit_id = :unit AND o.business_date = :day AND o.status IN ('DIKONFIRMASI', 'SELESAI')
      AND coalesce(received.amount, 0) < o.total
    ORDER BY o.number, o.id
    LIMIT :limit
    """
)

_REFUNDS = text(
    """
    SELECT r.order_id, o.number AS order_number, r.method, r.amount, r.reason
    FROM app.kopi_refunds r JOIN app.kopi_orders o ON o.id = r.order_id
    WHERE r.business_unit_id = :unit AND r.completed_business_date = :day AND r.status = 'COMPLETED'
    ORDER BY r.completed_at, r.id
    LIMIT :limit
    """
)

# Waste written off that date, then the stock of orders of that date cancelled after they were made.
_WASTE = text(
    """
    SELECT source, item_code, item_name, base_unit, quantity, value FROM (
        SELECT 'WASTE' AS source, i.code AS item_code, i.name AS item_name, i.base_unit,
               -sum(m.quantity) AS quantity, -sum(m.value) AS value
        FROM app.kopi_stock_movements m JOIN app.kopi_items i ON i.id = m.item_id
        WHERE m.business_unit_id = :unit AND m.business_date = :day AND m.kind = 'WASTE'
        GROUP BY i.code, i.name, i.base_unit
        UNION ALL
        SELECT 'ORDER_CANCEL', i.code, i.name, i.base_unit, -sum(m.quantity), -sum(m.value)
        FROM app.kopi_stock_movements m
        JOIN app.kopi_items i ON i.id = m.item_id
        JOIN app.kopi_orders o ON o.id = m.source_id
        WHERE m.business_unit_id = :unit AND m.business_date = :day AND m.source_type = 'ORDER'
          AND o.status = 'DIBATALKAN' AND o.cancel_stock = 'SUDAH_DIBUAT'
        GROUP BY i.code, i.name, i.base_unit
    ) used
    ORDER BY source = 'ORDER_CANCEL', item_code
    LIMIT :limit
    """
)

_ADJUSTMENTS = text(
    """
    SELECT i.code AS item_code, i.name AS item_name, i.base_unit,
           sum(m.quantity) AS quantity, sum(m.value) AS value
    FROM app.kopi_stock_movements m JOIN app.kopi_items i ON i.id = m.item_id
    WHERE m.business_unit_id = :unit AND m.business_date = :day AND m.kind = 'PENYESUAIAN'
    GROUP BY i.code, i.name, i.base_unit
    ORDER BY i.code
    LIMIT :limit
    """
)

# An active item is listed once: negative below zero, else low below a minimum it has.
_STOCK = text(
    """
    SELECT i.code AS item_code, i.name AS item_name, i.base_unit, b.on_hand, i.min_stock
    FROM app.kopi_items i JOIN app.kopi_stock_balances b ON b.item_id = i.id
    WHERE i.business_unit_id = :unit AND i.status = 'ACTIVE' AND (b.on_hand < 0 OR b.on_hand < i.min_stock)
    ORDER BY i.code, i.id
    LIMIT :limit
    """
)


def _figures(row: Any) -> Figures:
    return Figures(
        gross=Decimal(row.gross or 0),
        promo=Decimal(row.promo or 0),
        discount=Decimal(row.discount or 0),
        net=Decimal(row.net or 0),
        platform_fee=Decimal(row.platform_fee or 0),
        hpp=Decimal(row.hpp or 0),
    )


def _span(unit: uuid.UUID, start: date, end: date) -> dict[str, Any]:
    return {"unit": unit, "start": start, "end": end}


async def period_summary(session: AsyncSession, unit: uuid.UUID, start: date, end: date) -> Summary:
    """The sales figures of these days; the caller has checked who asks."""
    row = (await session.execute(_SUMMARY, _span(unit, start, end))).one()
    return Summary(order_count=int(row.order_count), figures=_figures(row))


async def _average_net(session: AsyncSession, unit: uuid.UUID, day: date) -> Decimal | None:
    span = _span(unit, day - timedelta(days=AVERAGE_DAYS), day - timedelta(days=1))
    average = (await session.execute(_AVERAGE_NET, span | {"needed": AVERAGE_NEEDS})).scalar_one_or_none()
    return None if average is None else Decimal(average)


async def _close_of(session: AsyncSession, unit: uuid.UUID, day: date) -> KopiDayClose | None:
    return (
        await session.execute(
            select(KopiDayClose).where(
                KopiDayClose.business_unit_id == unit, KopiDayClose.business_date == day
            )
        )
    ).scalar_one_or_none()


async def _by_product(
    session: AsyncSession, unit: uuid.UUID, start: date, end: date
) -> tuple[ProductSales, ...]:
    rows = await session.execute(_BY_PRODUCT, _span(unit, start, end))
    return tuple(
        ProductSales(
            product_code=row.product_code,
            product_name=row.product_name,
            quantity=int(row.quantity),
            figures=_figures(row),
        )
        for row in rows
    )


async def _by_channel(session: AsyncSession, unit: uuid.UUID, day: date) -> tuple[ChannelSales, ...]:
    rows = await session.execute(_BY_CHANNEL, _span(unit, day, day))
    return tuple(
        ChannelSales(
            channel_code=row.channel_code,
            channel_name=row.channel_name,
            order_count=int(row.order_count),
            figures=_figures(row),
        )
        for row in rows
    )


async def _by_day(session: AsyncSession, unit: uuid.UUID, start: date, end: date) -> tuple[DaySales, ...]:
    rows = await session.execute(_BY_DAY, _span(unit, start, end))
    return tuple(
        DaySales(
            business_date=row.business_date,
            status=FINAL if row.closed else PROVISIONAL,
            order_count=int(row.order_count),
            figures=_figures(row),
        )
        for row in rows
    )


async def _methods(
    session: AsyncSession, unit: uuid.UUID, day: date, close: KopiDayClose | None
) -> tuple[MethodTotal, ...]:
    expected = (await day_parts(session, unit, day)).expected()
    counted = close_view(close).counted if close is not None else None
    drawer = []
    for method, name in (("TUNAI", "cash"), ("QRIS", "qris"), ("TRANSFER", "transfer")):
        due: Decimal = getattr(expected, name)
        seen: Decimal | None = getattr(counted, name) if counted is not None else None
        drawer.append(
            MethodTotal(
                method=method,
                expected=due,
                counted=seen,
                difference=difference(due, seen) if seen is not None else None,
                verified_by_payout=None,
            )
        )
    market = (await session.execute(_MARKETPLACE, {"unit": unit, "day": day})).one()
    payments = int(market.payments)
    drawer.append(
        MethodTotal(
            method="MARKETPLACE",
            expected=Decimal(market.paid) - Decimal(market.refunded),
            counted=None,
            difference=None,
            verified_by_payout=None if payments == 0 else int(market.covered) == payments,
        )
    )
    return tuple(drawer)


async def _rows(session: AsyncSession, query: Any, unit: uuid.UUID, day: date) -> tuple[Sequence[Any], bool]:
    """At most ``ROWS_LIMIT`` rows, and whether there were more."""
    limit = ROWS_LIMIT
    rows = (await session.execute(query, {"unit": unit, "day": day, "limit": limit + 1})).all()
    return rows[:limit], len(rows) > limit


def _use(row: Any, source: str | None) -> StockUse:
    return StockUse(
        source=source,
        item_code=row.item_code,
        item_name=row.item_name,
        base_unit=row.base_unit,
        quantity=Decimal(row.quantity),
        value=Decimal(row.value),
    )


def _level(row: Any) -> StockLevel:
    return StockLevel(
        item_code=row.item_code,
        item_name=row.item_name,
        base_unit=row.base_unit,
        on_hand=Decimal(row.on_hand),
        min_stock=Decimal(row.min_stock),
    )


async def _current_stock(session: AsyncSession, unit: uuid.UUID, now: datetime) -> tuple[CurrentStock, bool]:
    limit = ROWS_LIMIT
    rows = (await session.execute(_STOCK, {"unit": unit, "limit": limit + 1})).all()
    levels = [_level(row) for row in rows[:limit]]
    stock = CurrentStock(
        as_of=now,
        low_stock=tuple(level for level in levels if level.on_hand >= 0),
        negative_stock=tuple(level for level in levels if level.on_hand < 0),
    )
    return stock, len(rows) > limit


def _in_future(field: str) -> ValidationFailed:
    return ValidationFailed(field_errors=[FieldError(field=field, code="in_future")])


# ---------------------------------------------------------------------- service
class ReportService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def _readable(self, uow: UnitOfWork, principal: Principal, unit: uuid.UUID, action: str) -> date:
        """Authorize, check the unit, and return its current business date."""
        await self._authorizer.units_for(principal, Permission.KOPI_REPORTS_READ, unit, action=action)
        await require_kopi_unit(uow.session, unit)
        return await current_business_date(uow.session, unit, self._clock)

    async def sales_day(
        self, uow: UnitOfWork, principal: Principal, *, business_unit_id: uuid.UUID
    ) -> SalesDay:
        today = await self._readable(uow, principal, business_unit_id, "kopi.report.period")
        close = await _close_of(uow.session, business_unit_id, today)
        return SalesDay(today, closed=close is not None)

    async def daily(
        self, uow: UnitOfWork, principal: Principal, *, business_unit_id: uuid.UUID, business_date: date
    ) -> DailyReport:
        """The report of one business date, up to the unit's current one (400 ``business_date``
        ``in_future``)."""
        unit, day = business_unit_id, business_date
        today = await self._readable(uow, principal, unit, "kopi.report.daily")
        if day > today:
            raise _in_future("business_date")
        session = uow.session
        close = await _close_of(session, unit, day)
        cut: list[str] = []

        async def rows(name: str, query: Any) -> Sequence[Any]:
            found, more = await _rows(session, query, unit, day)
            if more:
                cut.append(name)
            return found

        cash, unpaid, refunds = (
            await rows("cash_movements", _CASH),
            await rows("unpaid_orders", _UNPAID),
            await rows("refunds_completed", _REFUNDS),
        )
        waste, adjustments = await rows("waste", _WASTE), await rows("adjustments", _ADJUSTMENTS)
        stock, more_stock = await _current_stock(session, unit, self._clock.now())
        if more_stock:
            cut.append("current_stock")
        return DailyReport(
            business_unit_id=unit,
            business_date=day,
            status=FINAL if close is not None else PROVISIONAL,
            summary=await period_summary(session, unit, day, day),
            by_product=await _by_product(session, unit, day, day),
            by_channel=await _by_channel(session, unit, day),
            payments_by_method=await _methods(session, unit, day, close),
            cash_movements=tuple(
                CashEntry(
                    id=row.id,
                    kind=row.kind,
                    amount=Decimal(row.amount),
                    reason=row.reason,
                    status=row.status,
                    recorded_at=row.recorded_at,
                )
                for row in cash
            ),
            unpaid_orders=tuple(
                UnpaidOrder(
                    order_id=row.order_id,
                    number=row.number,
                    channel_code=row.channel_code,
                    total=Decimal(row.total),
                    received=Decimal(row.received),
                    pay_later=bool(row.pay_later),
                )
                for row in unpaid
            ),
            refunds_completed=tuple(
                CompletedRefund(
                    order_id=row.order_id,
                    order_number=row.order_number,
                    method=row.method,
                    amount=Decimal(row.amount),
                    reason=row.reason,
                )
                for row in refunds
            ),
            waste=tuple(_use(row, row.source) for row in waste),
            adjustments=tuple(_use(row, None) for row in adjustments),
            current_stock=stock,
            average_net=await _average_net(session, unit, day),
            is_today=day == today,
            truncated=tuple(cut),
        )

    async def _period_span(
        self, uow: UnitOfWork, principal: Principal, unit: uuid.UUID, start: date, end: date, action: str
    ) -> None:
        today = await self._readable(uow, principal, unit, action)
        check_period(start, end)
        if end > today:
            raise _in_future("to")

    async def period(
        self, uow: UnitOfWork, principal: Principal, *, business_unit_id: uuid.UUID, start: date, end: date
    ) -> PeriodReport:
        """Sales of ``start`` to ``end`` (at most 366 days, not past today) by day and by product, and the
        payouts whose period overlaps it."""
        unit = business_unit_id
        await self._period_span(uow, principal, unit, start, end, "kopi.report.period")
        session = uow.session
        return PeriodReport(
            business_unit_id=unit,
            start=start,
            end=end,
            summary=await period_summary(session, unit, start, end),
            by_day=await _by_day(session, unit, start, end),
            by_product=await _by_product(session, unit, start, end),
            payouts=tuple(
                sorted(
                    await payouts_of(session, unit, start=start, end=end),
                    key=lambda payout: (payout.period_start, payout.channel_code, payout.id),
                )
            ),
        )

    async def export_period(
        self, uow: UnitOfWork, principal: Principal, *, business_unit_id: uuid.UUID, start: date, end: date
    ) -> ReportCsv:
        """The period's sales by date, product and channel as CSV, audited ``kopi.report.exported``."""
        unit = business_unit_id
        await self._period_span(uow, principal, unit, start, end, "kopi.report.export")
        rows = [
            PeriodCsvRow(
                business_date=row.business_date,
                product_code=row.product_code,
                product_name=row.product_name,
                channel_name=row.channel_name,
                quantity=int(row.quantity),
                gross=Decimal(row.gross),
                promo=Decimal(row.promo),
                discount=Decimal(row.discount),
                net=Decimal(row.net),
                platform_fee=Decimal(row.platform_fee),
                hpp=Decimal(row.hpp),
                gross_profit=gross_profit(Decimal(row.net), Decimal(row.platform_fee), Decimal(row.hpp)),
            )
            for row in await uow.session.execute(_CSV_ROWS, _span(unit, start, end))
        ]
        uow.record(
            event(
                principal,
                action="kopi.report.exported",
                resource_type=RESOURCE_TYPE,
                resource_id=unit,
                business_unit_id=unit,
                metadata={
                    "report": "period",
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "rows": len(rows),
                },
            )
        )
        return ReportCsv(
            filename=f"kopi-laporan-periode-{start.isoformat()}-{end.isoformat()}.csv",
            content=period_csv(rows).encode("utf-8"),
            rows=len(rows),
        )
