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
from app.domains.video.budget import own_limits
from app.domains.video.director.base import Call
from app.domains.video.status import (
    FAILURE_TEXT,
    FINAL_FAILURE_TEXT,
    RUNNING,
    WRITTEN,
    Failure,
    ProjectStatus,
    StepStatus,
    VersionStatus,
)
from app.domains.video.versions import is_simulated
from app.infrastructure.models import (
    Asset,
    AssetVersion,
    StockItem,
    VideoFinal,
    VideoProject,
    VideoScene,
    VideoStep,
    VideoStills,
    VideoVersion,
)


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
    can_finalize: bool
    can_redraw: bool
    file_removed: bool  # by retention; the scenes are kept
    renderer: str | None  # the drawing program of its video
    simulated: bool
    scenes: tuple[SceneView, ...]
    notes: tuple[NoteView, ...]
    review: Review
    omitted: str | None  # what of the script did not fit
    cost_usd: Decimal  # running calls at the most they can cost
    limit_usd: Decimal  # what it may cost altogether
    may_reach_usd: Decimal | None  # up to where the Owner may raise that, when it stopped for it
    duration_seconds: Decimal | None
    size_bytes: int | None
    requested_by_id: uuid.UUID
    requested_by_name: str
    created_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True)
class FinalView:
    """A version that a person called final, and the file that came of it."""

    id: uuid.UUID
    version_id: uuid.UUID
    version_number: int
    simulated: bool
    status: str
    failure_code: str | None
    failure_text: str | None
    asset_id: uuid.UUID | None
    asset_version_id: uuid.UUID | None
    asset_row_version: int | None  # what a decision on its rights has to name
    rights_status: str | None
    archived: bool
    stock_item_id: uuid.UUID | None
    music_asset_id: uuid.UUID | None
    music_title: str | None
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
    can_reopen: bool
    finals: tuple[FinalView, ...]  # newest first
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


@dataclass(frozen=True)
class SpendingLimits:
    """The settings: of a version without a limit of its own, and of all videos of a day."""

    version: Decimal
    daily: Decimal


async def video_detail(session: AsyncSession, project: VideoProject, limits: SpendingLimits) -> VideoDetail:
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
    finals = list(
        (
            await session.execute(
                select(VideoFinal)
                .where(VideoFinal.project_id == project.id)
                .order_by(VideoFinal.created_at.desc(), VideoFinal.id)
            )
        ).scalars()
    )
    names = await user_names(
        session,
        {project.created_by}
        | {version.requested_by for version in versions}
        | {final.requested_by for final in finals},
    )
    numbers = {version.id: version.number for version in versions}
    scenes = await _scenes(session, ids)
    costs = await _costs(session, ids)
    own = await own_limits(session, ids)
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
    # Nothing changes while a final file is made or once the video is final.
    is_open = project.status in (ProjectStatus.WORKING, ProjectStatus.REVIEW)
    idle = project.status == ProjectStatus.REVIEW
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
        can_reopen=project.status == ProjectStatus.FINAL,
        finals=await _finals(session, finals, {version.id: version for version in versions}, names),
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
                can_retry=(
                    is_open and version.status == VersionStatus.FAILED and version.resume_status is not None
                ),
                can_revise=is_open and may_be_revised(version),
                can_finalize=idle and version.status == VersionStatus.READY and not _file_removed(version),
                can_redraw=idle and version.status == VersionStatus.READY and _file_removed(version),
                file_removed=_file_removed(version),
                renderer=version.renderer,
                simulated=is_simulated(version),
                scenes=tuple(scenes[version.id]),
                notes=_notes(version, findings.get(version.id, ())),
                review=looked.get(version.id, _not_looked(version)),
                omitted=(version.plan or {}).get("omitted"),
                cost_usd=costs.get(version.id, Decimal(0)),
                limit_usd=own.get(version.id, limits.version),
                may_reach_usd=(
                    limits.daily
                    if is_open
                    and version.failure_code == Failure.VIDEO_BUDGET_EXCEEDED
                    and own.get(version.id, limits.version) < limits.daily
                    else None
                ),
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


def _file_removed(version: VideoVersion) -> bool:
    return version.files_removed_at is not None


async def _finals(
    session: AsyncSession,
    finals: Sequence[VideoFinal],
    versions: Mapping[uuid.UUID, VideoVersion],
    names: Mapping[uuid.UUID, str],
) -> tuple[FinalView, ...]:
    if not finals:
        return ()
    made = {
        row.video_final_id: row
        for row in await session.execute(
            select(
                AssetVersion.video_final_id,
                AssetVersion.id,
                AssetVersion.asset_id,
                Asset.version,
                Asset.rights_status,
                Asset.archived_at,
                StockItem.id.label("item_id"),
            )
            .join(Asset, Asset.id == AssetVersion.asset_id)
            .outerjoin(StockItem, StockItem.asset_version_id == AssetVersion.id)
            .where(AssetVersion.video_final_id.in_([final.id for final in finals]))
        )
    }
    music = {
        row.id: row
        for row in await session.execute(
            select(AssetVersion.id, AssetVersion.asset_id, Asset.title)
            .join(Asset, Asset.id == AssetVersion.asset_id)
            .where(AssetVersion.id.in_([final.music_version_id for final in finals]))
        )
    }
    views = []
    for final in finals:
        version, file = versions[final.version_id], made.get(final.id)
        sound = None if final.music_version_id is None else music.get(final.music_version_id)
        views.append(
            FinalView(
                id=final.id,
                version_id=version.id,
                version_number=version.number,
                simulated=is_simulated(version),
                status=final.status,
                failure_code=final.failure_code,
                failure_text=FINAL_FAILURE_TEXT.get(final.failure_code or ""),
                asset_id=None if file is None else file.asset_id,
                asset_version_id=None if file is None else file.id,
                asset_row_version=None if file is None else file.version,
                rights_status=None if file is None else file.rights_status,
                archived=file is not None and file.archived_at is not None,
                stock_item_id=None if file is None else file.item_id,
                music_asset_id=None if sound is None else sound.asset_id,
                music_title=None if sound is None else sound.title,
                requested_by_id=final.requested_by,
                requested_by_name=names.get(final.requested_by, ""),
                created_at=final.created_at,
                finished_at=final.finished_at,
            )
        )
    return tuple(views)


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
