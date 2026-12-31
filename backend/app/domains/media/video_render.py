"""The DRAW_STILLS and DRAW_VIDEO jobs of the media worker (docs/phase-7/DESIGN.md sections 5.1, 5.5 and 9).

The scenes of a version are data that was checked when it was written. The sandbox draws them: first a sheet
with three moments of every scene, which the program and the AI look at, then the video. The worker takes
neither on trust. It holds the reports against its own count of frames, scans the files, has the video probed,
decoded and measured in a second job, and stores it only then.

A video that was paid for never fails for being dark or for standing still: those measures are kept in its QA
report and decide nothing. A version that was cancelled meanwhile takes nothing, and a drawing that is still
running for it is stopped, because uploads and renders wait in the same queue."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, BinaryIO, Final, cast

from pydantic import ValidationError
from sqlalchemy import exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.agents.notifications import NotificationKind, notify
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.media import magic
from app.domains.media.context import MediaContext, all_units, unit_context
from app.domains.media.errors import LeaseLost, MediaRejected, SandboxResultInvalid, StorageUnreachable
from app.domains.media.jobs import ClaimedMediaJob, MediaJobKind, MediaJobStatus, finish, renew_lease
from app.domains.media.sandbox_jobs import (
    RESULT_SLACK_SECONDS,
    QaFailed,
    check_steps,
    copy_and_hash,
    head_of,
    judged_video,
    qa_wait_seconds,
    run_steps,
)
from app.domains.media.scanner import ScanKind
from app.domains.media.spool import SandboxRun, Workspace
from app.domains.video.budget import version_cost
from app.domains.video.content import content_of, document
from app.domains.video.director.base import Call
from app.domains.video.status import FINISHED, Failure, ProjectStatus, VersionStatus
from app.domains.video.units import lock_version
from app.domains.video.versions import fail, is_simulated, move, new_step, touch, video_event, video_link
from app.infrastructure.models import MediaJob, VideoProject, VideoStills, VideoVersion
from app.infrastructure.storage import BUCKETS, StorageUnavailable
from app.media_sandbox.protocol import (
    MAX_SCENE_DOCUMENT_BYTES,
    MAX_STILLS_BYTES,
    RENDER_OUTPUT,
    STILLS_OUTPUT,
    QaThresholds,
    RenderProfileName,
    SceneStillsStep,
    SceneVideoStep,
    StepResult,
)
from app.media_sandbox.qa import QaReport, boxes_of
from app.media_sandbox.render import OUTPUT_LIMIT_BYTES
from app.media_sandbox.scene import RENDERER
from app.media_sandbox.scene.model import Format, Purpose, SceneDocument, canonical_json
from app.media_sandbox.scene.timeline import FRAMES_PER_SECOND, timeline
from app.media_sandbox.scene_step import SceneStillsReport, SceneVideoReport

log = get_logger("app.media.video")

SCENES_INPUT: Final = "scenes.json"
VIDEO_PREFIX: Final = "videos"
VIDEO_NAME: Final = "video.mp4"
VIDEO_MIME: Final = "video/mp4"
STILLS_TIMEOUT_SECONDS: Final = 300
VIDEO_TIMEOUT_SECONDS: Final = 900
# How often a drawing that runs is checked against its version: somebody may have cancelled it.
WATCH_SECONDS = 3.0
STILLS_ROOM_BYTES: Final = MAX_SCENE_DOCUMENT_BYTES + 2 * MAX_STILLS_BYTES  # the sandbox's file and our copy
VIDEO_ROOM_BYTES: Final = MAX_SCENE_DOCUMENT_BYTES + 3 * OUTPUT_LIMIT_BYTES  # and the copy that is checked
STRANDED_BATCH: Final = 50
PROFILES: Final[Mapping[Format, RenderProfileName]] = {
    "vertical": "vertical_1080p",
    "landscape": "landscape_1080p",
    "square": "square_1080",
}
# Measured and kept, but no reason to fail: the person decides whether a video is too dark or too calm.
THRESHOLDS: Final = QaThresholds(black_max_pct=100, freeze_max_pct=100)
STAGES: Final[Mapping[MediaJobKind, VersionStatus]] = {
    MediaJobKind.DRAW_STILLS: VersionStatus.STILLS,
    MediaJobKind.DRAW_VIDEO: VersionStatus.DRAWING,
}
_TOO_HEAVY: Final = frozenset({"SCENE_TOO_COMPLEX", "SCENE_TIMEOUT"})


type Drawer = SceneStillsStep | SceneVideoStep


class DrawingOutcome(StrEnum):
    DONE = "DONE"
    FAILED = "FAILED"
    DROPPED = "DROPPED"  # cancelled, or no longer in the state the job is for


@dataclass(frozen=True)
class DrawingTarget:
    business_unit_id: uuid.UUID
    project_id: uuid.UUID
    version_id: uuid.UUID
    status: VersionStatus
    stored: bool = False  # the version has its video

    @property
    def key(self) -> str:
        return f"{VIDEO_PREFIX}/{self.business_unit_id}/{self.project_id}/{self.version_id}/{VIDEO_NAME}"


@dataclass(frozen=True)
class Drawing:
    """What the sandbox gets, and what it has to answer."""

    scenes: bytes
    scene_count: int
    profile: RenderProfileName
    frames: int

    @property
    def seconds(self) -> float:
        return round(self.frames / FRAMES_PER_SECOND, 3)


@dataclass(frozen=True)
class Sheet:
    image: bytes
    findings: list[dict[str, object]]


@dataclass(frozen=True)
class Video:
    """A video stored under its key, ready to be recorded."""

    renderer: str
    sha256: str
    size_bytes: int
    seconds: float
    qa_report: QaReport
    tool_versions: dict[str, str]


@dataclass(frozen=True)
class Failed:
    code: Failure
    detail: str | None = None  # the exact code, for the audit trail and the log
    qa_report: QaReport | None = None


type Result = Sheet | Video | Failed


@dataclass(frozen=True)
class DrawnVideo:
    """The worker's own copy of a drawn video, in the workspace of its checks."""

    workspace: Workspace
    handle: BinaryIO
    size: int
    sha256: str
    tool_versions: dict[str, str]


