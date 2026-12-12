"""Delivery links of a creative project (docs/phase-2/DESIGN.md section 5.4).

A link stays in the database once made; whether it can still be redeemed follows from its row and the time.
``active_link`` is that rule, written once: Task 12 counts the links approving a version would revoke, and
Tasks 14 and 15 revoke them, cap them at 10 per project and redeem them with the same predicate.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import ColumnElement, and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.models import DeliveryLink


def active_link(now: datetime) -> ColumnElement[bool]:
    """A link that can still be redeemed at ``now``: not revoked, not locked, not expired, downloads left."""
    return and_(
        DeliveryLink.revoked_at.is_(None),
        DeliveryLink.locked_at.is_(None),
        DeliveryLink.expires_at > now,
        DeliveryLink.download_count < DeliveryLink.max_downloads,
    )


async def links_to_supersede(
    session: AsyncSession, project_id: uuid.UUID, version_id: uuid.UUID, now: datetime
) -> int:
    """How many of the project's active links lead to another version than ``version_id``: the links that
    approving ``version_id`` revokes (``SUPERSEDED``), as the approval dialog announces them."""
    count = await session.scalar(
        select(func.count())
        .select_from(DeliveryLink)
        .where(DeliveryLink.project_id == project_id, DeliveryLink.version_id != version_id, active_link(now))
    )
    return int(count or 0)


__all__ = ["active_link", "links_to_supersede"]
