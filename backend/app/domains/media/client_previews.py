"""Queueing a client preview (docs/phase-4/DESIGN.md section 5.11): a QUEUED row of
``client_video_previews`` and its ``RENDER_PREVIEW`` job, in the caller's transaction.

Three callers queue one: the media worker when it records a version of a studio project linked to a client
video (``RenderProcessor``), the API when a studio project that already has a version is linked to a video
(``ClientVideoService``), and the API when someone with ``creative.edit`` asks again for a preview that failed
(``PreviewService.retry``). This module is light on purpose: the API imports it, never the worker's processor.

At most one preview of a version is live (QUEUED or READY, a partial unique index): queueing another is a
no-op that returns None, so the three callers may race without making two. A FAILED one does not count, which
is how a retry makes a new one. The job names the preview (``target_id``), never the version.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.media.jobs import MediaJobKind, enqueue_media_job
from app.infrastructure.models import ClientProjectVideo


async def linked_video(session: AsyncSession, creative_project_id: uuid.UUID) -> uuid.UUID | None:
    """The client video a studio project is linked to, if any (a studio project has at most one)."""
    found = await session.scalar(
        select(ClientProjectVideo.id).where(ClientProjectVideo.creative_project_id == creative_project_id)
    )
    return found if isinstance(found, uuid.UUID) else None


async def queue_preview(
    session: AsyncSession,
    *,
    business_unit_id: uuid.UUID,
    client_video_id: uuid.UUID,
    asset_version_id: uuid.UUID,
    requested_by: uuid.UUID | None,
    now: datetime,
) -> uuid.UUID | None:
    """Queue a preview of the version for the video; returns its id, or None when the version already has a
    live one. ``requested_by`` is the person who asked (a retry); None when the system queued it."""
    preview_id = uuid.uuid4()
    inserted = await session.execute(
        text(
            "INSERT INTO app.client_video_previews (id, business_unit_id, client_video_id, asset_version_id, "
            "status, requested_by, created_at, updated_at) VALUES (:id, :unit, :video, :version, 'QUEUED', "
            ":requested_by, :now, :now) ON CONFLICT DO NOTHING RETURNING id"
        ),
        {
            "id": preview_id,
            "unit": business_unit_id,
            "video": client_video_id,
            "version": asset_version_id,
            "requested_by": requested_by,
            "now": now,
        },
    )
    if inserted.first() is None:
        return None
    await enqueue_media_job(
        session,
        kind=MediaJobKind.RENDER_PREVIEW,
        business_unit_id=business_unit_id,
        target_id=preview_id,
        now=now,
    )
    return preview_id


__all__ = ["linked_video", "queue_preview"]
