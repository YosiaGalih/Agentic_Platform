"""RENDER_PREVIEW jobs: a watermarked 720p preview of a version rendered in a studio project linked to a
client video (docs/phase-4/DESIGN.md section 5.11), for staff to send the client before the final file is paid
for.

One job, in order, each step failing closed:

1. The preview must still be QUEUED (anything else: the job is done, nothing changes). Its version must be a
   CLEAN rendered version with a stored file, a known duration and a render profile; anything else fails the
   preview (``PREVIEW_SOURCE_INVALID``).
2. The spool must hold the version, the preview and the worker's copy of it, or the job waits (``SpoolFull``).
   The version's stored file is copied into the spool; its size and SHA-256 must be those recorded when it was
   made (``PREVIEW_SOURCE_INTEGRITY_FAILED`` otherwise; ``PREVIEW_SOURCE_MISSING`` when storage lost it).
3. The sandbox probes the version and makes the preview (a job of its own: the probe, then the preview, which
   probes its own output). The label drawn on it is the video's code, validated by the protocol; the sandbox
   writes it to a text file, never to a command line (ADR-014). A failed step fails the preview with the
   step's code. The worker checks the result again (``judged_preview``): the report must follow the job (the
   version of its profile's size, the preview of ``PREVIEW_SIZES[profile]``, upright, H.264 and AAC, as long
   as the version within 100 ms of what the sandbox probed and of what the worker recorded), and the file must
   be an MP4 with its index first and nothing that looks like a web page.
4. clamd scans the preview (a detection or a file it cannot scan fails it).
5. The preview is stored in ``kbt-media`` under ``client-previews/<unit>/<preview id>.mp4`` (the same key on
   every attempt). One transaction then finishes the job (only while this claim holds the lease), marks the
   preview READY with its key, size and hash, and appends the audit event ``client.preview.ready``.

A preview that fails ends FAILED with its code and the audit event ``client.preview.failed``; whatever an
attempt stored under its key is removed (best effort). A preview whose job dies is failed by ``fail``
(``PREVIEW_UNAVAILABLE`` or ``PREVIEW_ERROR``); ``stranded`` finds the QUEUED previews no job will make, and
the worker's reclaim fails them. A FAILED preview is final: ``creative.edit`` asks for a new one (a new row).

The media worker's role reads the video's id, code and project, never a client, contact, quote or amount.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Any, BinaryIO, get_args

from pydantic import ValidationError
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.media import magic
from app.domains.media.context import MediaContext, all_units, unit_context
from app.domains.media.errors import (
    LeaseLost,
    MediaRejected,
    SandboxResultInvalid,
    SandboxUnavailable,
    StorageUnreachable,
)
from app.domains.media.jobs import ClaimedMediaJob, MediaJobKind, MediaJobStatus, finish, renew_lease
from app.domains.media.scanner import ScanKind
from app.domains.media.spool import SandboxRun, SpoolFile, Workspace
from app.infrastructure.models import (
    AssetVersion,
    ClientProjectVideo,
    ClientVideoPreview,
    MediaJob,
    RenderJob,
)
from app.infrastructure.storage import BUCKETS, ObjectNotFound, ObjectTooLarge, StorageUnavailable
from app.media_sandbox import preview as client_preview
from app.media_sandbox.limits import PROBE_LIMITS
from app.media_sandbox.probe import ProbeReport, check_probe
from app.media_sandbox.protocol import (
    PREVIEW_OUTPUT,
    PREVIEW_SIZES,
    PROFILE_SIZES,
    PROTOCOL_VERSION,
    JobEnvelope,
    JobResult,
    PreviewStep,
    ProbeStep,
    RenderProfileName,
    SandboxLimits,
)
from app.media_sandbox.qa import box_failures, boxes_of

log = get_logger("kbt.media.preview")

PREVIEW_INPUT = "version.mp4"
PREVIEW_MIME = "video/mp4"
PREVIEW_PREFIX = "client-previews"
PREVIEW_MIN_TIMEOUT_SECONDS = 120
PREVIEW_TIME_FACTOR = 3  # seconds of encoding per second of video, plus an allowance
PREVIEW_TIME_ALLOWANCE_SECONDS = 60
MAX_STEP_SECONDS = 7200
# The version is counted on its own; then the sandbox's output and the worker's private copy of it.
PREVIEW_ROOM_BYTES = 2 * client_preview.OUTPUT_LIMIT_BYTES
_RESULT_SLACK_SECONDS = 60
_HASH_CHUNK = 1024 * 1024
STRANDED_BATCH = 50
# What a preview is encoded with (app.media_sandbox.preview); any other stream is a sandbox fault.
_CODECS: Mapping[str, str] = {"video": "h264", "audio": "aac"}


class PreviewOutcome(StrEnum):
    READY = "READY"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"  # the preview was no longer QUEUED


@dataclass(frozen=True)
class PreviewTarget:
    preview_id: uuid.UUID
    business_unit_id: uuid.UUID
    status: str
    client_video_id: uuid.UUID
    client_project_id: uuid.UUID
    video_code: str
    asset_version_id: uuid.UUID
    storage_key: str | None
    size_bytes: int
    sha256: str
    scan_status: str
    duration_seconds: Decimal | None
    profile: str | None

    @property
    def key(self) -> str:
        return preview_key(self.business_unit_id, self.preview_id)


@dataclass(frozen=True)
class Made:
    """A preview stored under its key, ready to be recorded."""

    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class Failed:
    code: str


Result = Made | Failed


# ----------------------------------------------------------------------------- the job and its answer
def preview_key(business_unit_id: uuid.UUID, preview_id: uuid.UUID) -> str:
    return f"{PREVIEW_PREFIX}/{business_unit_id}/{preview_id}.mp4"


def preview_timeout(duration_ms: int) -> int:
    """Seconds the sandbox may encode a version of ``duration_ms`` for: three per second of video plus a
    minute, at least two minutes, at most the protocol's ceiling."""
    seconds = math.ceil(max(duration_ms, 0) / 1000)
    allowed = PREVIEW_TIME_FACTOR * seconds + PREVIEW_TIME_ALLOWANCE_SECONDS
    return min(MAX_STEP_SECONDS, max(PREVIEW_MIN_TIMEOUT_SECONDS, allowed))


