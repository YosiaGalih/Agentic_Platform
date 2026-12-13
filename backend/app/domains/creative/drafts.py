"""Drafts an agent run writes into the creative project of its task (docs/phase-2/DESIGN.md section 11).

The orchestrator's ``draft_creative_brief`` and ``draft_storyboard`` tools write through here. The project is
the one linked to the run's task, found by the server: the model never names a project or a business unit.
The worker has already checked the requester's permissions in the run's unit; what a draft may contain and
when it may be written are the API's rules (``validate_brief``, ``add_brief_version``,
``add_storyboard_version``). Every version written here records the run.

Drafts are written only while the project is a draft in progress (``DRAFTABLE``; storyboards ``PLANNABLE``):
never while it is generating, never once it is approved or delivered. The database holds the agent worker's
role to the same rules: restrictive INSERT policies admit only unapproved drafts of a run into projects open
to them, ``creative_projects_agent_drafts_only`` keeps its updates and row locks on draftable projects, and
the trigger ``trg_creative_projects_guard`` lets it move a project only from BRIEF_APPROVED to PLANNED.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_DOWN
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict
from app.core.text import strip_invisible
from app.domains.creative.briefs import BriefContent, add_brief_version, validate_brief
from app.domains.creative.catalog import CatalogEntry, load_catalog
from app.domains.creative.projects import MAX_SELECTED_ASSETS, require_open_content
from app.domains.creative.status import ProjectStatus, parse_status
from app.domains.creative.storyboard import HUNDREDTH, StoryboardSpec, unusable_reason
from app.domains.creative.storyboards import add_storyboard_version
from app.domains.media.limits import MediaLimits
from app.infrastructure.models import CreativeBrief, CreativeProject, Storyboard

CATALOG_TITLE_MAX_LENGTH = 80

DRAFTABLE = frozenset(
    {
        ProjectStatus.DRAFT,
        ProjectStatus.BRIEF_APPROVED,
        ProjectStatus.PLANNED,
        ProjectStatus.EDITING,
        ProjectStatus.QA,
        ProjectStatus.REVIEW,
    }
)


@dataclass(frozen=True, slots=True)
class DraftedBrief:
    brief: CreativeBrief
    project: CreativeProject


@dataclass(frozen=True, slots=True)
class DraftedStoryboard:
    storyboard: Storyboard
    project: CreativeProject
    status_from: str


def _require_draftable(project: CreativeProject) -> None:
    require_open_content(project)  # approved, delivered or unknown: PROJECT_FINALIZED
    if parse_status(project.status) not in DRAFTABLE:
        raise Conflict(
            "Nothing can be drafted while the project is in this status.", code="INVALID_PROJECT_TRANSITION"
        )


async def task_project(
    session: AsyncSession, *, task_id: uuid.UUID, business_unit_id: uuid.UUID
) -> CreativeProject:
    """The creative project of the task, its row locked (lock order: the project row, then what it owns),
    when drafts may be written into it."""
    statement = select(CreativeProject).where(
        CreativeProject.task_id == task_id, CreativeProject.business_unit_id == business_unit_id
    )
    locked = (
        await session.execute(
            statement.with_for_update(key_share=True).execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if locked is not None:
        _require_draftable(locked)
        return locked
    # No project, or one the agent worker's row-level security hides from row locks: tell which.
    project = (
        await session.execute(statement.execution_options(populate_existing=True))
    ).scalar_one_or_none()
    if project is None:
        raise Conflict("The task has no creative project.", code="NO_CREATIVE_PROJECT")
    _require_draftable(project)
    # It could not be locked a moment ago and can be drafted in now: it was reopened meanwhile.
    raise Conflict("The project changed while the draft was being written.", code="PROJECT_CHANGED")


async def draft_brief(
    session: AsyncSession,
    *,
    task_id: uuid.UUID,
    business_unit_id: uuid.UUID,
    content: BriefContent,
    author_id: uuid.UUID,
    run_id: uuid.UUID,
    now: datetime,
) -> DraftedBrief:
    """A new DRAFT version of the brief of the task's project; a person approves it (or not) later."""
    content = validate_brief(content)
    project = await task_project(session, task_id=task_id, business_unit_id=business_unit_id)
    brief = await add_brief_version(session, project, content, author_id=author_id, run_id=run_id, now=now)
    return DraftedBrief(brief=brief, project=project)


