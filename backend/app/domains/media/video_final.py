"""The FINALIZE_VIDEO job of the media worker (docs/phase-7/DESIGN.md sections 5.6 and 5.7): the file of a
final video goes into the library.

The video was drawn, scanned and measured when it was made. It is fetched from storage as it was then, gets
its music if a person chose some (the pictures are copied, not encoded again), and is scanned, probed, decoded
and measured once more, because the library only holds files that this worker has just seen. The library gets
an asset of its own whose rights nobody has confirmed yet; a person does that.

The right to use the music is checked before the work and again, under a lock, when the file is recorded: a
person may have revoked it in between."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Final, Literal, cast

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.agents.notifications import NotificationKind, notify
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.media import magic
from app.domains.media.context import MediaContext, all_units, unit_context
from app.domains.media.declarations import FORMATS
from app.domains.media.errors import LeaseLost, MediaRejected, SandboxResultInvalid
from app.domains.media.jobs import ClaimedMediaJob, MediaJobKind, MediaJobStatus, finish, renew_lease
from app.domains.media.made_video import (
    MadeVideo,
    Source,
    StoredVideo,
    check_derivative,
    discard,
    fetch,
    judged_output,
    made_version,
    probe_of,
    scan_made,
    store,
    with_derivatives,
)
from app.domains.media.sandbox_jobs import (
    RESULT_SLACK_SECONDS,
    check_steps,
    copy_and_hash,
    head_of,
    qa_wait_seconds,
    run_steps,
)
from app.domains.media.scanner import ClamdVersion
from app.domains.media.spool import OUTPUT_ALLOWANCE_BYTES, Workspace
from app.domains.media.video_render import PROFILES, THRESHOLDS
from app.domains.video import music
from app.domains.video.finals import lock_final
from app.domains.video.status import FINAL_FAILURE_TEXT, FinalFailure, FinalStatus, ProjectStatus
from app.domains.video.units import lock_version
from app.domains.video.versions import is_simulated, touch, video_event, video_link
from app.infrastructure.models import (
    Asset,
    AssetVersion,
    MediaJob,
    VersionInput,
    VideoFinal,
    VideoProject,
    VideoVersion,
)
from app.media_sandbox.probe import ProbeReport
from app.media_sandbox.protocol import RENDER_OUTPUT, RenderProfileName, SoundtrackStep
from app.media_sandbox.qa import boxes_of
from app.media_sandbox.scene.model import Format

log = get_logger("kbt.media.final")

FINAL_NAMESPACE: Final = uuid.UUID("5f0f1c0e-7c53-4b77-9b0e-6f7f3a6b1c55")
VIDEO_INPUT: Final = "video.mp4"
FADE_OUT_MS: Final = 1500
SOUNDTRACK_TIMEOUT_SECONDS: Final = 300
SOUND_ROOM_BYTES: Final = 8 * 1024 * 1024  # more than a minute of sound at the bit rate it gets
STRANDED_BATCH: Final = 50
UNTITLED: Final = "Video otomatis"

type Demuxer = Literal["mov", "mp3", "wav"]


class FinalOutcome(StrEnum):
    DONE = "DONE"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"  # it was settled already


@dataclass(frozen=True)
class FinalTarget:
    business_unit_id: uuid.UUID
    project_id: uuid.UUID
    version_id: uuid.UUID
    final_id: uuid.UUID
    status: FinalStatus

    @property
    def asset_id(self) -> uuid.UUID:
        """The same in every attempt, and so are the keys: an attempt writes over what the last one left."""
        return uuid.uuid5(FINAL_NAMESPACE, f"asset/{self.final_id}")

    @property
    def asset_version_id(self) -> uuid.UUID:
        return uuid.uuid5(FINAL_NAMESPACE, f"version/{self.final_id}")

    @property
    def prefix(self) -> str:
        return f"{self.business_unit_id}/{self.asset_id}/{self.asset_version_id}"


@dataclass(frozen=True)
class Music:
    source: Source
    demuxer: Demuxer
    length_ms: int


@dataclass(frozen=True)
class FinalPlan:
    video: Source
    profile: RenderProfileName
    length_ms: int
    music: Music | None

    @property
    def room_bytes(self) -> int:
        """The video, its copy with music in the sandbox's hands and in ours, and what is made of it."""
        if self.music is None:
            return self.video.size_bytes + OUTPUT_ALLOWANCE_BYTES
        with_sound = self.video.size_bytes + SOUND_ROOM_BYTES
        return self.video.size_bytes + self.music.source.size_bytes + 3 * with_sound + OUTPUT_ALLOWANCE_BYTES