def preview_steps(
    profile: RenderProfileName, label: str, *, duration_ms: int
) -> tuple[ProbeStep, PreviewStep]:
    """The sandbox job of a preview: the probe of the version, then the preview (``JobEnvelope`` accepts a
    preview in no other job). ``label`` must follow the protocol's ``PreviewLabel`` (``ValidationError``)."""
    return (
        ProbeStep(op="probe", input=PREVIEW_INPUT, demuxer="mov", expected_kind="VIDEO"),
        PreviewStep(
            op="preview",
            input=PREVIEW_INPUT,
            demuxer="mov",
            profile=profile,
            label=label,
            timeout_s=preview_timeout(duration_ms),
        ),
    )


def _milliseconds(seconds: float | None) -> int | None:
    return None if seconds is None else round(seconds * 1000)


def judged_preview(result: JobResult, *, profile: str, version_duration_ms: int) -> ProbeReport:
    """The preview job's answer (``result`` follows ``preview_steps``), checked again on this side. Returns
    the preview's probe. Raises ``MediaRejected`` with the code of a step that failed, or
    ``PREVIEW_DURATION_MISMATCH`` when the preview is not as long as the version the worker recorded (within
    100 ms); ``SandboxResultInvalid`` when the report contradicts its job, the limits or its own checks."""
    probed, made = result.steps
    if not probed.ok:
        raise MediaRejected(probed.code)
    if not made.ok:
        raise MediaRejected(made.code)
    source, output = made.report.get("source"), made.report.get("output")
    if not isinstance(source, dict) or not isinstance(output, dict):
        raise SandboxResultInvalid("the preview report does not follow the protocol")
    try:
        report = ProbeReport.model_validate(output)
    except ValidationError:
        raise SandboxResultInvalid("the preview's probe does not follow the protocol") from None
    if check_probe(report, "VIDEO", SandboxLimits()):
        raise SandboxResultInvalid("a passed preview fails the limits")
    width, height = PROFILE_SIZES[profile]
    source_ms = source.get("duration_ms")
    if (source.get("width"), source.get("height"), source.get("rotation")) != (width, height, 0) or not (
        isinstance(source_ms, int) and not isinstance(source_ms, bool)
    ):
        raise SandboxResultInvalid("the preview was made from a version that is not of its profile")
    if (report.display_width, report.display_height) != PREVIEW_SIZES[profile] or report.rotation != 0:
        raise SandboxResultInvalid("the preview is not of its profile's preview size")
    if any(_CODECS.get(stream.codec_type) != stream.codec_name for stream in report.streams):
        raise SandboxResultInvalid("the preview holds a stream it is not encoded with")
    made_ms = _milliseconds(report.duration_s)
    if made_ms is None or abs(made_ms - source_ms) > client_preview.DURATION_TOLERANCE_MS:
        raise SandboxResultInvalid("a passed preview fails its own duration check")
    if abs(made_ms - version_duration_ms) > client_preview.DURATION_TOLERANCE_MS:
        raise MediaRejected("PREVIEW_DURATION_MISMATCH")
    return report


