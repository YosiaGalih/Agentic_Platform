"""How a version moves on and how it ends, for the API and both workers. The caller holds the locks of
``units``."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict
from app.domains.agents.notifications import NotificationKind, notify
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.principal import Principal
from app.domains.media.jobs import MediaJobKind, enqueue_media_job
from app.domains.video.budget import version_cost
from app.domains.video.director.scripted import ScriptedDirector
from app.domains.video.status import (
    FAILURE_TEXT,
    FINISHED,
    RUNNING,
    Failure,
    ProjectStatus,
    StepStatus,
    VersionStatus,
    may_move,
)
from app.domains.video.units import RESOURCE
from app.infrastructure.models import VideoProject, VideoStep, VideoVersion


def is_simulated(version: VideoVersion) -> bool:
    """Made by the simulator: good for trying the application out, never sold and never published."""
    return version.provider == ScriptedDirector.name


def video_link(project_id: uuid.UUID) -> str:
    return f"/stock/videos/{project_id}"


def video_event(
    project: VideoProject,
    version: VideoVersion,
    action: str,
    *,
    principal: Principal | None = None,
    failure: str | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> AuditEvent:
    return project_event(
        project,
        action,
        principal=principal,
        failure=failure,
        metadata={"version_id": str(version.id), "version": version.number, **(metadata or {})},
    )


def project_event(
    project: VideoProject,
    action: str,
    *,
    principal: Principal | None = None,
    failure: str | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> AuditEvent:
    """Ids, numbers and fingerprints; never a word of a script or of a model."""
    return AuditEvent(
        action=action,
        resource_type=RESOURCE,
        resource_id=str(project.id),
        outcome=Outcome.SUCCESS if failure is None else Outcome.FAILED,
        actor_type=ActorType.SYSTEM if principal is None else ActorType.USER,
        actor_user_id=None if principal is None else principal.user_id,
        actor_session_id=None if principal is None else principal.session.id,
        business_unit_id=project.business_unit_id,
        reason_code=failure,
        metadata=dict(metadata or {}),
    )


def final_in_progress() -> Conflict:
    return Conflict("The final file of this video is still being made.", code="FINAL_IN_PROGRESS")


async def require_free(session: AsyncSession, project: VideoProject) -> None:
    """Nothing is being made of this video and it is not final. The caller holds the project's lock."""
    if project.status == ProjectStatus.FINALIZING:
        raise final_in_progress()
    if project.status == ProjectStatus.FINAL:
        raise Conflict("This video is final; open it again first.", code="VIDEO_IS_FINAL")
    running = await session.scalar(
        select(VideoVersion.id).where(
            VideoVersion.project_id == project.id, VideoVersion.status.in_(tuple(RUNNING))
        )
    )
    if running is not None:
        raise Conflict("A version of this video is still being made.", code="VERSION_IN_PROGRESS")


def new_step(
    version: VideoVersion, kind: str, now: datetime, *, position: int | None = None, round_: int = 1
) -> VideoStep:
    return VideoStep(
        id=uuid.uuid4(),
        business_unit_id=version.business_unit_id,
        version_id=version.id,
        kind=kind,
        position=position,
        round=round_,
        status=StepStatus.PENDING.value,
        attempts=0,
        feedback=None,
        refused_answer=None,
        run_after=now,
        locked_by=None,
        locked_until=None,
        lease_token=None,
        error_code=None,
        created_at=now,
        updated_at=now,
        finished_at=None,
    )


async def ask_for_drawing(session: AsyncSession, version: VideoVersion, now: datetime) -> None:
    """The work of the media worker in the state the version is in now."""
    kind = {
        VersionStatus.STILLS.value: MediaJobKind.DRAW_STILLS,
        VersionStatus.DRAWING.value: MediaJobKind.DRAW_VIDEO,
    }.get(version.status)
    if kind is not None:
        await enqueue_media_job(
            session, kind=kind, business_unit_id=version.business_unit_id, target_id=version.id, now=now
        )


async def move(session: AsyncSession, version: VideoVersion, after: VersionStatus, now: datetime) -> None:
    before = VersionStatus(version.status)
    if not may_move(before, after):
        raise ValueError(f"a version does not go from {before} to {after}")
    version.status = after.value
    version.updated_at = now
    version.finished_at = now if after in FINISHED else None
    version.version += 1
    await session.flush()
    await ask_for_drawing(session, version, now)


def touch(project: VideoProject, status: ProjectStatus, now: datetime) -> None:
    project.status = status.value
    project.updated_at = now
    project.version += 1


async def fail(
    uow: UnitOfWork,
    project: VideoProject,
    version: VideoVersion,
    code: Failure,
    now: datetime,
    *,
    detail: str | None = None,
) -> None:
    """The version stops where it is and can go on from there. ``detail`` is the exact code behind ``code``,
    for the audit trail."""
    stage = version.status
    version.resume_status = stage
    version.failure_code = code.value
    await move(uow.session, version, VersionStatus.FAILED, now)
    touch(project, ProjectStatus.REVIEW, now)
    cost = await version_cost(uow.session, version.id)
    await notify(
        uow.session,
        business_unit_id=project.business_unit_id,
        recipients=[version.requested_by],
        kind=NotificationKind.VIDEO_FAILED,
        title=f"Video berhenti (versi {version.number})",
        body=FAILURE_TEXT[code],
        link_path=video_link(project.id),
        now=now,
    )
    uow.record(
        video_event(
            project,
            version,
            "stock.video.failed",
            failure=code.value,
            metadata={"stage": stage, "cost_usd": str(cost)} | ({"detail": detail} if detail else {}),
        )
    )