@dataclass(frozen=True)
class Made:
    """A file stored under its keys, ready to be recorded."""

    sha256: str
    size_bytes: int
    report: ProbeReport
    scanner: ClamdVersion
    stored: StoredVideo
    ffmpeg: str | None


@dataclass(frozen=True)
class Failed:
    code: FinalFailure
    detail: str | None = None  # the exact code, for the audit trail and the log


type Result = Made | Failed


class _Unusable(MediaRejected):
    """An input that is not what it was; ``failure`` says which one to a person."""

    def __init__(self, failure: FinalFailure, code: str) -> None:
        super().__init__(code)
        self.failure = failure


class VideoFinalProcessor:
    def __init__(self, ctx: MediaContext) -> None:
        self.ctx = ctx

    async def handle(self, job: ClaimedMediaJob) -> FinalOutcome:
        """One job. Raises ``TransientMediaError`` (retry), ``LeaseLost`` (stop), or anything else for a bug
        (the worker buries the job)."""
        if job.business_unit_id is None or job.target_id is None:
            raise ValueError("a FINALIZE_VIDEO job names its business unit and its final")
        target = await self._load(job.business_unit_id, job.target_id)
        working = target is not None and target.status is FinalStatus.WORKING
        result = await self._result(job, target) if target is not None and working else None
        try:
            recorded = await self._record(job, job.business_unit_id, target, result)
        finally:
            if target is not None and working:
                await self._discard_unless_done(target)
        outcome = (
            FinalOutcome.SKIPPED
            if recorded is None
            else FinalOutcome.FAILED
            if isinstance(recorded, Failed)
            else FinalOutcome.DONE
        )
        log.info(
            "video_final_done",
            final_id=str(job.target_id),
            outcome=outcome.value,
            code=recorded.code.value if isinstance(recorded, Failed) else None,
            detail=recorded.detail if isinstance(recorded, Failed) else None,
        )
        return outcome

    async def fail(self, *, business_unit_id: uuid.UUID, final_id: uuid.UUID, code: str) -> bool:
        """Fail a final whose job is dead. The version stays as it is and a person can ask again. True when it
        was still waiting."""
        target = await self._load(business_unit_id, final_id)
        if target is None or target.status is not FinalStatus.WORKING:
            return False
        async with self.ctx.database.session(rls=unit_context(business_unit_id)) as session:
            uow = UnitOfWork(session, self.ctx.audit)
            recorded = await self._apply(uow, target, Failed(FinalFailure(code)))
            await uow.commit()
        log.warning("video_final_dead", final_id=str(final_id), code=code, applied=recorded is not None)
        await self._discard_unless_done(target)
        return recorded is not None

    async def stranded(self, *, limit: int = STRANDED_BATCH) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """Finals that wait for a file no job will make. A final and its job are made in one transaction."""
        rls = await all_units(self.ctx.database)
        if rls is None:
            return []
        live_job = exists().where(
            MediaJob.kind == MediaJobKind.FINALIZE_VIDEO.value,
            MediaJob.target_id == VideoFinal.id,
            MediaJob.status.in_((MediaJobStatus.QUEUED.value, MediaJobStatus.RUNNING.value)),
        )
        async with self.ctx.database.session(rls=rls) as session:
            rows = await session.execute(
                select(VideoFinal.business_unit_id, VideoFinal.id)
                .where(VideoFinal.status == FinalStatus.WORKING.value, ~live_job)
                .order_by(VideoFinal.created_at)
                .limit(limit)
            )
            return [(unit_id, final_id) for unit_id, final_id in rows]

    # ---------------------------------------------------------------- making the file
    async def _load(self, business_unit_id: uuid.UUID, final_id: uuid.UUID) -> FinalTarget | None:
        async with self.ctx.database.session(rls=unit_context(business_unit_id)) as session:
            final = await session.get(VideoFinal, final_id)
            if final is None:
                return None
            return FinalTarget(
                business_unit_id, final.project_id, final.version_id, final.id, FinalStatus(final.status)
            )

    async def _result(self, job: ClaimedMediaJob, target: FinalTarget) -> Result:
        try:
            return await self._make(job, target)
        except _Unusable as exc:
            return Failed(exc.failure, exc.code)
        except MediaRejected as exc:
            if isinstance(exc, SandboxResultInvalid):
                # A sandbox that breaks the protocol may be compromised: worth an operator's attention.
                log.error("sandbox_result_invalid", final_id=str(target.final_id), detail=exc.detail)
            return Failed(FinalFailure.FINAL_FAILED, exc.code)

    async def _make(self, job: ClaimedMediaJob, target: FinalTarget) -> Made:
        plan = await self._plan(target)
        self.ctx.spool.ensure_space(plan.room_bytes)
        workspace, video = await self._video(plan)
        try:
            scanner = await scan_made(self.ctx, video)
            checks = check_steps(
                plan.profile, plan.length_ms, audio=plan.music is not None, thresholds=THRESHOLDS
            )
            steps = with_derivatives(checks)
            run = await run_steps(self.ctx, workspace, steps, wait_s=qa_wait_seconds(steps))
            report, _ = judged_output(run.result, checks[-1], boxes_of(video.handle.fileno()))
            for output in run.outputs.values():
                check_derivative(output)
            await self._renew(job, target)
            stored = await store(self.ctx, target.prefix, video, run)
        finally:
            self.ctx.spool.remove(workspace)
        return Made(
            video.sha256, video.size, report, scanner, stored, dict(run.result.tool_versions).get("ffmpeg")
        )

    async def _plan(self, target: FinalTarget) -> FinalPlan:
        async with self.ctx.database.session(rls=unit_context(target.business_unit_id)) as session:
            project = await session.get_one(VideoProject, target.project_id)
            version = await session.get_one(VideoVersion, target.version_id)
            final = await session.get_one(VideoFinal, target.final_id)
            if (
                version.storage_key is None
                or version.size_bytes is None
                or version.sha256 is None
                or version.duration_seconds is None
            ):
                raise _Unusable(FinalFailure.VIDEO_FILE_LOST, "INPUT_NOT_FOUND")
            chosen = None
            if final.music_version_id is not None:
                asset, sound = await _music(session, final.music_version_id)
                _check_music(asset, sound)
                chosen = _music_of(sound)
            return FinalPlan(
                video=Source(
                    version.id, VIDEO_INPUT, version.storage_key, version.size_bytes, version.sha256
                ),
                profile=PROFILES[cast(Format, project.format)],
                length_ms=round(version.duration_seconds * 1000),
                music=chosen,
            )

    async def _video(self, plan: FinalPlan) -> tuple[Workspace, MadeVideo]:
        """The final file as ``in/render.mp4`` of the workspace in which it is checked."""
        if plan.music is None:
            checks = self.ctx.spool.open_workspace()
            try:
                handle = checks.create_input(RENDER_OUTPUT)
                await self._fetch(plan.video, handle, FinalFailure.VIDEO_FILE_LOST)
            except BaseException:
                self.ctx.spool.remove(checks)
                raise
            return checks, MadeVideo(handle, plan.video.size_bytes, plan.video.sha256)
        return await self._with_music(plan, plan.music)

    async def _with_music(self, plan: FinalPlan, chosen: Music) -> tuple[Workspace, MadeVideo]:
        """The workspace in which the sound was mixed is gone when this returns, and with it everything the
        sandbox could still change."""
        spool = self.ctx.spool
        workspace = spool.open_workspace()
        try:
            await self._fetch(
                plan.video, workspace.create_input(plan.video.name), FinalFailure.VIDEO_FILE_LOST
            )
            await self._fetch(
                chosen.source, workspace.create_input(chosen.source.name), FinalFailure.MUSIC_UNAVAILABLE
            )
            step = SoundtrackStep(
                op="soundtrack",
                input=plan.video.name,
                duration_ms=plan.length_ms,
                music=chosen.source.name,
                music_demuxer=chosen.demuxer,
                music_ms=chosen.length_ms,
                fade_out_ms=FADE_OUT_MS,
                timeout_s=SOUNDTRACK_TIMEOUT_SECONDS,
            )
            run = await run_steps(self.ctx, workspace, (step,), wait_s=step.timeout_s + RESULT_SLACK_SECONDS)
            [answer] = run.result.steps
            if not answer.ok:
                raise MediaRejected(answer.code)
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
            return checks, MadeVideo(copy, output.size, digest)
        finally:
            spool.remove(workspace)

    async def _fetch(self, source: Source, handle: Any, failure: FinalFailure) -> None:
        try:
            await fetch(self.ctx, source, handle)
        except MediaRejected as exc:
            raise _Unusable(failure, exc.code) from None

    async def _renew(self, job: ClaimedMediaJob, target: FinalTarget) -> None:
        """Just before the files are stored: another claim does not start while they are."""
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

    async def _discard_unless_done(self, target: FinalTarget) -> None:
        """Best effort: a final without a file keeps none. One that still waits keeps what an attempt stored
        (the next attempt writes the same keys)."""
        current = await self._load(target.business_unit_id, target.final_id)
        if current is not None and current.status is FinalStatus.FAILED:
            await discard(self.ctx, target.prefix)

    # ---------------------------------------------------------------- recording the outcome
    async def _record(
        self,
        job: ClaimedMediaJob,
        business_unit_id: uuid.UUID,
        target: FinalTarget | None,
        result: Result | None,
    ) -> Result | None:
        """Finish the job and record what came of it in one transaction. Returns what was recorded: a file can
        still fail for its music."""
        async with self.ctx.database.session(rls=unit_context(business_unit_id)) as session:
            if not await finish(session, job, now=self.ctx.clock.now()):
                raise LeaseLost()
            uow = UnitOfWork(session, self.ctx.audit)
            recorded = None
            if target is not None and result is not None:
                recorded = await self._apply(uow, target, result)
            await uow.commit()
        return recorded

    async def _apply(self, uow: UnitOfWork, target: FinalTarget, result: Result) -> Result | None:
        session, now = uow.session, self.ctx.clock.now()
        project, version = await lock_version(session, target.project_id, target.version_id)
        final = await lock_final(session, target.final_id)
        if final.status != FinalStatus.WORKING:
            return None
        sound: tuple[Asset, AssetVersion] | None = None
        if isinstance(result, Made) and final.music_version_id is not None:
            sound = await _music(session, final.music_version_id, lock=True)
            try:
                _check_music(*sound)
            except _Unusable as exc:
                result = Failed(exc.failure, exc.code)
        if isinstance(result, Made):
            await _keep(uow, project, version, final, target, result, sound, now)
        else:
            await _give_up(uow, project, version, final, result, now)
        return result


