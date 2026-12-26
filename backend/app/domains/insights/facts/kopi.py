"""KOPI BUKA TUTUP: stock, margins, open days, the cash drawer and marketplace payouts.

``today`` is the unit's current business date (its cut-off hour included). The definitions follow the pages
the recommendations lead to: a day has business as the day close sees it, and a marketplace owes what the
payouts page expects.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.insights.rules import (
    CASH_CLOSES,
    USAGE_DAYS,
    CashCloseFact,
    ChannelMarginFact,
    OpenDayFact,
    StockLevelFact,
    UnpaidPayoutFact,
)
from app.domains.kopi.catalog import ItemKind
from app.domains.kopi.margins import default_margins

_MADE_HERE = frozenset({ItemKind.BAHAN_OLAHAN.value, ItemKind.PRODUK_JADI.value})

# Used: what orders and production took, less what cancelled orders gave back; waste and counts are not use.
# Today is left out, since it is not over. A newer item is averaged over the days it was here; an older one is
# told apart by its first movement alone (the index walks them in order), never by reading its whole history.
_STOCK_LEVELS = text(
    """
    SELECT i.id, i.name, i.kind, i.base_unit, i.min_stock, i.purchase_unit_name, i.purchase_factor, b.on_hand,
           coalesce(m.used, 0) AS used,
           CASE WHEN EXISTS (
               SELECT 1 FROM app.kopi_stock_movements f WHERE f.item_id = i.id AND f.business_date < :since
           ) THEN NULL ELSE (
               SELECT :today - min(f.business_date) FROM app.kopi_stock_movements f
               WHERE f.item_id = i.id AND f.business_date >= :since
           ) END AS days_seen
    FROM app.kopi_items i
    JOIN app.kopi_stock_balances b ON b.item_id = i.id
    LEFT JOIN (
        SELECT item_id, -sum(quantity) AS used FROM app.kopi_stock_movements
        WHERE business_unit_id = :unit AND business_date >= :since AND business_date < :today
          AND kind IN ('PEMAKAIAN_PESANAN', 'PENJUALAN_STOK', 'PRODUKSI_PAKAI', 'PEMBALIKAN')
        GROUP BY item_id
    ) m ON m.item_id = i.id
    WHERE i.business_unit_id = :unit AND i.status = 'ACTIVE' AND (b.on_hand < 0 OR b.on_hand <= i.min_stock)
    ORDER BY i.name, i.id
    """
)

# The days ``day_close.py`` counts as having business. A payment is one transaction with its order, so it only
# counts on another date (paid later).
_OPEN_DAYS = text(
    """
    SELECT day, count(*) AS transactions FROM (
        SELECT business_date AS day FROM app.kopi_orders
        WHERE business_unit_id = :unit AND confirmed_at IS NOT NULL
        UNION ALL
        SELECT p.business_date FROM app.kopi_payments p JOIN app.kopi_orders o ON o.id = p.order_id
        WHERE p.business_unit_id = :unit AND p.business_date <> o.business_date
        UNION ALL
        SELECT business_date FROM app.kopi_cash_movements WHERE business_unit_id = :unit
        UNION ALL
        SELECT completed_business_date FROM app.kopi_refunds
        WHERE business_unit_id = :unit AND completed_business_date IS NOT NULL
    ) active
    WHERE day < :today AND NOT EXISTS (
        SELECT 1 FROM app.kopi_day_closes c WHERE c.business_unit_id = :unit AND c.business_date = active.day
    )
    GROUP BY day
    ORDER BY day
    """
)

_LAST_CLOSES = text(
    """
    SELECT business_date, counted_cash - expected_cash AS difference FROM app.kopi_day_closes
    WHERE business_unit_id = :unit
    ORDER BY business_date DESC
    LIMIT :closes
    """
)

# What ``payouts.EXPECTED_SQL`` expects, per channel and date that no recorded payout covers.
_UNPAID_PAYOUTS = text(
    """
    WITH unpaid AS (
        SELECT o.id, o.channel_id, o.business_date, o.total - o.platform_fee AS owed
        FROM app.kopi_orders o
        JOIN app.kopi_channels c ON c.id = o.channel_id AND c.kind = 'MARKETPLACE'
        WHERE o.business_unit_id = :unit AND o.status IN ('DIKONFIRMASI', 'SELESAI')
          AND NOT EXISTS (
              SELECT 1 FROM app.kopi_marketplace_payouts p
              WHERE p.channel_id = o.channel_id AND o.business_date BETWEEN p.period_start AND p.period_end
          )
    ), refunded AS (
        SELECT r.order_id, sum(r.amount) AS amount FROM app.kopi_refunds r
        WHERE r.business_unit_id = :unit AND r.status = 'COMPLETED' AND r.method = 'MARKETPLACE'
        GROUP BY r.order_id
    )
    SELECT u.channel_id, c.name, u.business_date, count(*) AS orders,
           sum(u.owed - coalesce(r.amount, 0)) AS amount
    FROM unpaid u
    JOIN app.kopi_channels c ON c.id = u.channel_id
    LEFT JOIN refunded r ON r.order_id = u.id
    GROUP BY u.channel_id, c.name, u.business_date
    HAVING sum(u.owed - coalesce(r.amount, 0)) > 0
    ORDER BY u.channel_id, u.business_date
    """
)


async def stock_levels(session: AsyncSession, unit: uuid.UUID, today: date) -> list[StockLevelFact]:
    """ACTIVE items at or below their minimum, or below zero."""
    rows = await session.execute(
        _STOCK_LEVELS, {"unit": unit, "since": today - timedelta(days=USAGE_DAYS), "today": today}
    )
    return [
        StockLevelFact(
            business_unit_id=unit,
            item_id=row.id,
            name=row.name,
            base_unit=row.base_unit,
            on_hand=row.on_hand,
            min_stock=row.min_stock,
            used_14_days=max(Decimal(row.used), Decimal(0)),
            purchase_unit=row.purchase_unit_name,
            purchase_factor=row.purchase_factor,
            days_seen=USAGE_DAYS if row.days_seen is None else row.days_seen,
            produced=row.kind in _MADE_HERE,
        )
        for row in rows
    ]


async def channel_margins(session: AsyncSession, unit: uuid.UUID) -> list[ChannelMarginFact]:
    return [
        ChannelMarginFact(
            business_unit_id=unit,
            product_id=row.product_id,
            product_name=row.product_name,
            channel_id=row.channel_id,
            channel_name=row.channel_name,
            price=row.price,
            margin=row.margin,
        )
        for row in await default_margins(session, unit)
    ]


async def open_days(session: AsyncSession, unit: uuid.UUID, today: date) -> list[OpenDayFact]:
    rows = await session.execute(_OPEN_DAYS, {"unit": unit, "today": today})
    return [OpenDayFact(unit, row.day, int(row.transactions), today) for row in rows]


async def last_closes(session: AsyncSession, unit: uuid.UUID) -> list[CashCloseFact]:
    rows = await session.execute(_LAST_CLOSES, {"unit": unit, "closes": CASH_CLOSES})
    return [CashCloseFact(unit, row.business_date, row.difference) for row in rows]


async def unpaid_payouts(session: AsyncSession, unit: uuid.UUID, today: date) -> list[UnpaidPayoutFact]:
    rows = await session.execute(_UNPAID_PAYOUTS, {"unit": unit})
    return [
        UnpaidPayoutFact(
            business_unit_id=unit,
            channel_id=row.channel_id,
            channel_name=row.name,
            business_date=row.business_date,
            orders=int(row.orders),
            amount=Decimal(row.amount),
            today=today,
        )
        for row in rows
    ]
