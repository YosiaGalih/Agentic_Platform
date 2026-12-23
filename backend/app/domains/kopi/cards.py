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
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.business_day import current_business_date
from app.domains.kopi.costing import gross_profit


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
        (SELECT count(*) FROM app.kopi_orders
         WHERE business_unit_id = :unit AND status = 'MENUNGGU_DISKON') AS pending_discounts,
        (SELECT count(*) FROM app.kopi_stock_counts
         WHERE business_unit_id = :unit AND status = 'PENDING') AS pending_stock_counts,
        (SELECT count(*) FROM app.kopi_refunds
         WHERE business_unit_id = :unit AND status = 'REQUESTED') AS pending_refunds
    FROM yesterday
    """
)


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
        pending_discounts=int(row.pending_discounts) if discounts else None,
        pending_stock_counts=int(row.pending_stock_counts) if counts else None,
        pending_refunds=int(row.pending_refunds) if refunds else None,
    )