# -------------------------------------------------------------------------------- music
async def _music(
    session: AsyncSession, version_id: uuid.UUID, *, lock: bool = False
) -> tuple[Asset, AssetVersion]:
    query = (
        select(Asset, AssetVersion)
        .join(AssetVersion, AssetVersion.asset_id == Asset.id)
        .where(AssetVersion.id == version_id)
        .execution_options(populate_existing=True)
    )
    if lock:
        query = query.with_for_update(read=True, of=Asset)
    asset, version = (await session.execute(query)).one()
    return asset, version


def _check_music(asset: Asset, version: AssetVersion) -> None:
    problem = music.music_problem(asset, version)
    if problem is not None:
        missing = problem == music.RIGHTS_MISSING
        raise _Unusable(
            FinalFailure.MUSIC_RIGHTS_MISSING if missing else FinalFailure.MUSIC_UNAVAILABLE, problem
        )


def _music_of(version: AssetVersion) -> Music:
    if version.storage_key is None or version.duration_seconds is None:
        raise RuntimeError("the music was checked before")
    return Music(
        Source(
            version.id,
            f"music.{version.extension}",
            version.storage_key,
            version.size_bytes,
            version.sha256,
        ),
        cast(Demuxer, FORMATS[version.extension].demuxer),
        round(version.duration_seconds * 1000),
    )


