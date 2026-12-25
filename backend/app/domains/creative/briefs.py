"""Versioned creative briefs (docs/phase-2/DESIGN.md section 5.2): what a video must achieve, for whom, with
which messages, how long and in which output profile.

* A brief version never changes once written; a change is a new version (1, 2, ...), numbered under the
  project's row lock. People write versions through the API; the orchestrator's ``draft_creative_brief`` tool
  (Task 10) writes them with ``add_brief_version`` and its run recorded.
* The content is validated here whoever wrote it (``validate_brief``): an agent's arguments are model output.
* Approving needs ``creative.approve`` (Owner, Administrator; no step-up, unlike approving a rendered version)
  and only the newest version can be approved, so nobody approves a version a newer draft has replaced. The
  first approval moves the project DRAFT -> BRIEF_APPROVED; a later one only changes which brief is current.
  An earlier approval stays in the history: its row keeps APPROVED, the approver and the time.
* An approved or delivered project's briefs do not change until it is reopened (``PROJECT_FINALIZED``).
* Audit: ``creative.brief.approved`` on the project (identifiers, numbers and statuses; never brief text).
  Writing a version is not audited (section 14); the row records its author and run.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, ValidationFailed
from app.core.pagination import decode_number_cursor, encode_number_cursor
from app.core.text import TextRejected, clean_multi_line, clean_single_line
from app.domains.agents.ratings import Verdict, record_action
from app.domains.assets.views import user_names
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.creative.profiles import RenderProfile
from app.domains.creative.projects import (
    ProjectView,
    changeable_project,
    project_event,
    project_views,
    require_open_content,
    visible_project,
)
from app.domains.creative.status import ProjectStatus, require_transition
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import CreativeBrief, CreativeProject

MAX_PAGE_SIZE = 100
OBJECTIVE_MAX_LENGTH = 1000
AUDIENCE_MAX_LENGTH = 200
KEY_MESSAGE_MAX_LENGTH = 200
MAX_KEY_MESSAGES = 5
STYLE_NOTES_MAX_LENGTH = 1000
MIN_DURATION_SECONDS = 5
MAX_DURATION_SECONDS = 180  # the longest render (section 6.3)


@dataclass(frozen=True)
class BriefContent:
    objective: str
    audience: str
    key_messages: tuple[str, ...]
    target_duration_seconds: int
    profile: str
    style_notes: str | None = None


@dataclass(frozen=True)
class BriefView:
    id: uuid.UUID
    project_id: uuid.UUID
    business_unit_id: uuid.UUID
    version_number: int
    content: BriefContent
    status: str
    created_by_id: uuid.UUID
    created_by_name: str
    created_by_run_id: uuid.UUID | None
    created_at: datetime
    approved_by_id: uuid.UUID | None
    approved_by_name: str | None
    approved_at: datetime | None


@dataclass(frozen=True)
class BriefPage:
    items: list[BriefView]
    next_cursor: str | None


@dataclass(frozen=True)
class BriefApproval:
    brief: BriefView
    project: ProjectView


def validate_brief(content: BriefContent) -> BriefContent:
    """The content cleaned (Unicode NFC, trimmed, blank notes as None) when every field is acceptable;
    otherwise every problem at once, as the API's field errors."""
    errors: list[FieldError] = []

    def single_line(field: str, value: str, max_length: int) -> str:
        try:
            return clean_single_line(value, max_length=max_length)
        except TextRejected as exc:
            errors.append(FieldError(field=field, code=exc.code))
            return value

    def multi_line(field: str, value: str, max_length: int) -> str:
        try:
            return clean_multi_line(value, max_length=max_length)
        except TextRejected as exc:
            errors.append(FieldError(field=field, code=exc.code))
            return value

    objective = multi_line("objective", content.objective, OBJECTIVE_MAX_LENGTH)
    if not objective:
        errors.append(FieldError(field="objective", code="too_short"))
    audience = single_line("audience", content.audience, AUDIENCE_MAX_LENGTH)
    if not content.key_messages:
        errors.append(FieldError(field="key_messages", code="too_short"))
    elif len(content.key_messages) > MAX_KEY_MESSAGES:
        errors.append(FieldError(field="key_messages", code="too_long"))
    messages = tuple(
        single_line(f"key_messages.{index}", message, KEY_MESSAGE_MAX_LENGTH)
        for index, message in enumerate(content.key_messages)
    )
    duration = content.target_duration_seconds
    if isinstance(duration, bool) or not MIN_DURATION_SECONDS <= duration <= MAX_DURATION_SECONDS:
        errors.append(FieldError(field="target_duration_seconds", code="out_of_range"))
    if content.profile not in {profile.value for profile in RenderProfile}:
        errors.append(FieldError(field="profile", code="unsupported"))
    notes = None
    if content.style_notes is not None:
        notes = multi_line("style_notes", content.style_notes, STYLE_NOTES_MAX_LENGTH) or None
    if errors:
        raise ValidationFailed(field_errors=errors)
    return replace(content, objective=objective, audience=audience, key_messages=messages, style_notes=notes)


