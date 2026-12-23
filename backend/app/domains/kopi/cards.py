"""Kopi cards on the office overview (docs/phase-5/DESIGN.md section 5.8; IMPLEMENTATION_PLAN.md Task 13).

Each card is shown to holders of the permission that reads or acts on it in the unit and is ``None`` for
everyone else; a reader with none of them gets no cards. Every number is computed by PostgreSQL:

* ``net_sales_today``: the totals of confirmed and finished orders of the current business date
  (``kopi.reports.read``);
* ``yesterday_closed`` and ``gross_profit_yesterday``, the latter only once yesterday is closed
  (``kopi.reports.read``);
* ``low_stock``: active items below their minimum or below zero (``kopi.catalog.read``);
* ``pending_discounts``, ``pending_stock_counts``, ``pending_refunds``: what waits for the reader's decision
  (``kopi.discounts.approve``, ``kopi.inventory.approve``, ``kopi.refunds.approve``).

A discount waits only while the draft could still be confirmed: its business date is not closed,
priced now it still needs the Owner, and nobody has decided it as it stands (the ``payload_hash`` the
order view shows, so an approval that lapsed by a change counts again). Deciding does not move the
order out of ``MENUNGGU_DISKON``, so the status alone would keep decided and frozen drafts on the card
forever (M3 review I-1). At most ``WAITING_LIMIT`` drafts are priced per read.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import AppError
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.business_day import current_business_date
from app.domains.kopi.costing import gross_profit
from app.domains.kopi.orders import price_order, stored_input
from app.infrastructure.models import KopiDiscountApproval, KopiOrder

WAITING_LIMIT = 50


@dataclass(frozen=True, slots=True)
class KopiCards:
    net_sales_today: Decimal | None
    gross_profit_yesterday: Decimal | None
    yesterday_closed: bool | None
    low_stock: int | None
    pending_discounts: int | None
    pending_stock_counts: int | None
    pending_refunds: int | None


_CARDS = text(
    """
    WITH yesterday AS (
        SELECT coalesce(sum(total), 0) AS net, coalesce(sum(platform_fee), 0) AS fee,
               coalesce(sum(hpp_total), 0) AS hpp
        FROM app.kopi_orders
        WHERE business_unit_id = :unit AND business_date = :yesterday
          AND status IN ('DIKONFIRMASI', 'SELESAI')
    )
    SELECT
        (SELECT coalesce(sum(total), 0) FROM app.kopi_orders
         WHERE business_unit_id = :unit AND business_date = :today
           AND status IN ('DIKONFIRMASI', 'SELESAI')) AS net_sales_today,
        EXISTS (
            SELECT 1 FROM app.kopi_day_closes WHERE business_unit_id = :unit AND business_date = :yesterday
        ) AS yesterday_closed,
        yesterday.net AS yesterday_net, yesterday.fee AS yesterday_fee, yesterday.hpp AS yesterday_hpp,
        (SELECT count(*) FROM app.kopi_items i JOIN app.kopi_stock_balances b ON b.item_id = i.id
         WHERE i.business_unit_id = :unit AND i.status = 'ACTIVE'
           AND (b.on_hand < 0 OR b.on_hand < i.min_stock)) AS low_stock,
        (SELECT count(*) FROM app.kopi_stock_counts
         WHERE business_unit_id = :unit AND status = 'PENDING') AS pending_stock_counts,
        (SELECT count(*) FROM app.kopi_refunds
         WHERE business_unit_id = :unit AND status = 'REQUESTED') AS pending_refunds
    FROM yesterday
    """
)
_WAITING_DRAFTS = text(
    """
    SELECT o.id FROM app.kopi_orders o
    WHERE o.business_unit_id = :unit AND o.status = 'MENUNGGU_DISKON'
      AND NOT EXISTS (
          SELECT 1 FROM app.kopi_day_closes c
          WHERE c.business_unit_id = o.business_unit_id AND c.business_date = o.business_date
      )
    ORDER BY o.business_date, o.created_at
    LIMIT :limit
    """
)


async def waiting_discounts(session: AsyncSession, unit: uuid.UUID) -> int:
    """How many drafts of ``unit`` wait for a discount decision (module docstring)."""
    ids = (await session.execute(_WAITING_DRAFTS, {"unit": unit, "limit": WAITING_LIMIT})).scalars().all()
    waiting = 0
    for order in (await session.execute(select(KopiOrder).where(KopiOrder.id.in_(ids)))).scalars():
        try:
            pricing = await price_order(
                session, unit, await stored_input(session, order), on=order.business_date
            )
        except AppError:
            continue  # the cashier has to change it before anyone can decide it
        if not pricing.needs_approval:
            continue
        decided = await session.execute(
            select(KopiDiscountApproval.id).where(
                KopiDiscountApproval.order_id == order.id,
                KopiDiscountApproval.payload_hash == pricing.payload_hash,
            )
        )
        if decided.first() is None:
            waiting += 1
    return waiting


async def kopi_cards(
    session: AsyncSession, principal: Principal, unit: uuid.UUID, clock: Clock
) -> KopiCards | None:
    """The cards of a Kopi ``unit`` for ``principal``, or ``None`` when no card is theirs."""
    reports = principal.can_in_business_unit(Permission.KOPI_REPORTS_READ, unit)
    catalog = principal.can_in_business_unit(Permission.KOPI_CATALOG_READ, unit)
    discounts = principal.can_in_business_unit(Permission.KOPI_DISCOUNTS_APPROVE, unit)
    counts = principal.can_in_business_unit(Permission.KOPI_INVENTORY_APPROVE, unit)
    refunds = principal.can_in_business_unit(Permission.KOPI_REFUNDS_APPROVE, unit)
    if not any((reports, catalog, discounts, counts, refunds)):
        return None
    today = await current_business_date(session, unit, clock)
    row = (
        await session.execute(_CARDS, {"unit": unit, "today": today, "yesterday": today - timedelta(days=1)})
    ).one()
    closed = bool(row.yesterday_closed)
    profit = gross_profit(Decimal(row.yesterday_net), Decimal(row.yesterday_fee), Decimal(row.yesterday_hpp))
    return KopiCards(
        net_sales_today=Decimal(row.net_sales_today) if reports else None,
        gross_profit_yesterday=profit if reports and closed else None,
        yesterday_closed=closed if reports else None,
        low_stock=int(row.low_stock) if catalog else None,
        pending_discounts=await waiting_discounts(session, unit) if discounts else None,
        pending_stock_counts=int(row.pending_stock_counts) if counts else None,
        pending_refunds=int(row.pending_refunds) if refunds else None,
    )