# -------------------------------------------------------------------------------- what is recorded
def _note(version: VideoVersion) -> str:
    """Where the file comes from, for whoever decides on its rights."""
    note = f"Dibuat dengan AI oleh Video Otomatis, versi {version.number}."
    if is_simulated(version):
        note += " Hasil mesin simulasi, hanya untuk mencoba aplikasi."
    return note


async def _keep(
    uow: UnitOfWork,
    project: VideoProject,
    version: VideoVersion,
    final: VideoFinal,
    target: FinalTarget,
    made: Made,
    sound: tuple[Asset, AssetVersion] | None,
    now: datetime,
) -> None:
    session = uow.session
    title = project.title or UNTITLED
    asset = Asset(
        id=target.asset_id,
        business_unit_id=project.business_unit_id,
        kind="VIDEO",
        title=title,
        description=None,
        tags=[],
        status="READY",
        current_version_id=None,
        source="AI_GENERATED",
        license_note=_note(version),
        rights_status="UNCONFIRMED",
        rights_decided_by=None,
        rights_decided_at=None,
        rights_note=None,
        bound_project_id=None,
        original_filename=f"{title} v{version.number}.mp4",
        created_by=final.requested_by,
        archived_at=None,
        archived_by=None,
        archive_reason=None,
        created_at=now,
        updated_at=now,
        version=1,
    )
    session.add(asset)
    await session.flush()
    file = made_version(
        target.asset_version_id,
        asset,
        number=1,
        provenance="GENERATED",
        sha256=made.sha256,
        size_bytes=made.size_bytes,
        report=made.report,
        probe=probe_of(made.report),
        scanner=made.scanner,
        stored=made.stored,
        ffmpeg=made.ffmpeg,
        now=now,
    )
    file.video_final_id = final.id
    session.add(file)
    await session.flush()
    asset.current_version_id = file.id
    if sound is not None:
        source, played = sound
        session.add(
            VersionInput(
                output_version_id=file.id,
                input_version_id=played.id,
                business_unit_id=project.business_unit_id,
                input_asset_id=source.id,
                input_kind=source.kind,
                source_at_render=source.source,
                license_note_at_render=source.license_note,
            )
        )
    await session.flush()
    final.status = FinalStatus.DONE.value
    final.finished_at = final.updated_at = now
    await session.flush()  # the project is final only when one of its finals is done
    touch(project, ProjectStatus.FINAL, now)
    await notify(
        session,
        business_unit_id=project.business_unit_id,
        recipients=[final.requested_by],
        kind=NotificationKind.VIDEO_READY,
        title=f"Video final siap diunduh (versi {version.number})",
        body=project.title,
        link_path=video_link(project.id),
        now=now,
    )
    uow.record(
        video_event(
            project,
            version,
            "stock.video.finalized",
            metadata={
                "final_id": str(final.id),
                "asset_id": str(asset.id),
                "asset_version_id": str(file.id),
                "music_version_id": None if sound is None else str(sound[1].id),
                "sha256": made.sha256,
                "size_bytes": made.size_bytes,
            },
        )
    )


async def _give_up(
    uow: UnitOfWork,
    project: VideoProject,
    version: VideoVersion,
    final: VideoFinal,
    failed: Failed,
    now: datetime,
) -> None:
    final.status = FinalStatus.FAILED.value
    final.failure_code = failed.code.value
    final.finished_at = final.updated_at = now
    touch(project, ProjectStatus.REVIEW, now)
    await notify(
        uow.session,
        business_unit_id=project.business_unit_id,
        recipients=[final.requested_by],
        kind=NotificationKind.VIDEO_FAILED,
        title=f"Video final belum jadi (versi {version.number})",
        body=FINAL_FAILURE_TEXT[failed.code],
        link_path=video_link(project.id),
        now=now,
    )
    uow.record(
        video_event(
            project,
            version,
            "stock.video.finalize_failed",
            failure=failed.code.value,
            metadata={"final_id": str(final.id)} | ({"detail": failed.detail} if failed.detail else {}),
        )
    )