async def add_brief_version(
    session: AsyncSession,
    project: CreativeProject,
    content: BriefContent,
    *,
    author_id: uuid.UUID,
    run_id: uuid.UUID | None,
    now: datetime,
) -> CreativeBrief:
    """Write the next version of the project's brief as a DRAFT. The caller has locked the project row,
    checked the author's permission and that the content may change, and validated ``content``."""
    newest = (
        await session.execute(
            select(func.max(CreativeBrief.version_number)).where(CreativeBrief.project_id == project.id)
        )
    ).scalar_one()
    brief = CreativeBrief(
        id=uuid.uuid4(),
        business_unit_id=project.business_unit_id,
        project_id=project.id,
        version_number=(newest or 0) + 1,
        objective=content.objective,
        audience=content.audience,
        key_messages=list(content.key_messages),
        target_duration_seconds=content.target_duration_seconds,
        profile=content.profile,
        style_notes=content.style_notes,
        status="DRAFT",
        created_by=author_id,
        created_by_run_id=run_id,
        created_at=now,
        approved_by=None,
        approved_at=None,
    )
    session.add(brief)
    project.updated_at = now
    await session.flush()
    return brief


async def brief_views(session: AsyncSession, briefs: Sequence[CreativeBrief]) -> list[BriefView]:
    people = {brief.created_by for brief in briefs} | {
        brief.approved_by for brief in briefs if brief.approved_by is not None
    }
    names = await user_names(session, people)
    return [
        BriefView(
            id=brief.id,
            project_id=brief.project_id,
            business_unit_id=brief.business_unit_id,
            version_number=brief.version_number,
            content=BriefContent(
                objective=brief.objective,
                audience=brief.audience,
                key_messages=tuple(brief.key_messages),
                target_duration_seconds=brief.target_duration_seconds,
                profile=brief.profile,
                style_notes=brief.style_notes,
            ),
            status=brief.status,
            created_by_id=brief.created_by,
            created_by_name=names.get(brief.created_by, ""),
            created_by_run_id=brief.created_by_run_id,
            created_at=brief.created_at,
            approved_by_id=brief.approved_by,
            approved_by_name=names.get(brief.approved_by) if brief.approved_by is not None else None,
            approved_at=brief.approved_at,
        )
        for brief in briefs
    ]


class BriefService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        *,
        limit: int,
        cursor: str | None,
    ) -> BriefPage:
        """Newest version first, ``limit`` at a time."""
        project = await visible_project(
            uow.session, principal, project_id, authorizer=self._authorizer, action="creative.brief.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(CreativeBrief).where(CreativeBrief.project_id == project.id)
        if cursor:
            statement = statement.where(CreativeBrief.version_number < decode_number_cursor(cursor))
        statement = statement.order_by(CreativeBrief.version_number.desc()).limit(limit + 1)
        briefs = list((await uow.session.execute(statement)).scalars())
        page = briefs[:limit]
        next_cursor = encode_number_cursor(page[-1].version_number) if len(briefs) > limit else None
        return BriefPage(items=await brief_views(uow.session, page), next_cursor=next_cursor)

    async def create_version(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID, content: BriefContent
    ) -> BriefView:
        content = validate_brief(content)
        project = await changeable_project(
            uow.session,
            principal,
            project_id,
            Permission.CREATIVE_EDIT,
            authorizer=self._authorizer,
            action="creative.brief.create",
        )
        require_open_content(project)
        brief = await add_brief_version(
            uow.session, project, content, author_id=principal.user_id, run_id=None, now=self._clock.now()
        )
        return (await brief_views(uow.session, [brief]))[0]

    async def approve(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID, brief_id: uuid.UUID
    ) -> BriefApproval:
        """Make the newest version the project's approved brief; approving it again changes nothing."""
        session = uow.session
        project = await changeable_project(
            session,
            principal,
            project_id,
            Permission.CREATIVE_APPROVE,
            authorizer=self._authorizer,
            action="creative.brief.approve",
        )
        require_open_content(project)
        brief = (
            await session.execute(
                select(CreativeBrief)
                .where(CreativeBrief.id == brief_id, CreativeBrief.project_id == project.id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if brief is None:  # a brief of another project looks like a missing one
            raise NotFound()
        if project.approved_brief_id != brief.id:
            newest = (
                await session.execute(
                    select(func.max(CreativeBrief.version_number)).where(
                        CreativeBrief.project_id == project.id
                    )
                )
            ).scalar_one()
            if brief.version_number != newest:
                raise Conflict(
                    "A newer version of the brief exists. Review and approve that one.",
                    code="BRIEF_NOT_LATEST",
                )
            await self._approve(uow, principal, project, brief)
        return BriefApproval(
            brief=(await brief_views(session, [brief]))[0],
            project=(await project_views(session, [project]))[0],
        )

    async def _approve(
        self, uow: UnitOfWork, principal: Principal, project: CreativeProject, brief: CreativeBrief
    ) -> None:
        now = self._clock.now()
        previous_brief, status_from = project.approved_brief_id, project.status
        brief.status = "APPROVED"
        brief.approved_by = principal.user_id
        brief.approved_at = now
        if project.status == ProjectStatus.DRAFT:
            require_transition(project.status, ProjectStatus.BRIEF_APPROVED)
            project.status = ProjectStatus.BRIEF_APPROVED.value
        project.approved_brief_id = brief.id
        project.version += 1
        project.updated_at = now
        await uow.session.flush()
        uow.record(
            project_event(
                principal,
                project,
                "creative.brief.approved",
                {
                    "brief_id": str(brief.id),
                    "brief_version": brief.version_number,
                    "previous_brief_id": str(previous_brief) if previous_brief else None,
                    "status_from": status_from,
                    "status_to": project.status,
                    "version": project.version,
                },
            )
        )
        await record_action(
            uow,
            principal,
            run_id=brief.created_by_run_id,
            tool_name="draft_creative_brief",
            output_key="brief_id",
            object_id=brief.id,
            verdict=Verdict.USED,
            now=now,
        )
