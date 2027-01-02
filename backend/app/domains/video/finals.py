"""A person says that a version is final (docs/phase-7/DESIGN.md sections 5.6 and 5.7), or opens a final video
again.

* The request says what the person looked at; without every promise nothing starts. A clip for marketplaces
  has one promise more and never gets music.
* The media worker makes the file and puts it in the library (``app.domains.media.video_final``). A final is a
  new file each time; opening a video again leaves the earlier file and everything made of it alone.
* It costs no AI, so it also works while the AI is paused. Asking twice makes one final: the first request
  moves the project on under its lock."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, ValidationFailed
from app.domains.assets.views import current_version, visible_asset
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.principal import Principal
from app.domains.media.jobs import MediaJobKind, enqueue_media_job
from app.domains.video import music
from app.domains.video.status import FinalStatus, ProjectStatus, VersionStatus
from app.domains.video.units import changeable_project, changeable_version
from app.domains.video.versions import (
    final_in_progress,
    is_simulated,
    project_event,
    require_free,
    touch,
    video_event,
)
from app.infrastructure.models import AssetVersion, VideoFinal, VideoProject, VideoVersion

_FINALIZE: Final = "stock.video.finalize"
STOCK: Final = "STOCK"  # the purpose of a clip for marketplaces
_MUSIC_FIELD: Final = "music_asset_id"
_MUSIC_CONFLICTS: Final = {
    music.UNAVAILABLE: "This sound cannot be used now.",
    music.RIGHTS_MISSING: "The right to use this music is not confirmed.",
}


@dataclass(frozen=True)
class NewFinal:
    watched: bool  # to the end
    nobody_elses: bool  # no brand, figure or face of others
    knows_ai: bool  # this is content made by AI and has to be labelled as such
    no_writing: bool = False  # marketplaces: no words and no logo
    music_asset_id: uuid.UUID | None = None


class FinalService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def finalize(
        self, uow: UnitOfWork, principal: Principal, version_id: uuid.UUID, new: NewFinal
    ) -> uuid.UUID:
        """Returns the project."""
        session, now = uow.session, self._clock.now()
        project, version = await changeable_version(
            session, principal, version_id, authorizer=self._authorizer, action=_FINALIZE
        )
        require_final_file(version)
        await require_free(session, project)
        stock = project.purpose == STOCK
        _check_promises(new, stock=stock)
        chosen = await self._music(session, principal, project, new.music_asset_id, stock=stock)
        touch(project, ProjectStatus.FINALIZING, now)
        await session.flush()  # the database takes a final only of a project that says so
        final = VideoFinal(
            id=uuid.uuid4(),
            business_unit_id=project.business_unit_id,
            project_id=project.id,
            version_id=version.id,
            music_version_id=None if chosen is None else chosen.id,
            status=FinalStatus.WORKING.value,
            failure_code=None,
            watched=True,
            nobody_elses=True,
            knows_ai=True,
            no_writing=True if stock else None,
            requested_by=principal.user_id,
            created_at=now,
            updated_at=now,
            finished_at=None,
        )
        session.add(final)
        await session.flush()
        await enqueue_media_job(
            session,
            kind=MediaJobKind.FINALIZE_VIDEO,
            business_unit_id=project.business_unit_id,
            target_id=final.id,
            now=now,
        )
        uow.record(
            video_event(
                project,
                version,
                "stock.video.finalize_requested",
                principal=principal,
                metadata={
                    "final_id": str(final.id),
                    "purpose": project.purpose,
                    "music_version_id": None if chosen is None else str(chosen.id),
                },
            )
        )
        return project.id

    async def reopen(self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID) -> uuid.UUID:
        """The video can be revised and made final again; the file in the library stays."""
        project = await changeable_project(
            uow.session, principal, project_id, authorizer=self._authorizer, action="stock.video.reopen"
        )
        if project.status == ProjectStatus.FINALIZING:
            raise final_in_progress()
        if project.status != ProjectStatus.FINAL:
            raise Conflict("This video is not final.", code="VIDEO_NOT_FINAL")
        touch(project, ProjectStatus.REVIEW, self._clock.now())
        uow.record(project_event(project, "stock.video.reopened", principal=principal))
        return project.id

    async def _music(
        self,
        session: AsyncSession,
        principal: Principal,
        project: VideoProject,
        asset_id: uuid.UUID | None,
        *,
        stock: bool,
    ) -> AssetVersion | None:
        if asset_id is None:
            return None
        if stock:
            raise _refused(_MUSIC_FIELD, "NOT_FOR_STOCK")
        try:
            asset = await visible_asset(
                session, principal, asset_id, authorizer=self._authorizer, action=_FINALIZE
            )
        except NotFound:
            asset = None
        if asset is None or asset.business_unit_id != project.business_unit_id:
            raise _refused(_MUSIC_FIELD, "NOT_FOUND")
        version = await current_version(session, asset)
        problem = music.music_problem(asset, version)
        if problem in _MUSIC_CONFLICTS:
            raise Conflict(_MUSIC_CONFLICTS[problem], code=problem)
        if problem is not None:
            raise _refused(_MUSIC_FIELD, problem)
        return version


def require_final_file(version: VideoVersion) -> None:
    """A finished version with its file."""
    if version.status != VersionStatus.READY:
        raise Conflict("Only a finished version can become final.", code="VERSION_NOT_READY")
    if version.storage_key is None:
        raise Conflict("The file of this version was removed; draw it again.", code="VERSION_FILE_REMOVED")


def _check_promises(new: NewFinal, *, stock: bool) -> None:
    promises = {"watched": new.watched, "nobody_elses": new.nobody_elses, "knows_ai": new.knows_ai}
    if stock:
        promises["no_writing"] = new.no_writing
    missing = [
        FieldError(field=name, code="MUST_BE_CONFIRMED") for name, kept in promises.items() if not kept
    ]
    if missing:
        raise ValidationFailed(field_errors=missing)


def _refused(field: str, code: str) -> ValidationFailed:
    return ValidationFailed(field_errors=[FieldError(field=field, code=code)])


@dataclass(frozen=True)
class FinalOrigin:
    for_stock: bool
    simulated: bool

    @property
    def for_sale(self) -> bool:
        return self.for_stock and not self.simulated


async def final_origins(session: AsyncSession, files: Sequence[uuid.UUID]) -> dict[uuid.UUID, FinalOrigin]:
    """What was made for what and with what, for those of these file versions that are finals."""
    if not files:
        return {}
    rows = await session.execute(
        select(AssetVersion.id, VideoProject.purpose, VideoVersion)
        .join(VideoFinal, VideoFinal.id == AssetVersion.video_final_id)
        .join(VideoVersion, VideoVersion.id == VideoFinal.version_id)
        .join(VideoProject, VideoProject.id == VideoVersion.project_id)
        .where(AssetVersion.id.in_(files))
    )
    return {
        file: FinalOrigin(for_stock=purpose == STOCK, simulated=is_simulated(version))
        for file, purpose, version in rows
    }


async def finals_not_for_sale(
    session: AsyncSession, files: Sequence[uuid.UUID]
) -> dict[uuid.UUID, FinalOrigin]:
    """The finals among these files that no marketplace may get, nor a render that shows one of them."""
    origins = await final_origins(session, files)
    return {file: origin for file, origin in origins.items() if not origin.for_sale}


async def lock_final(session: AsyncSession, final_id: uuid.UUID) -> VideoFinal:
    """For the media worker, after the project."""
    return (
        await session.execute(
            select(VideoFinal)
            .where(VideoFinal.id == final_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