async def draft_storyboard(
    session: AsyncSession,
    *,
    task_id: uuid.UUID,
    business_unit_id: uuid.UUID,
    spec: StoryboardSpec,
    author_id: uuid.UUID,
    run_id: uuid.UUID,
    now: datetime,
    limits: MediaLimits,
) -> DraftedStoryboard:
    """A new storyboard version of the task's project, checked against its catalog like the API's. The first
    one plans the project (``BRIEF_APPROVED -> PLANNED``). The assets are not locked: see
    ``add_storyboard_version``."""
    project = await task_project(session, task_id=task_id, business_unit_id=business_unit_id)
    status_from = project.status
    storyboard = await add_storyboard_version(
        session,
        project,
        spec,
        author_id=author_id,
        run_id=run_id,
        now=now,
        limits=limits,
        lock_assets=False,
    )
    return DraftedStoryboard(storyboard=storyboard, project=project, status_from=status_from)


# ---------------------------------------------------------------------- what the agent is shown
async def agent_context(
    session: AsyncSession, *, task_id: uuid.UUID, business_unit_id: uuid.UUID, with_catalog: bool
) -> dict[str, Any]:
    """What an agent run on the task is shown of its creative project (section 11), frozen into the run's
    input snapshot: the project, its current brief (the approved one, else the newest draft) and, when
    ``with_catalog``, the selected assets a storyboard can use now (version id, kind, title, duration and
    display size, nothing else). All of it is untrusted user text, invisible characters removed; the prompt
    labels it as data."""
    project = (
        await session.execute(
            select(CreativeProject).where(
                CreativeProject.task_id == task_id, CreativeProject.business_unit_id == business_unit_id
            )
        )
    ).scalar_one_or_none()
    if project is None:
        return {"creative_project": None, "asset_catalog": []}
    brief_query = select(CreativeBrief).where(CreativeBrief.project_id == project.id)
    if project.approved_brief_id is not None:
        brief_query = brief_query.where(CreativeBrief.id == project.approved_brief_id)
    brief = (
        await session.execute(brief_query.order_by(CreativeBrief.version_number.desc()).limit(1))
    ).scalar_one_or_none()
    catalog: list[dict[str, Any]] = []
    if with_catalog:
        entries = (await load_catalog(session, project)).values()
        catalog = [_catalog_entry(entry) for entry in entries if unusable_reason(entry, project.id) is None][
            :MAX_SELECTED_ASSETS
        ]
    return {
        "creative_project": {
            "id": str(project.id),
            "title": _line(project.title, 200),
            "description": _text(project.description, 4000),
            "status": project.status,
            "brief": None if brief is None else _brief(brief),
        },
        "asset_catalog": catalog,
    }


def _line(value: str, max_length: int) -> str:
    return strip_invisible(value, max_length=max_length, single_line=True)


def _text(value: str | None, max_length: int) -> str | None:
    return None if value is None else strip_invisible(value, max_length=max_length, single_line=False) or None


def _brief(brief: CreativeBrief) -> dict[str, Any]:
    return {
        "version_number": brief.version_number,
        "status": brief.status,
        "objective": _text(brief.objective, 1000),
        "audience": _line(brief.audience, 200),
        "key_messages": [_line(message, 200) for message in brief.key_messages],
        "target_duration_seconds": brief.target_duration_seconds,
        "profile": brief.profile,
        "style_notes": _text(brief.style_notes, 1000),
    }


def _catalog_entry(entry: CatalogEntry) -> dict[str, Any]:
    # Hundredths rounded down, as the storyboard check reads a clip's end: never past the decoded media.
    duration = None if entry.duration_s is None else entry.duration_s.quantize(HUNDREDTH, rounding=ROUND_DOWN)
    return {
        "version_id": str(entry.version_id),
        "kind": entry.kind,
        "title": _line(entry.title, CATALOG_TITLE_MAX_LENGTH),
        "duration_s": None if duration is None else str(duration),
        "display_width": entry.display_width,
        "display_height": entry.display_height,
    }
