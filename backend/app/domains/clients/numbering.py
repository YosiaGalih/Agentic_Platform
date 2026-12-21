"""Document numbers ``PNW/YYYY/NNNN``, ``INV/YYYY/NNNN`` and ``KWT/YYYY/NNNN`` (docs/phase-4/DESIGN.md
section 8).

One counter row per unit, kind and year, moved by a single upsert in the transaction that writes the
document: concurrent documents wait on the row and get consecutive numbers, and a rolled back document gives
its number back, so there are no gaps and no number is used twice. The year is the Jakarta business year.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta, timezone
from enum import StrEnum

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock

# Western Indonesia Time has had no daylight saving since 1964: a fixed offset needs no tz database.
JAKARTA = timezone(timedelta(hours=7), "WIB")

_NEXT = text(
    "INSERT INTO app.document_counters (business_unit_id, kind, year, last_value) "
    "VALUES (:unit, :kind, :year, 1) "
    "ON CONFLICT (business_unit_id, kind, year) "
    "DO UPDATE SET last_value = app.document_counters.last_value + 1 "
    "RETURNING last_value"
)


class DocumentKind(StrEnum):
    PNW = "PNW"  # penawaran (quote)
    INV = "INV"  # invoice
    KWT = "KWT"  # kwitansi (receipt)


def jakarta_today(clock: Clock) -> date:
    return clock.now().astimezone(JAKARTA).date()


async def next_number(
    session: AsyncSession, business_unit_id: uuid.UUID, kind: DocumentKind, on: date
) -> str:
    value = (
        await session.execute(_NEXT, {"unit": business_unit_id, "kind": kind.value, "year": on.year})
    ).scalar_one()
    return f"{kind.value}/{on.year}/{value:04d}"
