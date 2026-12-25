"""What rate cards and document profiles share (docs/phase-4/DESIGN.md sections 5.2 and 7): numbered versions
per unit, a draft that the Owner activates with a step-up, and one ``ACTIVE`` version per unit.

Making a version number and activating are serialised per unit and kind on a transaction-scoped advisory
lock, so two Owners at once neither share a number nor leave two versions active (the partial unique index
would refuse the second; the lock turns that into a wait).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict
from app.infrastructure.models import ClientDocumentProfile, ClientRateCard


class SettingsStatus(StrEnum):
    DRAFT = "DRAFT"
    ACTIVE = "ACTIVE"
    RETIRED = "RETIRED"


def locked_error() -> Conflict:
    """An active or retired version changes no more (the code names rate cards; profiles share it)."""
    return Conflict("An activated version cannot change. Make a new version.", code="RATE_CARD_LOCKED")


async def lock_unit_settings(session: AsyncSession, kind: str, business_unit_id: uuid.UUID) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"client-settings:{kind}:{business_unit_id}"},
    )


async def next_version_number[Row: (ClientRateCard, ClientDocumentProfile)](
    session: AsyncSession, model: type[Row], business_unit_id: uuid.UUID
) -> int:
    """The unit's next version number (callers hold ``lock_unit_settings``)."""
    highest = (
        await session.execute(
            select(func.max(model.version_number)).where(model.business_unit_id == business_unit_id)
        )
    ).scalar_one()
    return 1 if highest is None else int(highest) + 1


async def retire_active[Row: (ClientRateCard, ClientDocumentProfile)](
    session: AsyncSession, model: type[Row], business_unit_id: uuid.UUID, now: datetime
) -> uuid.UUID | None:
    """Retire the unit's active version, if any, and return its id (callers hold ``lock_unit_settings``)."""
    active = (
        await session.execute(
            select(model)
            .where(model.business_unit_id == business_unit_id, model.status == SettingsStatus.ACTIVE.value)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if active is None:
        return None
    active.status = SettingsStatus.RETIRED.value
    active.retired_at = now
    active.updated_at = now
    active.version += 1
    await session.flush()
    return active.id