class NotWanted(Exception):
    """The version left the state it was being drawn in."""


# ---------------------------------------------------------------- what the sandbox gets and answers
def drawing_of(scenes: SceneDocument) -> Drawing:
    return Drawing(
        scenes=canonical_json(scenes),
        scene_count=len(scenes.scenes),
        profile=PROFILES[scenes.format],
        frames=timeline(scenes.scenes).frame_count,
    )


def _failure_of(error: MediaRejected) -> Failed:
    code = Failure.DRAWING_TOO_HEAVY if error.code in _TOO_HEAVY else Failure.DRAWING_FAILED
    return Failed(code, error.code, error.report if isinstance(error, QaFailed) else None)


def drawn_report[R: SceneVideoReport](step: StepResult, report: type[R], drawing: Drawing) -> R:
    """The report of a drawing step that succeeded, held against what was asked for."""
    if not step.ok:
        raise MediaRejected(step.code)
    try:
        found = report.model_validate(step.report)
    except ValidationError:
        raise SandboxResultInvalid("a drawing report does not follow the protocol") from None
    if (found.renderer, found.frames, found.seconds) != (RENDERER, drawing.frames, drawing.seconds):
        raise SandboxResultInvalid("a drawing is not the one that was asked for")
    return found


def sheet_of(run: SandboxRun, drawing: Drawing) -> Sheet:
    [step] = run.result.steps
    report = drawn_report(step, SceneStillsReport, drawing)
    if [scene.index for scene in report.scenes] != list(range(drawing.scene_count)):
        raise SandboxResultInvalid("the stills do not show every scene once")
    output = run.outputs[STILLS_OUTPUT]
    output.handle.seek(0)
    image = output.handle.read(MAX_STILLS_BYTES + 1)
    output.handle.seek(0)
    if len(image) > MAX_STILLS_BYTES:
        raise SandboxResultInvalid("stills.jpg is too large")
    if magic.sniff(image) != "jpeg" or magic.has_markup(image):
        raise SandboxResultInvalid("stills.jpg is not a JPEG file")
    findings: list[dict[str, object]] = [
        {"scene": scene.index + 1, **finding.model_dump()}
        for scene in report.scenes
        for finding in scene.findings
    ]
    return Sheet(image, findings)