def preview_wait_seconds(step: PreviewStep) -> float:
    """How long the worker waits for the job: two probes (the version's and the preview's) and the
    encoding."""
    return 2 * PROBE_LIMITS.timeout_s + step.timeout_s + _RESULT_SLACK_SECONDS


def _profile(value: str | None) -> RenderProfileName:
    for name in get_args(RenderProfileName):
        if name == value:
            return name  # type: ignore[no-any-return]
    raise MediaRejected("PREVIEW_SOURCE_INVALID")


def _head(handle: BinaryIO) -> bytes:
    handle.seek(0)
    head = handle.read(magic.RESOURCE_HEADER_BYTES)
    handle.seek(0)
    return head


def _digest(handle: BinaryIO) -> str:
    handle.seek(0)
    digest = hashlib.sha256()
    while chunk := handle.read(_HASH_CHUNK):
        digest.update(chunk)
    handle.seek(0)
    return digest.hexdigest()


def accepted_file(run: SandboxRun) -> SpoolFile:
    """The preview file of a job that passed: an MP4 with its index before its media and nothing that looks
    like a web page (the worker's own copy, read through its descriptor)."""
    output = run.outputs[PREVIEW_OUTPUT]  # the spool accepts no other output of a preview that passed
    head = _head(output.handle)
    if magic.sniff(head) != "mp4" or magic.has_markup(head):
        raise SandboxResultInvalid("client-preview.mp4 is not an MP4 file")
    if box_failures(boxes_of(output.handle.fileno())):
        raise SandboxResultInvalid("client-preview.mp4 does not have its index first")
    return output


