"""What the hourly purge does with the files of automatic videos (docs/phase-7/DESIGN.md section 14).

The file of a version that never became final goes ``AFTER_FINAL`` after its video became final, or
``AFTER_LAST_CHANGE`` after anything last happened to the video; its stills go with it. The scenes stay, so a
person can have the version drawn again without any AI cost, and so does what the program found in the stills.
Never removed: the file behind a final video, the finals in the library, and the stills of a version that
stopped and can still go on.

One version at a time, under the locks of the project and the version: the file is deleted while a person who
wants to make it final waits, and what they are told then is what is true. A purge that dies in between
deletes the same file again and marks it then."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import and_, exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.domains.media.context import MediaContext
from app.domains.video.status import FinalStatus, ProjectStatus, VersionStatus
from app.domains.video.units import lock_version
from app.infrastructure.db import RlsContext
from app.infrastructure.models import VideoFinal, VideoProject, VideoStills, VideoVersion
from app.infrastructure.storage import BUCKETS

AFTER_FINAL: Final = timedelta(days=30)
AFTER_LAST_CHANGE: Final = timedelta(days=90)


async def removable(session: AsyncSession, now: datetime, *, limit: int) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """``(project, version)`` of the versions whose files have had their time, the longest unused first."""
    rows = await session.execute(
        select(VideoVersion.project_id, VideoVersion.id)
        .join(VideoProject, VideoProject.id == VideoVersion.project_id)
        .where(_has_its_time(now), _keeps_something())
        .order_by(VideoProject.updated_at, VideoVersion.id)
        .limit(limit)
    )
    return [(project_id, version_id) for project_id, version_id in rows]


async def remove(
    ctx: MediaContext, rls: RlsContext, project_id: uuid.UUID, version_id: uuid.UUID, now: datetime
) -> bool:
    """Remove what one version keeps; False when something happened to it meanwhile. Raises
    ``StorageUnavailable`` and changes nothing when storage does not answer."""
    async with ctx.database.session(rls=rls) as session:
        await lock_version(session, project_id, version_id)
        version = (
            await session.execute(
                select(VideoVersion)
                .join(VideoProject, VideoProject.id == VideoVersion.project_id)
                .where(VideoVersion.id == version_id, _has_its_time(now), _keeps_something())
            )
        ).scalar_one_or_none()
        if version is None:
            return False
        key = version.storage_key
        if key is not None:
            version.storage_key = None
            version.files_removed_at = version.updated_at = now
        await session.execute(
            update(VideoStills)
            .where(VideoStills.version_id == version_id)
            .values(image=None)
            .execution_options(synchronize_session=False)
        )
        await session.flush()
        if key is not None:
            await ctx.storage.delete(BUCKETS.media, key)
        await session.commit()
    return True


def _has_its_time(now: datetime) -> ColumnElement[bool]:
    return or_(
        and_(VideoProject.status == ProjectStatus.FINAL.value, VideoProject.updated_at < now - AFTER_FINAL),
        and_(
            VideoProject.status == ProjectStatus.REVIEW.value,
            VideoProject.updated_at < now - AFTER_LAST_CHANGE,
        ),
    )


def _keeps_something() -> ColumnElement[bool]:
    became_final = exists().where(
        VideoFinal.version_id == VideoVersion.id, VideoFinal.status != FinalStatus.FAILED.value
    )
    has_stills = exists().where(VideoStills.version_id == VideoVersion.id, VideoStills.image.is_not(None))
    return and_(
        or_(
            and_(
                VideoVersion.status == VersionStatus.READY.value,
                or_(VideoVersion.storage_key.is_not(None), has_stills),
            ),
            and_(VideoVersion.status == VersionStatus.CANCELLED.value, has_stills),
        ),
        ~became_final,
    )
