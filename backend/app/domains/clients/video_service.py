"""Linking a client video to its Creative Studio project (docs/phase-4/DESIGN.md section 5.5).

A Creative Operator of the Client Services unit (``creative.edit`` and ``clients.summary.read``) starts a
video's production in one of two ways:
* ``create_studio_project``: a new studio project in the video's unit, titled like the video, with a DRAFT
  brief made from the video title and the quote's scope (cut to the brief's field limits; the operator edits
  it before approving it);
* ``link_studio_project``: an existing studio project of the same unit that no video has yet.
Either needs an ``OPEN`` client project and the production gate (``gates.require_production``). A video links
one studio project and a studio project one video, once (409 ``ALREADY_LINKED``); a studio project of another
unit, or none, is 404. A studio project linked with a rendered current version gets that version's watermarked
preview queued in the same transaction (section 5.11; later versions are queued by the media worker as it
records them). Audit ``client.video.studio_linked`` names the ids, whether the project was created, the
override the gate used and the preview queued, if any.

``studio_link`` tells the studio whether one of its projects is linked (section 12: it asks "Permintaan
klien?" only then): to every reader of the project (``creative.read``), and with the client project, the
video and its revisions only to readers of client project summaries in the unit.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, NotFound
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.gates import require_production, video_for_studio_project
from app.domains.clients.project_service import ClientProjectService, ProjectView, project_event
from app.domains.clients.projects import PROJECT_RESOURCE_TYPE
from app.domains.clients.units import require_permission, visible
from app.domains.clients.videos import RevisionUsage, revision_usage
from app.domains.creative.briefs import (
    AUDIENCE_MAX_LENGTH,
    OBJECTIVE_MAX_LENGTH,
    BriefContent,
    add_brief_version,
    validate_brief,
)
from app.domains.creative.profiles import RenderProfile
from app.domains.creative.projects import NewProject, ProjectService, visible_project
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.media.client_previews import queue_preview
from app.infrastructure.models import (
    Asset,
    AssetVersion,
    Client,
    ClientOverride,
    ClientProject,
    ClientProjectVideo,
    ClientQuoteLine,
    ClientQuoteVersion,
    CreativeProject,
)

BRIEF_DURATION_SECONDS = 30  # a starting point the operator changes in the brief


@dataclass(frozen=True, slots=True)
class StudioClientLink:
    """Whether a studio project is linked to a client video; the rest only for client summary readers."""

    linked: bool
    client_project_id: uuid.UUID | None = None
    video_id: uuid.UUID | None = None
    code: str | None = None
    revisions: RevisionUsage | None = None


def _already_linked() -> Conflict:
    return Conflict("The video or the studio project is already linked.", code="ALREADY_LINKED")


class ClientVideoService:
    def __init__(
        self,
        *,
        authorizer: Authorizer,
        clock: Clock,
        projects: ClientProjectService,
        studio: ProjectService,
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._projects = projects
        self._studio = studio

    async def create_studio_project(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID, video_id: uuid.UUID
    ) -> ProjectView:
        session = uow.session
        project, video = await self._video(
            session, principal, project_id, video_id, "client.video.start_production"
        )
        if video.creative_project_id is not None:
            raise _already_linked()
        override = await require_production(uow, principal, video, project, now=self._clock.now())
        created = await self._studio.create(
            uow, principal, NewProject(business_unit_id=project.business_unit_id, title=video.title)
        )
        studio = await session.get(CreativeProject, created.id)
        if studio is None:  # pragma: no cover - made in this transaction
            raise NotFound()
        content = validate_brief(await _first_brief(session, project, video))
        await add_brief_version(
            session, studio, content, author_id=principal.user_id, run_id=None, now=self._clock.now()
        )
        await self._link(uow, principal, project, video, studio, created=True, override=override)
        return await self._projects.view(session, principal, project)

    async def link_studio_project(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        video_id: uuid.UUID,
        creative_project_id: uuid.UUID,
    ) -> ProjectView:
        session = uow.session
        project, video = await self._video(
            session, principal, project_id, video_id, "client.video.link_studio"
        )
        if video.creative_project_id is not None:
            raise _already_linked()
        studio = (
            await session.execute(
                select(CreativeProject)
                .where(
                    CreativeProject.id == creative_project_id,
                    CreativeProject.business_unit_id == project.business_unit_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if studio is None:
            raise NotFound()
        if await session.scalar(
            select(ClientProjectVideo.id).where(ClientProjectVideo.creative_project_id == studio.id)
        ):
            raise _already_linked()
        override = await require_production(uow, principal, video, project, now=self._clock.now())
        await self._link(uow, principal, project, video, studio, created=False, override=override)
        return await self._projects.view(session, principal, project)

    async def studio_link(
        self, uow: UnitOfWork, principal: Principal, creative_project_id: uuid.UUID
    ) -> StudioClientLink:
        session = uow.session
        studio = await visible_project(
            session,
            principal,
            creative_project_id,
            authorizer=self._authorizer,
            action="client.video.studio_link",
        )
        linked = await video_for_studio_project(session, studio.id)
        if linked is None:
            return StudioClientLink(linked=False)
        unit = linked.project.business_unit_id
        if not principal.can_in_business_unit(Permission.CLIENTS_SUMMARY_READ, unit):
            return StudioClientLink(linked=True)
        return StudioClientLink(
            linked=True,
            client_project_id=linked.project.id,
            video_id=linked.video.id,
            code=linked.video.code,
            revisions=await revision_usage(session, linked.video.id),
        )

    async def _video(
        self,
        session: AsyncSession,
        principal: Principal,
        project_id: uuid.UUID,
        video_id: uuid.UUID,
        action: str,
    ) -> tuple[ClientProject, ClientProjectVideo]:
        """The client project and its video, both locked (lock order: the client project, its video, then the
        studio project), when the principal may start studio work in the project's unit."""
        project = await visible(
            session,
            principal,
            ClientProject,
            project_id,
            Permission.CLIENTS_SUMMARY_READ,
            authorizer=self._authorizer,
            action=action,
            for_update=True,
        )
        await require_permission(
            principal,
            project,
            Permission.CREATIVE_EDIT,
            resource_type=PROJECT_RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )
        video = (
            await session.execute(
                select(ClientProjectVideo)
                .where(ClientProjectVideo.id == video_id, ClientProjectVideo.client_project_id == project.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if video is None:
            raise NotFound()
        return project, video

    async def _link(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project: ClientProject,
        video: ClientProjectVideo,
        studio: CreativeProject,
        *,
        created: bool,
        override: ClientOverride | None,
    ) -> None:
        session = uow.session
        now = self._clock.now()
        video.creative_project_id = studio.id
        video.linked_by = principal.user_id
        video.linked_at = now
        video.updated_at = now
        video.version += 1
        try:
            async with session.begin_nested():
                await session.flush()
        except IntegrityError:
            # Another video linked the same studio project at the same time.
            raise _already_linked() from None
        preview_id = None
        current = await _rendered_current_version(session, studio.id)
        if current is not None:
            preview_id = await queue_preview(
                session,
                business_unit_id=project.business_unit_id,
                client_video_id=video.id,
                asset_version_id=current,
                requested_by=None,
                now=now,
            )
        uow.record(
            project_event(
                principal,
                project,
                "client.video.studio_linked",
                {
                    "video_id": str(video.id),
                    "creative_project_id": str(studio.id),
                    "created": created,
                    "override_id": None if override is None else str(override.id),
                    "preview_id": None if preview_id is None else str(preview_id),
                },
            )
        )


async def _rendered_current_version(session: AsyncSession, studio_id: uuid.UUID) -> uuid.UUID | None:
    """The current version of the studio project's output, when it is a clean render (the only kind an output
    holds; checked all the same)."""
    found = await session.scalar(
        select(AssetVersion.id)
        .join(Asset, Asset.current_version_id == AssetVersion.id)
        .join(CreativeProject, CreativeProject.output_asset_id == Asset.id)
        .where(
            CreativeProject.id == studio_id,
            AssetVersion.render_job_id.is_not(None),
            AssetVersion.scan_status == "CLEAN",
        )
    )
    return found if isinstance(found, uuid.UUID) else None


async def _first_brief(
    session: AsyncSession, project: ClientProject, video: ClientProjectVideo
) -> BriefContent:
    """The DRAFT brief of a studio project made from the video: the video title and the quote's scope."""
    scope = await session.scalar(
        select(ClientQuoteVersion.scope)
        .join(ClientQuoteLine, ClientQuoteLine.version_id == ClientQuoteVersion.id)
        .where(ClientQuoteLine.id == video.source_quote_line_id)
    )
    client_name = await session.scalar(select(Client.display_name).where(Client.id == project.client_id))
    objective = video.title if not scope else f"{video.title}\n\n{scope}"
    return BriefContent(
        objective=objective[:OBJECTIVE_MAX_LENGTH].rstrip(),
        audience=(client_name or project.title)[:AUDIENCE_MAX_LENGTH].strip(),
        key_messages=(video.title,),
        target_duration_seconds=BRIEF_DURATION_SECONDS,
        profile=RenderProfile.LANDSCAPE_1080P.value,
    )


__all__ = ["ClientVideoService"]
