"""Order numbers ``PSN/YYYYMMDD/NNNN`` (docs/phase-5/DESIGN.md section 5.3).

One counter row per Kopi unit and business date, moved by a single upsert in the transaction that confirms
the order (the pattern of ``clients/numbering.py``): concurrent confirmations wait on the row and get
consecutive numbers, and a rolled back confirmation gives its number back, so a day's numbers have no gaps
and none is used twice. The number keeps every digit past 9999 (up to 999999 a day, the counter's bound).
"""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_NEXT = text(
    "INSERT INTO app.kopi_order_counters (business_unit_id, business_date, last_value) "
    "VALUES (:unit, :day, 1) "
    "ON CONFLICT (business_unit_id, business_date) "
    "DO UPDATE SET last_value = app.kopi_order_counters.last_value + 1 "
    "RETURNING last_value"
)


async def next_order_number(session: AsyncSession, business_unit_id: uuid.UUID, business_date: date) -> str:
    value = (await session.execute(_NEXT, {"unit": business_unit_id, "day": business_date})).scalar_one()
    return f"PSN/{business_date:%Y%m%d}/{value:04d}"
