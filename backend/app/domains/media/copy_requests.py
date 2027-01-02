"""Queueing the copy of a photo or a video that goes out (docs/phase-8/DESIGN.md section 8,
docs/phase-10/DESIGN.md section 6): a QUEUED row of ``photo_copies`` and its ``COPY_PHOTO`` or
``COPY_VIDEO`` job, in the caller's transaction. Light on purpose: the API imports this module, never the
worker's processor (``app.domains.media.copies``).

At most one copy of a version of a file is live (QUEUED or READY, a partial unique index), so asking for
another is a no-op that returns None and two posts may ask at once. A FAILED one does not count: asking again
makes a new one."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.media.jobs import MediaJobKind, enqueue_media_job


async def queue_copy(
    session: AsyncSession,
    *,
    business_unit_id: uuid.UUID,
    asset_version_id: uuid.UUID,
    is_photo: bool,
    now: datetime,
) -> uuid.UUID | None:
    """Queue a copy of the version; returns its id, or None when the version already has a live one."""
    copy_id = uuid.uuid4()
    inserted = await session.execute(
        text(
            "INSERT INTO app.photo_copies (id, business_unit_id, asset_version_id, kind, status, created_at, "
            "updated_at) VALUES (:id, :unit, :version, :kind, 'QUEUED', :now, :now) ON CONFLICT DO NOTHING "
            "RETURNING id"
        ),
        {
            "id": copy_id,
            "unit": business_unit_id,
            "version": asset_version_id,
            "kind": "PHOTO" if is_photo else "VIDEO",
            "now": now,
        },
    )
    if inserted.first() is None:
        return None
    await enqueue_media_job(
        session,
        kind=MediaJobKind.COPY_PHOTO if is_photo else MediaJobKind.COPY_VIDEO,
        business_unit_id=business_unit_id,
        target_id=copy_id,
        now=now,
    )
    return copy_id


__all__ = ["queue_copy"]
