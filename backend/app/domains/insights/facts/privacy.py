"""Requests of people about their own data (docs/phase-10/DESIGN.md section 4). The scheduler, which counts
these too, may read which request is open and until when, and not whose it is (migration 0018)."""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.insights.rules import PrivacyRequestFact

_OPEN = text(
    """
    SELECT r.id, r.kind, CAST(timezone('Asia/Jakarta', r.due_at) AS date) AS due_on
    FROM app.privacy_requests r
    WHERE r.business_unit_id = :unit AND r.status = 'OPEN'
    ORDER BY r.due_at, r.id
    """
)


async def open_requests(session: AsyncSession, unit: uuid.UUID, today: date) -> list[PrivacyRequestFact]:
    rows = await session.execute(_OPEN, {"unit": unit})
    return [PrivacyRequestFact(unit, row.id, row.kind, row.due_on, today) for row in rows]
