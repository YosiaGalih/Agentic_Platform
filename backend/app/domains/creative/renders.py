"""Render requests of a creative project (docs/phase-2/DESIGN.md sections 5.2, 5.3 and 8).

A render turns one storyboard version into the next version of the project's output. The API checks and
queues it here; the media worker renders it in the sandbox, runs QA and records how it ended
(``app.domains.media.render``).

* Requesting needs ``creative.edit`` and ``assets.read`` in the project's unit (as writing a storyboard does:
  the errors describe the selected assets) and an ``Idempotency-Key``. A retry with the same key and request
  returns the same render, whatever happened to it since; the same key with another request is a 409
  ``IDEMPOTENCY_KEY_REUSED``.
* One render at a time per project (409 ``RENDER_ALREADY_ACTIVE``); a partial unique index backs the check.
* The storyboard is checked again against the catalog as it is now: an asset archived, rejected or taken out
  of the selection since the storyboard was written is a 409 ``STORYBOARD_INVALID`` naming the scene
  (``inputs_too_large`` included). The media worker checks once more when the render starts.
* The project's content must not be finalized; ``PLANNED`` and ``REVIEW`` go to ``EDITING``, which stays
  ``EDITING``. Requesting a render from ``REVIEW`` does not start a revision round (a decision does,
  Task 14), and if that render fails the project goes back to ``REVIEW`` (the version under review is still
  undecided). The render's profile is the storyboard's.
* The API's database role may only insert a QUEUED render with nothing the worker finds out (grant and
  restrictive policy): how a render ends is the worker's to say.
* Reading needs ``creative.read``; renders are listed newest first.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, ValidationFailed
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.agents.ratings import Verdict, record_action
from app.domains.assets.uploads import IDEMPOTENCY_KEY
from app.domains.assets.views import user_names
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.creative.catalog import load_catalog
from app.domains.creative.projects import (
    ProjectView,
    changeable_project,
    project_event,
    project_views,
    require_open_content,
    require_permission,
    visible_project,
)
from app.domains.creative.status import ProjectStatus, parse_status, require_transition
from app.domains.creative.storyboard import StoryboardSpec, validate_storyboard
from app.domains.creative.storyboards import stored_spec
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.media.jobs import MediaJobKind, enqueue_media_job
from app.domains.media.limits import MediaLimits
from app.infrastructure.models import AssetVersion, CreativeProject, RenderJob, Storyboard

MAX_PAGE_SIZE = 100


class RenderStatus(StrEnum):
    QUEUED = "QUEUED"  # requested, waiting for the media worker
    RENDERING = "RENDERING"  # the sandbox renders the storyboard
    QA = "QA"  # the sandbox checks the output and makes its previews
    SUCCEEDED = "SUCCEEDED"  # a new version of the project's output
    QA_FAILED = "QA_FAILED"  # the output failed automatic QA: no version
    FAILED = "FAILED"  # the render could not be made (failure_code says why): no version


ACTIVE_RENDER = frozenset({RenderStatus.QUEUED, RenderStatus.RENDERING, RenderStatus.QA})
ACTIVE_RENDER_VALUES = tuple(sorted(status.value for status in ACTIVE_RENDER))
# Where a render may be requested from (QA: a render is already active; APPROVED, DELIVERED: reopen first).
RENDERABLE = frozenset({ProjectStatus.PLANNED, ProjectStatus.EDITING, ProjectStatus.REVIEW})


@dataclass(frozen=True, slots=True)
class RenderView:
    id: uuid.UUID
    project_id: uuid.UUID
    business_unit_id: uuid.UUID
    storyboard_id: uuid.UUID
    storyboard_version: int
    profile: str
    status: str
    failure_code: str | None
    qa_report: dict[str, Any] | None  # as the media worker validated it (app.media_sandbox.qa.QaReport)
    output_version_id: uuid.UUID | None
    output_version_number: int | None
    requested_by_id: uuid.UUID
    requested_by_name: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class RenderPage:
    items: list[RenderView]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class RenderRequested:
    render: RenderView
    project: ProjectView
    replayed: bool  # True: the key was used for this request before; nothing changed now


def render_fingerprint(project_id: uuid.UUID, storyboard_id: uuid.UUID) -> str:
    """SHA-256 of the normalized request: a key reused for another project or storyboard is a conflict."""
    payload = {"project_id": str(project_id), "storyboard_id": str(storyboard_id)}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def input_versions(spec: StoryboardSpec) -> list[uuid.UUID]:
    """Every asset version the storyboard uses, once each, in the order of first use (scenes, then music)."""
    used = [scene.asset_version_id for scene in spec.scenes]
    if spec.music is not None:
        used.append(spec.music.asset_version_id)
    return list(dict.fromkeys(used))


async def render_views(session: AsyncSession, renders: Sequence[RenderJob]) -> list[RenderView]:
    if not renders:
        return []
    names = await user_names(session, {render.requested_by for render in renders})
    storyboard_ids = {render.storyboard_id for render in renders}
    storyboards = await session.execute(
        select(Storyboard.id, Storyboard.version_number).where(Storyboard.id.in_(storyboard_ids))
    )
    storyboard_numbers = {row.id: row.version_number for row in storyboards}
    output_ids = {render.output_version_id for render in renders if render.output_version_id is not None}
    output_numbers: dict[uuid.UUID, int] = {}
    if output_ids:
        outputs = await session.execute(
            select(AssetVersion.id, AssetVersion.version_number).where(AssetVersion.id.in_(output_ids))
        )
        output_numbers = {row.id: row.version_number for row in outputs}
    return [
        RenderView(
            id=render.id,
            project_id=render.project_id,
            business_unit_id=render.business_unit_id,
            storyboard_id=render.storyboard_id,
            storyboard_version=storyboard_numbers[render.storyboard_id],
            profile=render.profile,
            status=render.status,
            failure_code=render.failure_code,
            qa_report=render.qa_report,
            output_version_id=render.output_version_id,
            output_version_number=None
            if render.output_version_id is None
            else output_numbers.get(render.output_version_id),
            requested_by_id=render.requested_by,
            requested_by_name=names.get(render.requested_by, ""),
            created_at=render.created_at,
            started_at=render.started_at,
            finished_at=render.finished_at,
            updated_at=render.updated_at,
        )
        for render in renders
    ]


def _already_active() -> Conflict:
    return Conflict(
        "A render of this project is already running. Wait for it to finish.", code="RENDER_ALREADY_ACTIVE"
    )


class RenderService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock, limits: MediaLimits) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._limits = limits

    # ------------------------------------------------------------------ reading
    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        *,
        limit: int,
        cursor: str | None,
    ) -> RenderPage:
        """Newest request first, ``limit`` at a time."""
        project = await visible_project(
            uow.session, principal, project_id, authorizer=self._authorizer, action="creative.render.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(RenderJob).where(RenderJob.project_id == project.id)
        if cursor:
            created_at, render_id = decode_cursor(cursor)
            statement = statement.where(
                tuple_(RenderJob.created_at, RenderJob.id) < tuple_(created_at, render_id)
            )
        statement = statement.order_by(RenderJob.created_at.desc(), RenderJob.id.desc()).limit(limit + 1)
        renders = list((await uow.session.execute(statement)).scalars())
        page = renders[:limit]
        next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if len(renders) > limit else None
        return RenderPage(items=await render_views(uow.session, page), next_cursor=next_cursor)

    async def get(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID, render_id: uuid.UUID
    ) -> RenderView:
        project = await visible_project(
            uow.session, principal, project_id, authorizer=self._authorizer, action="creative.render.get"
        )
        render = (
            await uow.session.execute(
                select(RenderJob).where(RenderJob.id == render_id, RenderJob.project_id == project.id)
            )
        ).scalar_one_or_none()
        if render is None:  # another project's render looks like a missing one
            raise NotFound()
        return (await render_views(uow.session, [render]))[0]

    # ------------------------------------------------------------------ requesting
    async def request(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        storyboard_id: uuid.UUID,
        idempotency_key: str,
    ) -> RenderRequested:
        if not IDEMPOTENCY_KEY.match(idempotency_key):
            raise ValidationFailed(field_errors=[FieldError(field="Idempotency-Key", code="invalid")])
        action = "creative.render.request"
        session = uow.session
        # The project row lock first: requests of one project (and their replays) happen one at a time.
        project = await changeable_project(
            session,
            principal,
            project_id,
            Permission.CREATIVE_EDIT,
            authorizer=self._authorizer,
            action=action,
        )
        await require_permission(
            principal, project, Permission.ASSETS_READ, authorizer=self._authorizer, action=action
        )
        fingerprint = render_fingerprint(project.id, storyboard_id)
        replay = await self._replay(session, principal, project, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        require_open_content(project)
        storyboard = (
            await session.execute(
                select(Storyboard).where(Storyboard.id == storyboard_id, Storyboard.project_id == project.id)
            )
        ).scalar_one_or_none()
        if storyboard is None:  # another project's storyboard looks like a missing one
            raise NotFound()
        if await self._active_render(session, project) is not None:
            raise _already_active()
        status = parse_status(project.status)
        if status not in RENDERABLE:
            raise Conflict(
                "The project cannot be rendered in its current status.", code="INVALID_PROJECT_TRANSITION"
            )
        spec = stored_spec(storyboard)
        if spec is None:
            raise Conflict(
                "This storyboard version no longer reads under the current rules. Save a new version and "
                "render that.",
                code="STORYBOARD_UNREADABLE",
            )
        catalog = await load_catalog(session, project, lock=True)
        checked = validate_storyboard(spec, catalog, project_id=project.id, limits=self._limits)

        now = self._clock.now()
        render = RenderJob(
            id=uuid.uuid4(),
            business_unit_id=project.business_unit_id,
            project_id=project.id,
            storyboard_id=storyboard.id,
            profile=storyboard.profile,
            status=RenderStatus.QUEUED.value,
            output_version_id=None,
            qa_report=None,
            tool_versions=None,
            failure_code=None,
            requested_by=principal.user_id,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            created_at=now,
            started_at=None,
            finished_at=None,
            updated_at=now,
        )
        try:
            async with session.begin_nested():
                session.add(render)
        except IntegrityError:
            # A concurrent request with the same key committed first (replay it, or refuse another body);
            # otherwise the one-active-render index refused a second render.
            replay = await self._replay(session, principal, project, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            if await self._active_render(session, project) is not None:
                raise _already_active() from None
            raise
        await enqueue_media_job(
            session,
            kind=MediaJobKind.RENDER,
            business_unit_id=project.business_unit_id,
            target_id=render.id,
            now=now,
        )
        status_from = project.status
        if status is not ProjectStatus.EDITING:
            require_transition(project.status, ProjectStatus.EDITING)
            project.status = ProjectStatus.EDITING.value
            project.version += 1
        project.updated_at = now
        await session.flush()
        uow.record(
            project_event(
                principal,
                project,
                "creative.render.requested",
                {
                    "render_job_id": str(render.id),
                    "storyboard_id": str(storyboard.id),
                    "storyboard_version": storyboard.version_number,
                    "profile": render.profile,
                    "total_duration_s": str(checked.total_duration_s),
                    "inputs": len(input_versions(spec)),
                    "input_bytes": checked.input_bytes,
                    "status_from": status_from,
                    "status_to": project.status,
                    "version": project.version,
                },
            )
        )
        await record_action(
            uow,
            principal,
            run_id=storyboard.created_by_run_id,
            tool_name="draft_storyboard",
            output_key="storyboard_id",
            object_id=storyboard.id,
            verdict=Verdict.USED,
            now=now,
        )
        return RenderRequested(
            render=(await render_views(session, [render]))[0],
            project=(await project_views(session, [project]))[0],
            replayed=False,
        )

    @staticmethod
    async def _active_render(session: AsyncSession, project: CreativeProject) -> uuid.UUID | None:
        return (
            await session.execute(
                select(RenderJob.id).where(
                    RenderJob.project_id == project.id, RenderJob.status.in_(ACTIVE_RENDER_VALUES)
                )
            )
        ).scalar_one_or_none()

    @staticmethod
    async def _replay(
        session: AsyncSession,
        principal: Principal,
        project: CreativeProject,
        idempotency_key: str,
        fingerprint: str,
    ) -> RenderRequested | None:
        existing = (
            await session.execute(
                select(RenderJob)
                .where(
                    RenderJob.requested_by == principal.user_id, RenderJob.idempotency_key == idempotency_key
                )
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if existing is None:
            return None
        if existing.request_fingerprint != fingerprint or existing.project_id != project.id:
            raise Conflict(
                "This Idempotency-Key was used for a different request.", code="IDEMPOTENCY_KEY_REUSED"
            )
        return RenderRequested(
            render=(await render_views(session, [existing]))[0],
            project=(await project_views(session, [project]))[0],
            replayed=True,
        )
