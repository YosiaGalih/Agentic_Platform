"""What people see of a video: its versions with their scenes, what is still wrong with them, and their
cost."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.agents.guards import all_paused
from app.domains.assets.views import user_names
from app.domains.video.director.base import Call
from app.domains.video.director.scripted import ScriptedDirector
from app.domains.video.status import FAILURE_TEXT, RUNNING, WRITTEN, StepStatus, VersionStatus
from app.infrastructure.models import VideoProject, VideoScene, VideoStep, VideoStills, VideoVersion


class SceneState(StrEnum):
    WAITING = "WAITING"
    WRITING = "WRITING"  # also when it is written again
    WRITTEN = "WRITTEN"


class Review(StrEnum):
    """The look of the AI at the pictures of a version."""

    PENDING = "PENDING"
    DONE = "DONE"
    SKIPPED = "SKIPPED"  # it could not look: the video says so
    NOT_NEEDED = "NOT_NEEDED"  # no picture is new


@dataclass(frozen=True)
class SceneView:
    position: int
    state: SceneState
    description: str
    seconds: Decimal
    action: str  # against the version it revises
    source_position: int | None


@dataclass(frozen=True)
class NoteView:
    """Something that was seen and is still there. ``code`` None: the review of the AI said it."""

    scene: int
    note: str
    code: str | None


@dataclass(frozen=True)
class VersionView:
    id: uuid.UUID
    number: int
    base_number: int | None
    instruction: str | None
    instruction_position: int | None
    status: str
    resume_status: str | None
    failure_code: str | None
    failure_text: str | None
    can_cancel: bool
    can_retry: bool
    can_revise: bool
    simulated: bool
    scenes: tuple[SceneView, ...]
    notes: tuple[NoteView, ...]
    review: Review
    omitted: str | None  # what of the script did not fit
    cost_usd: Decimal  # running calls at the most they can cost
    duration_seconds: Decimal | None
    size_bytes: int | None
    requested_by_id: uuid.UUID
    requested_by_name: str
    created_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True)
class VideoDetail:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    title: str | None
    script: str
    purpose: str
    format: str
    seconds: int | None  # what was asked for
    status: str
    created_by_id: uuid.UUID
    created_by_name: str
    created_at: datetime
    updated_at: datetime
    ai_paused: bool  # by the Owner or an Administrator: nothing goes on until it is switched on
    versions: tuple[VersionView, ...]  # newest first


@dataclass(frozen=True)
class LatestVersion:
    id: uuid.UUID
    number: int
    status: str
    failure_code: str | None


@dataclass(frozen=True)
class VideoItem:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    title: str | None
    purpose: str
    format: str
    status: str
    created_by_id: uuid.UUID
    created_by_name: str
    created_at: datetime
    updated_at: datetime
    latest: LatestVersion


@dataclass(frozen=True)
class VideoPage:
    items: list[VideoItem]
    next_cursor: str | None


async def video_detail(session: AsyncSession, project: VideoProject) -> VideoDetail:
    versions = list(
        (
            await session.execute(
                select(VideoVersion)
                .where(VideoVersion.project_id == project.id)
                .order_by(VideoVersion.number.desc())
            )
        ).scalars()
    )
    ids = [version.id for version in versions]
    names = await user_names(session, {project.created_by, *(version.requested_by for version in versions)})
    numbers = {version.id: version.number for version in versions}
    scenes = await _scenes(session, ids)
    costs = await _costs(session, ids)
    findings = {
        row.version_id: row.findings
        for row in await session.execute(
            select(VideoStills.version_id, VideoStills.findings).where(VideoStills.version_id.in_(ids))
        )
    }
    looked = {
        row.version_id: Review.DONE if row.error_code is None else Review.SKIPPED
        for row in await session.execute(
            select(VideoStep.version_id, VideoStep.error_code).where(
                VideoStep.version_id.in_(ids),
                VideoStep.kind == Call.REVIEW.value,
                VideoStep.status == StepStatus.DONE.value,
            )
        )
    }
    return VideoDetail(
        id=project.id,
        business_unit_id=project.business_unit_id,
        title=project.title,
        script=project.script,
        purpose=project.purpose,
        format=project.format,
        seconds=project.requested_seconds,
        status=project.status,
        created_by_id=project.created_by,
        created_by_name=names.get(project.created_by, ""),
        created_at=project.created_at,
        updated_at=project.updated_at,
        ai_paused=await all_paused(session),
        versions=tuple(
            VersionView(
                id=version.id,
                number=version.number,
                base_number=None if version.base_version_id is None else numbers[version.base_version_id],
                instruction=version.instruction,
                instruction_position=version.instruction_position,
                status=version.status,
                resume_status=version.resume_status,
                failure_code=version.failure_code,
                failure_text=FAILURE_TEXT.get(version.failure_code or ""),
                can_cancel=version.status in RUNNING,
                can_retry=version.status == VersionStatus.FAILED and version.resume_status is not None,
                can_revise=may_be_revised(version),
                simulated=version.provider == ScriptedDirector.name,
                scenes=tuple(scenes[version.id]),
                notes=_notes(version, findings.get(version.id, ())),
                review=looked.get(version.id, _not_looked(version)),
                omitted=(version.plan or {}).get("omitted"),
                cost_usd=costs.get(version.id, Decimal(0)),
                duration_seconds=version.duration_seconds,
                size_bytes=version.size_bytes,
                requested_by_id=version.requested_by,
                requested_by_name=names.get(version.requested_by, ""),
                created_at=version.created_at,
                finished_at=version.finished_at,
            )
            for version in versions
        ),
    )


def may_be_revised(version: VideoVersion) -> bool:
    """A finished video, or one that could not be drawn: its scenes are paid for, and only a change of them
    can help."""
    return version.status == VersionStatus.READY or version.resume_status in WRITTEN


def _not_looked(version: VideoVersion) -> Review:
    return Review.PENDING if version.plan is None or version.review_positions else Review.NOT_NEEDED


async def _scenes(
    session: AsyncSession, versions: Sequence[uuid.UUID]
) -> Mapping[uuid.UUID, list[SceneView]]:
    found: defaultdict[uuid.UUID, list[SceneView]] = defaultdict(list)
    busy = {
        (row.version_id, row.position)
        for row in await session.execute(
            select(VideoStep.version_id, VideoStep.position).where(
                VideoStep.version_id.in_(versions),
                VideoStep.kind == Call.SCENE.value,
                VideoStep.status == StepStatus.RUNNING.value,
            )
        )
    }
    rows = await session.execute(
        select(
            VideoScene.version_id,
            VideoScene.position,
            VideoScene.description,
            VideoScene.seconds,
            VideoScene.action,
            VideoScene.source_position,
            VideoScene.data.is_not(None).label("written"),
        )
        .where(VideoScene.version_id.in_(versions))
        .order_by(VideoScene.position)
    )
    for row in rows:
        state = SceneState.WRITTEN if row.written else SceneState.WAITING
        if (row.version_id, row.position) in busy:
            state = SceneState.WRITING
        found[row.version_id].append(
            SceneView(row.position, state, row.description, row.seconds, row.action, row.source_position)
        )
    return found


async def _costs(session: AsyncSession, versions: Sequence[uuid.UUID]) -> dict[uuid.UUID, Decimal]:
    rows = await session.execute(
        text(
            "SELECT v.id, usage.spent + usage.held AS cost FROM app.video_versions v "
            "CROSS JOIN LATERAL app.video_version_usage(v.id) usage WHERE v.id = ANY(:ids)"
        ),
        {"ids": list(versions)},
    )
    return {row.id: Decimal(row.cost) for row in rows}


def _notes(version: VideoVersion, findings: Sequence[Mapping[str, object]]) -> tuple[NoteView, ...]:
    """The checks of the last pictures, and what the review saw in scenes that were not written again."""
    checked = [NoteView(int(str(item["scene"])), str(item["detail"]), str(item["code"])) for item in findings]
    seen = [
        NoteView(note["scene"], note["note"], None)
        for note in version.review_notes or ()
        if not note["rewritten"]
    ]
    return tuple(sorted(checked + seen, key=lambda note: note.scene))


async def video_items(session: AsyncSession, projects: Sequence[VideoProject]) -> list[VideoItem]:
    rows = await session.execute(
        select(
            VideoVersion.project_id,
            VideoVersion.id,
            VideoVersion.number,
            VideoVersion.status,
            VideoVersion.failure_code,
        )
        .where(VideoVersion.project_id.in_([project.id for project in projects]))
        .ext(distinct_on(VideoVersion.project_id))
        .order_by(VideoVersion.project_id, VideoVersion.number.desc())
    )
    latest = {row.project_id: LatestVersion(row.id, row.number, row.status, row.failure_code) for row in rows}
    names = await user_names(session, {project.created_by for project in projects})
    return [
        VideoItem(
            id=project.id,
            business_unit_id=project.business_unit_id,
            title=project.title,
            purpose=project.purpose,
            format=project.format,
            status=project.status,
            created_by_id=project.created_by,
            created_by_name=names.get(project.created_by, ""),
            created_at=project.created_at,
            updated_at=project.updated_at,
            latest=latest[project.id],
        )
        for project in projects
    ]
