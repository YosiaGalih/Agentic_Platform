"""The business day of a Kopi unit (docs/phase-5/IMPLEMENTATION_PLAN.md, Global Constraints).

A business day is the WIB date (a fixed UTC+7, Indonesia has no daylight saving) of the moment less the unit's
cut-off hour: with the default 4, a sale at 01.30 WIB still belongs to the evening before. Every
``business_date`` column, order number, day close and report uses it; timestamps are stored in UTC.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.domains.clients.numbering import JAKARTA
from app.infrastructure.models import KopiSettings

DEFAULT_CUTOFF_HOUR = 4
MAX_CUTOFF_HOUR = 6


def business_date(now: datetime, cutoff_hour: int) -> date:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("a business date needs an aware time")
    if isinstance(cutoff_hour, bool) or not 0 <= cutoff_hour <= MAX_CUTOFF_HOUR:
        raise ValueError("the cut-off hour is 0 to 6")
    return (now.astimezone(JAKARTA) - timedelta(hours=cutoff_hour)).date()


async def cutoff_hour(session: AsyncSession, business_unit_id: uuid.UUID) -> int:
    """The unit's cut-off hour; a unit that never saved its settings has the default."""
    hour = (
        await session.execute(
            select(KopiSettings.day_cutoff_hour).where(KopiSettings.business_unit_id == business_unit_id)
        )
    ).scalar_one_or_none()
    return DEFAULT_CUTOFF_HOUR if hour is None else int(hour)


async def current_business_date(session: AsyncSession, business_unit_id: uuid.UUID, clock: Clock) -> date:
    return business_date(clock.now(), await cutoff_hour(session, business_unit_id))
