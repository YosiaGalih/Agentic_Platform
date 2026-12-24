"""Storyboard versions of a creative project (docs/phase-2/DESIGN.md section 5.2 step 3).

A version is immutable once written: there is no route to change one, and the API's database role may only
insert storyboards. Writing one needs ``creative.edit`` and ``assets.read`` in the project's unit (its
error codes tell what the selected assets are) and a project whose brief is approved and whose content is
not finalized. The first version plans the project (``BRIEF_APPROVED -> PLANNED``). Like brief versions,
the version number is the next one under the project row lock.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, NotFound
from app.core.logging import get_logger
from app.core.pagination import decode_number_cursor, encode_number_cursor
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
from app.domains.creative.storyboard import (
    StoryboardSpec,
    spec_document,
    storyboard_hash,
    validate_storyboard,
)
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.media.limits import MediaLimits
from app.infrastructure.models import CreativeProject, Storyboard

MAX_PAGE_SIZE = 100
log = get_logger("kbt.creative.storyboards")
# Statuses in which a new storyboard may be written (APPROVED and DELIVERED are finalized: reopen first).
PLANNABLE = frozenset(
    {
        ProjectStatus.BRIEF_APPROVED,
        ProjectStatus.PLANNED,
        ProjectStatus.EDITING,
        ProjectStatus.QA,
        ProjectStatus.REVIEW,
    }
)


@dataclass(frozen=True, slots=True)
class StoryboardView:
    id: uuid.UUID
    project_id: uuid.UUID
    business_unit_id: uuid.UUID
    version_number: int
    spec: StoryboardSpec | None  # None: the stored timeline no longer reads (see ``stored_spec``)
    spec_hash: str
    profile: str
    total_duration_s: Decimal
    created_by_id: uuid.UUID
    created_by_name: str
    created_by_run_id: uuid.UUID | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class StoryboardPage:
    items: list[StoryboardView]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class StoryboardCreated:
    storyboard: StoryboardView
    project: ProjectView


async def add_storyboard_version(
    session: AsyncSession,
    project: CreativeProject,
    spec: StoryboardSpec,
    *,
    author_id: uuid.UUID,
    run_id: uuid.UUID | None,
    now: datetime,
    limits: MediaLimits,
    lock_assets: bool,
) -> Storyboard:
    """Check ``spec`` against the project's catalog and store it as the next version. The caller holds the
    project row lock and has checked who may write (the API here; an agent's ``draft_storyboard`` tool call).

    ``lock_assets`` holds the catalog's assets ``FOR SHARE`` while the version is written (see
    ``load_catalog``). The agent worker cannot take that lock: it may not change assets, and PostgreSQL row
    locks need an UPDATE grant. Its drafts may therefore, in a narrow race, name an asset archived while they
    are written; a render request checks the catalog again, so such a draft is never rendered."""
    require_open_content(project)
    status = parse_status(project.status)
    if status is ProjectStatus.DRAFT:
        raise Conflict("Approve a brief before planning the video.", code="BRIEF_NOT_APPROVED")
    if status not in PLANNABLE:
        raise Conflict(
            "The project cannot be planned in its current status.", code="INVALID_PROJECT_TRANSITION"
        )
    catalog = await load_catalog(session, project, lock=lock_assets)
    checked = validate_storyboard(spec, catalog, project_id=project.id, limits=limits)
    newest = (
        await session.execute(
            select(func.max(Storyboard.version_number)).where(Storyboard.project_id == project.id)
        )
    ).scalar_one()
    storyboard = Storyboard(
        id=uuid.uuid4(),
        business_unit_id=project.business_unit_id,
        project_id=project.id,
        version_number=(newest or 0) + 1,
        spec=spec_document(spec),
        spec_hash=storyboard_hash(spec),
        profile=spec.profile.value,
        total_duration_seconds=checked.total_duration_s,
        created_by=author_id,
        created_by_run_id=run_id,
        created_at=now,
    )
    session.add(storyboard)
    if status is ProjectStatus.BRIEF_APPROVED:
        require_transition(status, ProjectStatus.PLANNED)
        project.status = ProjectStatus.PLANNED.value
        project.version += 1
    project.updated_at = now
    await session.flush()
    return storyboard


def storyboard_created_metadata(
    storyboard: Storyboard, *, project: CreativeProject, status_from: str
) -> dict[str, Any]:
    """What ``creative.storyboard.created`` records, whoever wrote the version: identifiers, numbers and
    statuses, never overlay text."""
    return {
        "storyboard_id": str(storyboard.id),
        "storyboard_version": storyboard.version_number,
        "spec_hash": storyboard.spec_hash,
        "scenes": len(storyboard.spec["scenes"]),
        "total_duration_s": str(storyboard.total_duration_seconds),
        "status_from": status_from,
        "status_to": project.status,
        "version": project.version,
    }


def stored_spec(storyboard: Storyboard) -> StoryboardSpec | None:
    """The version's timeline as stored, or None when it no longer reads under the current rules: it was
    valid when written, but the rules may tighten since (or the row be damaged). Such a version is still
    listed, so the others are, but it is neither opened nor rendered (``STORYBOARD_UNREADABLE``)."""
    try:
        return StoryboardSpec.model_validate(storyboard.spec)
    except ValidationError as exc:
        log.warning("storyboard_unreadable", storyboard_id=str(storyboard.id), errors=exc.error_count())
        return None


async def storyboard_views(session: AsyncSession, storyboards: Sequence[Storyboard]) -> list[StoryboardView]:
    names = await user_names(session, {storyboard.created_by for storyboard in storyboards})
    return [
        StoryboardView(
            id=storyboard.id,
            project_id=storyboard.project_id,
            business_unit_id=storyboard.business_unit_id,
            version_number=storyboard.version_number,
            spec=stored_spec(storyboard),
            spec_hash=storyboard.spec_hash,
            profile=storyboard.profile,
            total_duration_s=storyboard.total_duration_seconds,
            created_by_id=storyboard.created_by,
            created_by_name=names.get(storyboard.created_by, ""),
            created_by_run_id=storyboard.created_by_run_id,
            created_at=storyboard.created_at,
        )
        for storyboard in storyboards
    ]


class StoryboardService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock, limits: MediaLimits) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._limits = limits

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        *,
        limit: int,
        cursor: str | None,
    ) -> StoryboardPage:
        """Newest version first, ``limit`` at a time."""
        project = await visible_project(
            uow.session, principal, project_id, authorizer=self._authorizer, action="creative.storyboard.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(Storyboard).where(Storyboard.project_id == project.id)
        if cursor:
            statement = statement.where(Storyboard.version_number < decode_number_cursor(cursor))
        statement = statement.order_by(Storyboard.version_number.desc()).limit(limit + 1)
        storyboards = list((await uow.session.execute(statement)).scalars())
        page = storyboards[:limit]
        next_cursor = encode_number_cursor(page[-1].version_number) if len(storyboards) > limit else None
        return StoryboardPage(items=await storyboard_views(uow.session, page), next_cursor=next_cursor)

    async def get(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID, storyboard_id: uuid.UUID
    ) -> StoryboardView:
        project = await visible_project(
            uow.session, principal, project_id, authorizer=self._authorizer, action="creative.storyboard.get"
        )
        storyboard = (
            await uow.session.execute(
                select(Storyboard).where(Storyboard.id == storyboard_id, Storyboard.project_id == project.id)
            )
        ).scalar_one_or_none()
        if storyboard is None:  # a storyboard of another project looks like a missing one
            raise NotFound()
        return (await storyboard_views(uow.session, [storyboard]))[0]

    async def create(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID, spec: StoryboardSpec
    ) -> StoryboardCreated:
        action = "creative.storyboard.create"
        session = uow.session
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
        status_from = project.status
        storyboard = await add_storyboard_version(
            session,
            project,
            spec,
            author_id=principal.user_id,
            run_id=None,
            now=self._clock.now(),
            limits=self._limits,
            lock_assets=True,
        )
        uow.record(
            project_event(
                principal,
                project,
                "creative.storyboard.created",
                storyboard_created_metadata(storyboard, project=project, status_from=status_from),
            )
        )
        return StoryboardCreated(
            storyboard=(await storyboard_views(session, [storyboard]))[0],
            project=(await project_views(session, [project]))[0],
        )