# ---------------------------------------------------------------- the jobs
class VideoRenderProcessor:
    def __init__(self, ctx: MediaContext) -> None:
        self.ctx = ctx

    async def stills(self, job: ClaimedMediaJob) -> DrawingOutcome:
        """One DRAW_STILLS job. Raises ``TransientMediaError`` (retry), ``LeaseLost`` (stop), or anything
        else for a bug (the worker buries the job)."""
        return await self._handle(job, self._draw_stills)

    async def video(self, job: ClaimedMediaJob) -> DrawingOutcome:
        """One DRAW_VIDEO job, like ``stills``."""
        return await self._handle(job, self._draw_video)

    async def fail(
        self, *, business_unit_id: uuid.UUID, version_id: uuid.UUID, kind: MediaJobKind, code: str
    ) -> bool:
        """Fail a version whose drawing job is dead; "Coba lagi" draws again. True when the version was still
        waiting for that job."""
        target = await self._load(business_unit_id, version_id)
        if target is None or target.status is not STAGES[kind]:
            return False
        async with self.ctx.database.session(rls=unit_context(business_unit_id)) as session:
            uow = UnitOfWork(session, self.ctx.audit)
            recorded = await self._apply(uow, target, Failed(Failure(code)))
            await uow.commit()
        log.warning("video_drawing_dead", version_id=str(version_id), code=code, applied=recorded)
        await self._discard_unless_taken(target)
        return recorded

    async def stranded(
        self, *, limit: int = STRANDED_BATCH
    ) -> list[tuple[uuid.UUID, uuid.UUID, MediaJobKind]]:
        """Versions that wait for a drawing no job will make (it died and the failure did not follow). A
        version enters such a state together with its job, in one transaction."""
        rls = await all_units(self.ctx.database)
        if rls is None:
            return []
        found: list[tuple[uuid.UUID, uuid.UUID, MediaJobKind]] = []
        async with self.ctx.database.session(rls=rls) as session:
            for kind, stage in STAGES.items():
                live_job = exists().where(
                    MediaJob.kind == kind.value,
                    MediaJob.target_id == VideoVersion.id,
                    MediaJob.status.in_((MediaJobStatus.QUEUED.value, MediaJobStatus.RUNNING.value)),
                )
                rows = await session.execute(
                    select(VideoVersion.business_unit_id, VideoVersion.id)
                    .where(VideoVersion.status == stage.value, ~live_job)
                    .order_by(VideoVersion.updated_at)
                    .limit(limit)
                )
                found += [(unit_id, version_id, kind) for unit_id, version_id in rows]
        return found

    # ---------------------------------------------------------------- one job
    async def _handle(
        self,
        job: ClaimedMediaJob,
        draw: Callable[[ClaimedMediaJob, DrawingTarget], Awaitable[Sheet | Video]],
    ) -> DrawingOutcome:
        if job.business_unit_id is None or job.target_id is None:
            raise ValueError(f"a {job.kind.value} job names its business unit and its version")
        target = await self._load(job.business_unit_id, job.target_id)
        result = None
        if target is not None and target.status is STAGES[job.kind]:
            result = await self._result(job, target, draw)
        try:
            recorded = await self._record(job, job.business_unit_id, target, result)
        finally:
            if target is not None and job.kind is MediaJobKind.DRAW_VIDEO:
                await self._discard_unless_taken(target)
        if not recorded:
            outcome = DrawingOutcome.DROPPED
        else:
            outcome = DrawingOutcome.FAILED if isinstance(result, Failed) else DrawingOutcome.DONE
        log.info(
            "video_drawing_done",
            version_id=str(job.target_id),
            kind=job.kind.value,
            outcome=outcome.value,
            code=result.detail if isinstance(result, Failed) else None,
        )
        return outcome

    async def _result(
        self,
        job: ClaimedMediaJob,
        target: DrawingTarget,
        draw: Callable[[ClaimedMediaJob, DrawingTarget], Awaitable[Sheet | Video]],
    ) -> Result | None:
        try:
            return await draw(job, target)
        except NotWanted:
            log.info("video_drawing_stopped", version_id=str(target.version_id), kind=job.kind.value)
            return None
        except MediaRejected as exc:
            if isinstance(exc, SandboxResultInvalid):
                # A sandbox that breaks the protocol may be compromised: worth an operator's attention.
                log.error("sandbox_result_invalid", version_id=str(target.version_id), detail=exc.detail)
            return _failure_of(exc)

    async def _load(self, business_unit_id: uuid.UUID, version_id: uuid.UUID) -> DrawingTarget | None:
        async with self.ctx.database.session(rls=unit_context(business_unit_id)) as session:
            row = (
                await session.execute(
                    select(VideoVersion.project_id, VideoVersion.status, VideoVersion.storage_key).where(
                        VideoVersion.id == version_id
                    )
                )
            ).one_or_none()
        if row is None:
            return None
        return DrawingTarget(
            business_unit_id,
            row.project_id,
            version_id,
            VersionStatus(row.status),
            stored=row.storage_key is not None,
        )

    # ---------------------------------------------------------------- drawing
    async def _drawing(self, target: DrawingTarget) -> Drawing:
        async with self.ctx.database.session(rls=unit_context(target.business_unit_id)) as session:
            project = await session.get_one(VideoProject, target.project_id)
            version = await session.get_one(VideoVersion, target.version_id)
            scenes = document(
                await content_of(session, version),
                format=cast(Format, project.format),
                purpose=cast(Purpose, project.purpose.lower()),
                simulated=is_simulated(version),
            )
        return drawing_of(scenes)

    async def _draw_stills(self, job: ClaimedMediaJob, target: DrawingTarget) -> Sheet:
        drawing = await self._drawing(target)
        spool = self.ctx.spool
        spool.ensure_space(STILLS_ROOM_BYTES)
        workspace = spool.open_workspace()
        try:
            step = SceneStillsStep(op="scene_stills", input=SCENES_INPUT, timeout_s=STILLS_TIMEOUT_SECONDS)
            run = await self._sandbox(target, workspace, drawing, step)
            sheet = sheet_of(run, drawing)
            await self._scan(run.outputs[STILLS_OUTPUT].handle, len(sheet.image))
        finally:
            spool.remove(workspace)
        return sheet

    async def _draw_video(self, job: ClaimedMediaJob, target: DrawingTarget) -> Video:
        drawing = await self._drawing(target)
        self.ctx.spool.ensure_space(VIDEO_ROOM_BYTES)
        drawn = await self._drawn_video(target, drawing)
        try:
            await self._scan(drawn.handle, drawn.size)
            length_ms = round(drawing.seconds * 1000)
            steps = check_steps(drawing.profile, length_ms, audio=False, thresholds=THRESHOLDS)
            checked = await self._watched(
                target, run_steps(self.ctx, drawn.workspace, steps, wait_s=qa_wait_seconds(steps))
            )
            _, report = judged_video(checked.result.steps, steps[-1], boxes_of(drawn.handle.fileno()))
            await self._renew(job, target)
            await self._upload(target.key, drawn.handle)
        finally:
            self.ctx.spool.remove(drawn.workspace)
        return Video(RENDERER, drawn.sha256, drawn.size, drawing.seconds, report, drawn.tool_versions)

    async def _drawn_video(self, target: DrawingTarget, drawing: Drawing) -> DrawnVideo:
        """The video in a workspace of its own: the one it was drawn in is gone when this returns, and with it
        everything the sandbox could still change."""
        spool = self.ctx.spool
        workspace = spool.open_workspace()
        try:
            step = SceneVideoStep(
                op="scene_video",
                input=SCENES_INPUT,
                profile=drawing.profile,
                timeout_s=VIDEO_TIMEOUT_SECONDS,
            )
            run = await self._sandbox(target, workspace, drawing, step)
            [answer] = run.result.steps
            drawn_report(answer, SceneVideoReport, drawing)
            output = run.outputs[RENDER_OUTPUT]
            head = head_of(output.handle)
            if magic.sniff(head) != "mp4" or magic.has_markup(head):
                raise SandboxResultInvalid("render.mp4 is not an MP4 file")
            checks = spool.open_workspace()
            try:
                copy = checks.create_input(RENDER_OUTPUT)
                digest = await asyncio.to_thread(copy_and_hash, output.handle, copy, output.size)
            except BaseException:
                spool.remove(checks)
                raise
            return DrawnVideo(checks, copy, output.size, digest, dict(run.result.tool_versions))
        finally:
            spool.remove(workspace)

    async def _sandbox(
        self, target: DrawingTarget, workspace: Workspace, drawing: Drawing, step: Drawer
    ) -> SandboxRun:
        scenes = workspace.create_input(SCENES_INPUT)
        scenes.write(drawing.scenes)
        scenes.flush()
        return await self._watched(
            target, run_steps(self.ctx, workspace, (step,), wait_s=step.timeout_s + RESULT_SLACK_SECONDS)
        )

    async def _watched(self, target: DrawingTarget, work: Coroutine[Any, Any, SandboxRun]) -> SandboxRun:
        """Wait for the sandbox as long as the version still wants it. Whoever stops waiting removes the
        workspace, and the sandbox drops a job whose workspace is gone."""
        running = asyncio.create_task(work)
        try:
            while not (await asyncio.wait({running}, timeout=WATCH_SECONDS))[0]:
                if not await self._wanted(target):
                    raise NotWanted()
            return running.result()
        finally:
            if not running.done():
                running.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await running

    async def _wanted(self, target: DrawingTarget) -> bool:
        try:
            now = await self._load(target.business_unit_id, target.version_id)
        except (SQLAlchemyError, OSError) as exc:
            log.warning("video_watch_failed", error=type(exc).__name__)
            return True  # a database hiccup is no reason to throw a drawing away
        return now is not None and now.status is target.status

    async def _scan(self, handle: BinaryIO, size: int) -> None:
        verdict = await self.ctx.clamd.scan(handle, max_bytes=size)
        handle.seek(0)
        if verdict.kind is ScanKind.INFECTED:
            # Drawn by the sandbox from data alone: a compromised sandbox, or a false positive.
            log.error("video_drawing_detected", signature=verdict.signature)
            raise MediaRejected("DRAWING_OUTPUT_INFECTED")
        if verdict.kind is not ScanKind.CLEAN:
            raise MediaRejected("DRAWING_OUTPUT_UNSCANNABLE")

    # ---------------------------------------------------------------- the lease and the file
    async def _renew(self, job: ClaimedMediaJob, target: DrawingTarget) -> None:
        """Renewed just before the video is stored: another claim does not start while it is."""
        async with self.ctx.database.session(rls=unit_context(target.business_unit_id)) as session:
            held = await renew_lease(
                session,
                job,
                now=self.ctx.clock.now(),
                lease_seconds=self.ctx.settings.media_job_lease_seconds,
            )
            if not held:
                raise LeaseLost()
            await session.commit()

    async def _upload(self, key: str, handle: BinaryIO) -> None:
        handle.seek(0)
        try:
            await self.ctx.storage.upload_from(BUCKETS.media, key, handle, content_type=VIDEO_MIME)
        except StorageUnavailable as exc:
            raise StorageUnreachable("STORAGE_UNAVAILABLE") from exc

    async def _discard_unless_taken(self, target: DrawingTarget) -> None:
        """Best effort: a version that ended without a video keeps no file, also one whose removed file was to
        be drawn again. One that still waits keeps it (the next attempt writes the same key)."""
        current = await self._load(target.business_unit_id, target.version_id)
        if current is None or current.stored or current.status not in FINISHED:
            return
        try:
            await self.ctx.storage.delete(BUCKETS.media, target.key)
        except StorageUnavailable as exc:
            # The message is an error code or class name only (StorageError).
            log.warning("video_leftovers_kept", version_id=str(target.version_id), error=str(exc)[:60])

    # ---------------------------------------------------------------- recording the outcome
    async def _record(
        self,
        job: ClaimedMediaJob,
        business_unit_id: uuid.UUID,
        target: DrawingTarget | None,
        result: Result | None,
    ) -> bool:
        """Finish the job and record what it brought in one transaction. False when the version takes
        nothing."""
        async with self.ctx.database.session(rls=unit_context(business_unit_id)) as session:
            if not await finish(session, job, now=self.ctx.clock.now()):
                raise LeaseLost()
            uow = UnitOfWork(session, self.ctx.audit)
            recorded = target is not None and result is not None and await self._apply(uow, target, result)
            await uow.commit()
        return recorded

    async def _apply(self, uow: UnitOfWork, target: DrawingTarget, result: Result) -> bool:
        project, version = await lock_version(uow.session, target.project_id, target.version_id)
        if version.status != target.status.value:
            return False  # cancelled, or decided by somebody else, meanwhile
        now = self.ctx.clock.now()
        match result:
            case Sheet():
                await _keep_stills(uow.session, version, result, now)
            case Video():
                await _keep_video(uow, project, version, target.key, result, now)
            case Failed():
                if result.qa_report is not None:
                    version.qa_report = result.qa_report.model_dump(mode="json")
                await fail(uow, project, version, result.code, now, detail=result.detail)
        return True