# ---------------------------------------------------------------------------------- the job
class PreviewProcessor:
    def __init__(self, ctx: MediaContext) -> None:
        self.ctx = ctx

    async def handle(self, job: ClaimedMediaJob) -> PreviewOutcome:
        """Process one RENDER_PREVIEW job. Raises ``TransientMediaError`` (retry), ``LeaseLost`` (stop), or
        anything else for a bug (the worker buries the job: PREVIEW_ERROR)."""
        if job.business_unit_id is None or job.target_id is None:
            raise ValueError("a RENDER_PREVIEW job names its business unit and its preview")
        target = await self._load_target(job.business_unit_id, job.target_id)
        if target is None or target.status != "QUEUED":
            async with self.ctx.database.session(rls=unit_context(job.business_unit_id)) as session:
                await self._finish(session, job)
                await session.commit()
            return PreviewOutcome.SKIPPED
        result: Result
        try:
            result = await self._process(job, target)
        except MediaRejected as exc:
            if isinstance(exc, SandboxResultInvalid):
                # A sandbox that breaks the protocol may be compromised: worth an operator's attention.
                log.error("sandbox_result_invalid", preview_id=str(target.preview_id), detail=exc.detail)
            result = Failed(exc.code)
        try:
            recorded = await self._record(job, target, result)
        except LeaseLost:
            if isinstance(result, Made):
                await self._discard_if_failed(target)  # what this run stored may belong to no preview
            raise
        outcome = self._outcome(recorded)
        log.info(
            "preview_done",
            preview_id=str(target.preview_id),
            outcome=outcome,
            code=recorded.code if isinstance(recorded, Failed) else None,
        )
        if isinstance(recorded, Failed) or (recorded is None and isinstance(result, Made)):
            await self._discard_if_failed(target)
        return outcome

    async def fail(self, *, business_unit_id: uuid.UUID, preview_id: uuid.UUID, code: str) -> bool:
        """Fail a preview whose job is dead (retries used up, a bug, a lost worker). True when it was still
        QUEUED."""
        target = await self._load_target(business_unit_id, preview_id)
        if target is None or target.status != "QUEUED":
            return False
        async with self.ctx.database.session(rls=unit_context(business_unit_id)) as session:
            uow = UnitOfWork(session, self.ctx.audit)
            recorded = await self._apply(uow, target, Failed(code))
            await uow.commit()
        log.warning("preview_failed", preview_id=str(preview_id), code=code, applied=recorded is not None)
        if recorded is not None:
            await self._discard(target)
        return recorded is not None

    async def stranded(self, *, limit: int = STRANDED_BATCH) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """QUEUED previews that no RENDER_PREVIEW job will make (none is QUEUED or RUNNING: it died and the
        failure did not follow), oldest first, as ``(business_unit_id, preview_id)``. Every caller of
        ``queue_preview`` inserts the preview and its job in one transaction."""
        rls = await all_units(self.ctx.database)
        if rls is None:
            return []
        live_job = exists().where(
            MediaJob.kind == MediaJobKind.RENDER_PREVIEW.value,
            MediaJob.target_id == ClientVideoPreview.id,
            MediaJob.status.in_((MediaJobStatus.QUEUED.value, MediaJobStatus.RUNNING.value)),
        )
        async with self.ctx.database.session(rls=rls) as session:
            rows = await session.execute(
                select(ClientVideoPreview.business_unit_id, ClientVideoPreview.id)
                .where(ClientVideoPreview.status == "QUEUED", ~live_job)
                .order_by(ClientVideoPreview.created_at)
                .limit(limit)
            )
            return [(unit_id, preview_id) for unit_id, preview_id in rows.all()]

    # ------------------------------------------------------------------ the lease
    async def _finish(self, session: AsyncSession, job: ClaimedMediaJob) -> None:
        if not await finish(session, job, now=self.ctx.clock.now()):
            raise LeaseLost()

    async def _renew(self, job: ClaimedMediaJob, target: PreviewTarget) -> None:
        """Renewed just before the preview is stored: another claim does not start while it is."""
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

    async def _load_target(self, business_unit_id: uuid.UUID, preview_id: uuid.UUID) -> PreviewTarget | None:
        async with self.ctx.database.session(rls=unit_context(business_unit_id)) as session:
            row = (
                await session.execute(
                    select(
                        ClientVideoPreview,
                        ClientProjectVideo.client_project_id,
                        ClientProjectVideo.code,
                        AssetVersion.storage_key,
                        AssetVersion.size_bytes,
                        AssetVersion.sha256,
                        AssetVersion.scan_status,
                        AssetVersion.duration_seconds,
                        RenderJob.profile,
                    )
                    .join(ClientProjectVideo, ClientProjectVideo.id == ClientVideoPreview.client_video_id)
                    .join(AssetVersion, AssetVersion.id == ClientVideoPreview.asset_version_id)
                    .outerjoin(RenderJob, RenderJob.id == AssetVersion.render_job_id)
                    .where(ClientVideoPreview.id == preview_id)
                )
            ).one_or_none()
        if row is None:
            return None
        preview, project_id, code, storage_key, size_bytes, sha256, scan_status, duration, profile = row
        return PreviewTarget(
            preview_id=preview.id,
            business_unit_id=preview.business_unit_id,
            status=preview.status,
            client_video_id=preview.client_video_id,
            client_project_id=project_id,
            video_code=code,
            asset_version_id=preview.asset_version_id,
            storage_key=storage_key,
            size_bytes=size_bytes,
            sha256=sha256,
            scan_status=scan_status,
            duration_seconds=duration,
            profile=profile,
        )

    # ------------------------------------------------------------------ processing
    async def _process(self, job: ClaimedMediaJob, target: PreviewTarget) -> Made:
        profile = _profile(target.profile)
        if target.storage_key is None or target.scan_status != "CLEAN" or target.duration_seconds is None:
            raise MediaRejected("PREVIEW_SOURCE_INVALID")
        duration_ms = round(target.duration_seconds * 1000)
        try:
            steps = preview_steps(profile, target.video_code, duration_ms=duration_ms)
        except ValidationError:
            # Video codes are checked by the database to fit the label; a code that does not is a bug.
            log.error("preview_label_invalid", preview_id=str(target.preview_id))
            raise MediaRejected("PREVIEW_SOURCE_INVALID") from None
        spool = self.ctx.spool
        spool.ensure_space(target.size_bytes + PREVIEW_ROOM_BYTES)
        workspace = spool.open_workspace()
        try:
            await self._download(target, target.storage_key, workspace.create_input(PREVIEW_INPUT))
            run = await self._run(workspace, steps)
            judged_preview(run.result, profile=profile, version_duration_ms=duration_ms)
            output = accepted_file(run)
            digest = await asyncio.to_thread(_digest, output.handle)
            await self._scan(output)
            await self._renew(job, target)
            await self._upload(target.key, output.handle)
        finally:
            spool.remove(workspace)
        return Made(sha256=digest, size_bytes=output.size)

    async def _download(self, target: PreviewTarget, key: str, handle: BinaryIO) -> None:
        try:
            size = await self.ctx.storage.download_into(
                BUCKETS.media, key, handle, max_bytes=target.size_bytes
            )
        except ObjectNotFound:
            log.error("preview_source_missing", version_id=str(target.asset_version_id))
            raise MediaRejected("PREVIEW_SOURCE_MISSING") from None
        except ObjectTooLarge:
            size = -1
        except StorageUnavailable as exc:
            raise StorageUnreachable("STORAGE_UNAVAILABLE") from exc
        if size != target.size_bytes or await asyncio.to_thread(_digest, handle) != target.sha256:
            # Storage served other bytes than the ones recorded: corruption, or someone else's hand.
            log.error("preview_source_integrity_failed", version_id=str(target.asset_version_id))
            raise MediaRejected("PREVIEW_SOURCE_INTEGRITY_FAILED")

    async def _run(self, workspace: Workspace, steps: tuple[ProbeStep, PreviewStep]) -> SandboxRun:
        envelope = JobEnvelope(
            version=PROTOCOL_VERSION, job_id=workspace.job_id, steps=steps, limits=SandboxLimits()
        )
        run = await self.ctx.spool.run(workspace, envelope, wait_s=preview_wait_seconds(steps[1]))
        result = run.result
        if result.code == "JOB_INVALID":
            raise RuntimeError("the sandbox refused a job of the worker")  # a bug on one side: bury
        if result.code != "OK":
            raise SandboxUnavailable(result.code)  # SANDBOX_ERROR: an internal error of the sandbox
        if any(step.code == "INPUT_MISSING" for step in result.steps):
            raise SandboxUnavailable("INPUT_MISSING")  # the spool, not the version
        return run

    async def _scan(self, output: SpoolFile) -> None:
        verdict = await self.ctx.clamd.scan(output.handle, max_bytes=output.size)
        output.handle.seek(0)
        if verdict.kind is ScanKind.INFECTED:
            # Made by the sandbox from a clean version: a compromised sandbox, or a false positive.
            log.error("preview_output_detected", signature=verdict.signature)
            raise MediaRejected("PREVIEW_OUTPUT_INFECTED")
        if verdict.kind is not ScanKind.CLEAN:
            raise MediaRejected("PREVIEW_OUTPUT_UNSCANNABLE")

    async def _upload(self, key: str, handle: BinaryIO) -> None:
        try:
            await self.ctx.storage.upload_from(BUCKETS.media, key, handle, content_type=PREVIEW_MIME)
        except StorageUnavailable as exc:
            raise StorageUnreachable("STORAGE_UNAVAILABLE") from exc

    # ------------------------------------------------------------------ recording the outcome
    async def _record(self, job: ClaimedMediaJob, target: PreviewTarget, result: Result) -> Result | None:
        """Finish the job and record how the preview ended in one transaction; None when it was already
        decided."""
        async with self.ctx.database.session(rls=unit_context(target.business_unit_id)) as session:
            await self._finish(session, job)
            uow = UnitOfWork(session, self.ctx.audit)
            recorded = await self._apply(uow, target, result)
            await uow.commit()
        return recorded

    async def _apply(self, uow: UnitOfWork, target: PreviewTarget, result: Result) -> Result | None:
        session = uow.session
        now = self.ctx.clock.now()
        preview = (
            await session.execute(
                select(ClientVideoPreview)
                .where(ClientVideoPreview.id == target.preview_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if preview is None or preview.status != "QUEUED":
            return None
        metadata: dict[str, Any] = {
            "video_id": str(target.client_video_id),
            "preview_id": str(target.preview_id),
            "asset_version_id": str(target.asset_version_id),
        }
        if isinstance(result, Made):
            preview.status = "READY"
            preview.storage_key = target.key
            preview.sha256 = result.sha256
            preview.size_bytes = result.size_bytes
            metadata["size_bytes"] = result.size_bytes
            event = _event(target, "client.preview.ready", Outcome.SUCCESS, None, metadata)
        else:
            preview.status = "FAILED"
            preview.error_code = result.code
            metadata["error_code"] = result.code
            event = _event(target, "client.preview.failed", Outcome.FAILED, result.code, metadata)
        preview.updated_at = now
        await session.flush()
        uow.record(event)
        return result

    @staticmethod
    def _outcome(recorded: Result | None) -> PreviewOutcome:
        if recorded is None:
            return PreviewOutcome.SKIPPED
        return PreviewOutcome.READY if isinstance(recorded, Made) else PreviewOutcome.FAILED

    # ------------------------------------------------------------------ after the outcome
    async def _discard(self, target: PreviewTarget) -> None:
        """Best effort, once the preview ended FAILED (final): remove what an attempt whose outcome was never
        recorded may have stored under its key."""
        try:
            await self.ctx.storage.delete(BUCKETS.media, target.key)
        except StorageUnavailable as exc:
            # The message is an error code or class name only (StorageError).
            log.warning("preview_leftovers_kept", preview_id=str(target.preview_id), error=str(exc)[:60])

    async def _discard_if_failed(self, target: PreviewTarget) -> None:
        """After a run that could not record what it stored, or recorded a failure: a preview that ended
        FAILED keeps nothing; a QUEUED one keeps the object (its next attempt overwrites the same key); a
        READY one owns it."""
        current = await self._load_target(target.business_unit_id, target.preview_id)
        if current is not None and current.status == "FAILED":
            await self._discard(current)


def _event(
    target: PreviewTarget, action: str, outcome: Outcome, reason: str | None, metadata: dict[str, Any]
) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type="client_project",
        resource_id=str(target.client_project_id),
        outcome=outcome,
        actor_type=ActorType.SYSTEM,
        business_unit_id=target.business_unit_id,
        reason_code=reason,
        metadata=metadata,
    )


__all__ = [
    "PREVIEW_INPUT",
    "PREVIEW_PREFIX",
    "PreviewOutcome",
    "PreviewProcessor",
    "PreviewTarget",
    "accepted_file",
    "judged_preview",
    "preview_key",
    "preview_steps",
    "preview_timeout",
]
