"""The content calendar of KOPI BUKA TUTUP (docs/phase-8/DESIGN.md section 8). Days are those of WIB, as the
calendar shows them, and a post is missed when the calendar's own list says so (``marketing/calendar.py``)."""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.insights.rules import CalendarFact, MissedPostFact

_MISSED = text(
    """
    SELECT p.id, p.title, (p.planned_at AT TIME ZONE 'Asia/Jakarta')::date AS planned_on
    FROM app.social_posts p
    WHERE p.business_unit_id = :unit AND p.discarded_at IS NULL
      AND (p.planned_at AT TIME ZONE 'Asia/Jakarta')::date < :today
      AND NOT EXISTS (
          SELECT 1 FROM app.publications x
          WHERE x.social_post_id = p.id AND x.status IN ('PUBLISHED', 'REMOVED')
      )
    ORDER BY p.planned_at, p.id
    """
)

# No row for a unit that never wrote a post: the calendar is not used there, so its being empty is no news.
_CALENDAR = text(
    """
    SELECT max(day) FILTER (WHERE day < :today) AS last_planned,
           min(day) FILTER (WHERE day >= :today) AS next_planned
    FROM (
        SELECT CASE WHEN discarded_at IS NULL THEN (planned_at AT TIME ZONE 'Asia/Jakarta')::date END AS day
        FROM app.social_posts WHERE business_unit_id = :unit
    ) posts
    HAVING count(*) > 0
    """
)


async def missed_posts(session: AsyncSession, unit: uuid.UUID, today: date) -> list[MissedPostFact]:
    rows = await session.execute(_MISSED, {"unit": unit, "today": today})
    return [MissedPostFact(unit, row.id, row.title, row.planned_on, today) for row in rows]


async def calendar(session: AsyncSession, unit: uuid.UUID, today: date) -> list[CalendarFact]:
    rows = await session.execute(_CALENDAR, {"unit": unit, "today": today})
    return [CalendarFact(unit, row.last_planned, row.next_planned, today) for row in rows]