async def _keep_stills(session: AsyncSession, version: VideoVersion, sheet: Sheet, now: datetime) -> None:
    """The first sheet of new scenes is looked at once by the AI; every other one goes straight on."""
    values = {"round": version.round, "image": sheet.image, "findings": sheet.findings, "created_at": now}
    await session.execute(
        insert(VideoStills)
        .values(version_id=version.id, business_unit_id=version.business_unit_id, **values)
        .on_conflict_do_update(index_elements=[VideoStills.version_id], set_=values)
    )
    if version.round == 1 and version.review_positions:
        await move(session, version, VersionStatus.REVIEWING, now)
        session.add(new_step(version, Call.REVIEW.value, now))
    else:
        await move(session, version, VersionStatus.DRAWING, now)


async def _keep_video(
    uow: UnitOfWork, project: VideoProject, version: VideoVersion, key: str, video: Video, now: datetime
) -> None:
    version.renderer = video.renderer
    version.storage_key = key
    version.files_removed_at = None  # it was drawn again
    version.sha256 = video.sha256
    version.size_bytes = video.size_bytes
    version.duration_seconds = Decimal(str(video.seconds))
    version.qa_report = video.qa_report.model_dump(mode="json")
    version.tool_versions = video.tool_versions
    await move(uow.session, version, VersionStatus.READY, now)
    touch(project, ProjectStatus.REVIEW, now)
    await notify(
        uow.session,
        business_unit_id=project.business_unit_id,
        recipients=[version.requested_by],
        kind=NotificationKind.VIDEO_READY,
        title=f"Video siap ditonton (versi {version.number})",
        body=project.title,
        link_path=video_link(project.id),
        now=now,
    )
    uow.record(
        video_event(
            project,
            version,
            "stock.video.completed",
            metadata={
                "cost_usd": str(await version_cost(uow.session, version.id)),
                "seconds": f"{video.seconds:.3f}",
                "size_bytes": video.size_bytes,
                "sha256": video.sha256,
            },
        )
    )
