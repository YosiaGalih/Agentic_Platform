"""COPY_PHOTO jobs: the copy of a photo that goes out with a post (docs/phase-8/DESIGN.md section 8), without
the place, the camera or a word of the original in it. The original in the library stays as it is.

One job, in order, each step failing closed:

1. The copy must still be QUEUED (anything else: the job is done, nothing changes) and its photo CLEAN, with a
   stored file (``PHOTO_SOURCE_INVALID``).
2. The spool must have room, or the job waits. The stored file is copied into it and must have the size and
   SHA-256 recorded when it was uploaded (``PHOTO_SOURCE_INTEGRITY_FAILED``; ``PHOTO_SOURCE_MISSING`` when
   storage lost it).
3. The sandbox probes the photo and draws the copy. The worker checks both again: the probe against the
   limits, and the copy, which must be one plain baseline JPEG and nothing else
   (``app.domains.media.jpeg``), of exactly the size the probe asks for, with nothing that looks like a web
   page.
4. clamd scans the copy.
5. The copy is stored in ``kbt-media`` under ``photo-copies/<unit>/<copy id>.jpg`` (the same key on every
   attempt). One transaction then finishes the job (only while this claim holds the lease), marks the copy
   READY with its key, size, hash and measures, and appends ``photo.copy.ready``.

A copy that cannot be made ends FAILED with a code (``photo.copy.failed``): whoever writes the post sees it
and may ask again, which makes a new one. A copy already READY or FAILED never changes (a database guard)."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, BinaryIO

from pydantic import ValidationError
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.media import magic
from app.domains.media.context import MediaContext, all_units, unit_context
from app.domains.media.declarations import FORMATS, MediaKind
from app.domains.media.errors import LeaseLost, MediaRejected, SandboxResultInvalid, StorageUnreachable
from app.domains.media.jobs import ClaimedMediaJob, MediaJobKind, MediaJobStatus, finish, renew_lease
from app.domains.media.jpeg import picture_size
from app.domains.media.sandbox_jobs import RESULT_SLACK_SECONDS, digest_of, head_of, run_steps
from app.domains.media.scanner import ScanKind
from app.domains.media.spool import SandboxRun, SpoolFile
from app.infrastructure.models import AssetVersion, MediaJob, PhotoCopy
from app.infrastructure.storage import BUCKETS, ObjectNotFound, ObjectTooLarge, StorageUnavailable
from app.media_sandbox import photo
from app.media_sandbox.limits import PROBE_LIMITS
from app.media_sandbox.probe import ProbeReport, check_probe
from app.media_sandbox.protocol import PHOTO_OUTPUT, JobResult, PhotoCopyStep, ProbeStep, SandboxLimits

log = get_logger("kbt.media.photo_copy")

PHOTO_INPUT = "photo"
PHOTO_MIME = "image/jpeg"
PHOTO_PREFIX = "photo-copies"
# The photo is counted on its own; then the sandbox's output and the worker's private copy of it.
PHOTO_ROOM_BYTES = 2 * photo.OUTPUT_LIMIT_BYTES
PHOTO_WAIT_SECONDS = PROBE_LIMITS.timeout_s + photo.COPY_LIMITS.timeout_s + RESULT_SLACK_SECONDS
STRANDED_BATCH = 50


class PhotoCopyOutcome(StrEnum):
    READY = "READY"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"  # the copy was no longer QUEUED


@dataclass(frozen=True)
class CopyTarget:
    copy_id: uuid.UUID
    business_unit_id: uuid.UUID
    status: str
    asset_version_id: uuid.UUID
    storage_key: str | None
    size_bytes: int
    sha256: str
    extension: str
    scan_status: str

    @property
    def key(self) -> str:
        return copy_key(self.business_unit_id, self.copy_id)


@dataclass(frozen=True)
class Made:
    """A copy stored under its key, ready to be recorded."""

    sha256: str
    size_bytes: int
    width: int
    height: int


@dataclass(frozen=True)
class Failed:
    code: str


Result = Made | Failed


# ----------------------------------------------------------------------------- the job and its answer
def copy_key(business_unit_id: uuid.UUID, copy_id: uuid.UUID) -> str:
    return f"{PHOTO_PREFIX}/{business_unit_id}/{copy_id}.jpg"


def copy_steps(extension: str) -> tuple[ProbeStep, PhotoCopyStep]:
    """The sandbox job of a photo stored with ``extension``: its probe, then the copy."""
    spec = FORMATS.get(extension)
    if spec is None or spec.kind is not MediaKind.IMAGE:
        raise MediaRejected("PHOTO_SOURCE_INVALID")
    common = {"input": PHOTO_INPUT, "demuxer": spec.demuxer}
    return (
        ProbeStep.model_validate({"op": "probe", **common, "expected_kind": "IMAGE"}),
        PhotoCopyStep.model_validate({"op": "photo_copy", **common}),
    )


def judged_copy(result: JobResult) -> tuple[int, int]:
    """The size the copy must have, from the probe as this side reads it. Raises ``MediaRejected`` with the
    code of a step that failed, ``SandboxResultInvalid`` when a passed probe fails the limits."""
    probed, made = result.steps
    if not probed.ok:
        raise MediaRejected(probed.code)
    if not made.ok:
        raise MediaRejected(made.code)
    details = {name: value for name, value in probed.report.items() if name not in ("reasons", "warnings")}
    try:
        report = ProbeReport.model_validate(details)
    except ValidationError:
        raise SandboxResultInvalid("the probe of the photo does not follow the protocol") from None
    if check_probe(report, "IMAGE", SandboxLimits()):
        raise SandboxResultInvalid("a passed photo fails the limits")
    if report.display_width is None or report.display_height is None:
        raise SandboxResultInvalid("a passed photo has no size")
    return photo.copy_size(report.display_width, report.display_height)


def accepted_file(run: SandboxRun, size: tuple[int, int]) -> SpoolFile:
    """The copy of a job that passed: one plain JPEG of ``size`` (the worker's own copy of the output)."""
    output = run.outputs[PHOTO_OUTPUT]  # the spool accepts no other output of a copy that passed
    if picture_size(output.handle) != size:
        raise SandboxResultInvalid("photo.jpg is not of the size its photo asks for")
    if magic.has_markup(head_of(output.handle)):
        raise SandboxResultInvalid("photo.jpg looks like a web page")
    return output


# ---------------------------------------------------------------------------------- the job
class PhotoCopyProcessor:
    def __init__(self, ctx: MediaContext) -> None:
        self.ctx = ctx

    async def handle(self, job: ClaimedMediaJob) -> PhotoCopyOutcome:
        """Process one COPY_PHOTO job. Raises ``TransientMediaError`` (retry), ``LeaseLost`` (stop), or
        anything else for a bug (the worker buries the job: PHOTO_ERROR)."""
        if job.business_unit_id is None or job.target_id is None:
            raise ValueError("a COPY_PHOTO job names its business unit and its copy")
        target = await self._load_target(job.business_unit_id, job.target_id)
        if target is None or target.status != "QUEUED":
            async with self.ctx.database.session(rls=unit_context(job.business_unit_id)) as session:
                await self._finish(session, job)
                await session.commit()
            return PhotoCopyOutcome.SKIPPED
        result: Result
        try:
            result = await self._process(job, target)
        except MediaRejected as exc:
            if isinstance(exc, SandboxResultInvalid):
                # A sandbox that breaks the protocol may be compromised: worth an operator's attention.
                log.error("sandbox_result_invalid", copy_id=str(target.copy_id), detail=exc.detail)
            result = Failed(exc.code)
        try:
            recorded = await self._record(job, target, result)
        except LeaseLost:
            if isinstance(result, Made):
                await self._discard_if_failed(target)  # what this run stored may belong to no copy
            raise
        if isinstance(recorded, Failed) or (recorded is None and isinstance(result, Made)):
            await self._discard_if_failed(target)
        outcome = (
            PhotoCopyOutcome.SKIPPED
            if recorded is None
            else PhotoCopyOutcome.READY
            if isinstance(recorded, Made)
            else PhotoCopyOutcome.FAILED
        )
        log.info(
            "photo_copy_done",
            copy_id=str(target.copy_id),
            outcome=outcome,
            code=recorded.code if isinstance(recorded, Failed) else None,
        )
        return outcome

    async def fail(self, *, business_unit_id: uuid.UUID, copy_id: uuid.UUID, code: str) -> bool:
        """Fail a copy whose job is dead (retries used up, a bug, a lost worker). True when it was still
        QUEUED."""
        target = await self._load_target(business_unit_id, copy_id)
        if target is None or target.status != "QUEUED":
            return False
        async with self.ctx.database.session(rls=unit_context(business_unit_id)) as session:
            uow = UnitOfWork(session, self.ctx.audit)
            recorded = await self._apply(uow, target, Failed(code))
            await uow.commit()
        log.warning("photo_copy_failed", copy_id=str(copy_id), code=code, applied=recorded is not None)
        if recorded is not None:
            await self._discard(target)
        return recorded is not None

    async def stranded(self, *, limit: int = STRANDED_BATCH) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """QUEUED copies that no COPY_PHOTO job will make (it died and the failure did not follow), oldest
        first, as ``(business_unit_id, copy_id)``. ``queue_photo_copy`` inserts both in one transaction."""
        rls = await all_units(self.ctx.database)
        if rls is None:
            return []
        live_job = exists().where(
            MediaJob.kind == MediaJobKind.COPY_PHOTO.value,
            MediaJob.target_id == PhotoCopy.id,
            MediaJob.status.in_((MediaJobStatus.QUEUED.value, MediaJobStatus.RUNNING.value)),
        )
        async with self.ctx.database.session(rls=rls) as session:
            rows = await session.execute(
                select(PhotoCopy.business_unit_id, PhotoCopy.id)
                .where(PhotoCopy.status == "QUEUED", ~live_job)
                .order_by(PhotoCopy.created_at)
                .limit(limit)
            )
            return [(unit_id, copy_id) for unit_id, copy_id in rows.all()]

    # ------------------------------------------------------------------ the lease
    async def _finish(self, session: AsyncSession, job: ClaimedMediaJob) -> None:
        if not await finish(session, job, now=self.ctx.clock.now()):
            raise LeaseLost()

    async def _renew(self, job: ClaimedMediaJob, target: CopyTarget) -> None:
        """Renewed just before the copy is stored: another claim does not start while it is."""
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

    async def _load_target(self, business_unit_id: uuid.UUID, copy_id: uuid.UUID) -> CopyTarget | None:
        async with self.ctx.database.session(rls=unit_context(business_unit_id)) as session:
            row = (
                await session.execute(
                    select(
                        PhotoCopy,
                        AssetVersion.storage_key,
                        AssetVersion.size_bytes,
                        AssetVersion.sha256,
                        AssetVersion.extension,
                        AssetVersion.scan_status,
                    )
                    .join(AssetVersion, AssetVersion.id == PhotoCopy.asset_version_id)
                    .where(PhotoCopy.id == copy_id)
                )
            ).one_or_none()
        if row is None:
            return None
        copy, storage_key, size_bytes, sha256, extension, scan_status = row
        return CopyTarget(
            copy_id=copy.id,
            business_unit_id=copy.business_unit_id,
            status=copy.status,
            asset_version_id=copy.asset_version_id,
            storage_key=storage_key,
            size_bytes=size_bytes,
            sha256=sha256,
            extension=extension,
            scan_status=scan_status,
        )

    # ------------------------------------------------------------------ processing
    async def _process(self, job: ClaimedMediaJob, target: CopyTarget) -> Made:
        if target.storage_key is None or target.scan_status != "CLEAN":
            raise MediaRejected("PHOTO_SOURCE_INVALID")
        steps = copy_steps(target.extension)
        spool = self.ctx.spool
        spool.ensure_space(target.size_bytes + PHOTO_ROOM_BYTES)
        workspace = spool.open_workspace()
        try:
            await self._download(target, target.storage_key, workspace.create_input(PHOTO_INPUT))
            run = await run_steps(self.ctx, workspace, steps, wait_s=PHOTO_WAIT_SECONDS)
            size = judged_copy(run.result)
            output = await asyncio.to_thread(accepted_file, run, size)
            digest = await asyncio.to_thread(digest_of, output.handle)
            await self._scan(output)
            await self._renew(job, target)
            await self._upload(target.key, output.handle)
        finally:
            spool.remove(workspace)
        return Made(sha256=digest, size_bytes=output.size, width=size[0], height=size[1])

    async def _download(self, target: CopyTarget, key: str, handle: BinaryIO) -> None:
        try:
            size = await self.ctx.storage.download_into(
                BUCKETS.media, key, handle, max_bytes=target.size_bytes
            )
        except ObjectNotFound:
            log.error("photo_source_missing", version_id=str(target.asset_version_id))
            raise MediaRejected("PHOTO_SOURCE_MISSING") from None
        except ObjectTooLarge:
            size = -1
        except StorageUnavailable as exc:
            raise StorageUnreachable("STORAGE_UNAVAILABLE") from exc
        if size != target.size_bytes or await asyncio.to_thread(digest_of, handle) != target.sha256:
            # Storage served other bytes than the ones recorded: corruption, or someone else's hand.
            log.error("photo_source_integrity_failed", version_id=str(target.asset_version_id))
            raise MediaRejected("PHOTO_SOURCE_INTEGRITY_FAILED")

    async def _scan(self, output: SpoolFile) -> None:
        verdict = await self.ctx.clamd.scan(output.handle, max_bytes=output.size)
        output.handle.seek(0)
        if verdict.kind is ScanKind.INFECTED:
            # Made by the sandbox from a clean photo: a compromised sandbox, or a false positive.
            log.error("photo_output_detected", signature=verdict.signature)
            raise MediaRejected("PHOTO_OUTPUT_INFECTED")
        if verdict.kind is not ScanKind.CLEAN:
            raise MediaRejected("PHOTO_OUTPUT_UNSCANNABLE")

    async def _upload(self, key: str, handle: BinaryIO) -> None:
        try:
            await self.ctx.storage.upload_from(BUCKETS.media, key, handle, content_type=PHOTO_MIME)
        except StorageUnavailable as exc:
            raise StorageUnreachable("STORAGE_UNAVAILABLE") from exc

    # ------------------------------------------------------------------ recording the outcome
    async def _record(self, job: ClaimedMediaJob, target: CopyTarget, result: Result) -> Result | None:
        """Finish the job and record how the copy ended in one transaction; None when it was already
        decided."""
        async with self.ctx.database.session(rls=unit_context(target.business_unit_id)) as session:
            await self._finish(session, job)
            uow = UnitOfWork(session, self.ctx.audit)
            recorded = await self._apply(uow, target, result)
            await uow.commit()
        return recorded

    async def _apply(self, uow: UnitOfWork, target: CopyTarget, result: Result) -> Result | None:
        copy = (
            await uow.session.execute(
                select(PhotoCopy)
                .where(PhotoCopy.id == target.copy_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if copy is None or copy.status != "QUEUED":
            return None
        metadata: dict[str, Any] = {"asset_version_id": str(target.asset_version_id)}
        if isinstance(result, Made):
            copy.status = "READY"
            copy.storage_key = target.key
            copy.sha256 = result.sha256
            copy.size_bytes = result.size_bytes
            copy.width = result.width
            copy.height = result.height
            metadata |= {"size_bytes": result.size_bytes, "width": result.width, "height": result.height}
        else:
            copy.status = "FAILED"
            copy.error_code = result.code
        copy.updated_at = self.ctx.clock.now()
        await uow.session.flush()
        failed = isinstance(result, Failed)
        uow.record(
            AuditEvent(
                action="photo.copy.failed" if failed else "photo.copy.ready",
                resource_type="photo_copy",
                resource_id=str(target.copy_id),
                outcome=Outcome.FAILED if failed else Outcome.SUCCESS,
                actor_type=ActorType.SYSTEM,
                business_unit_id=target.business_unit_id,
                reason_code=result.code if isinstance(result, Failed) else None,
                metadata=metadata,
            )
        )
        return result

    # ------------------------------------------------------------------ after the outcome
    async def _discard(self, target: CopyTarget) -> None:
        """Best effort, once the copy ended FAILED (final): remove what an attempt whose outcome was never
        recorded may have stored under its key."""
        try:
            await self.ctx.storage.delete(BUCKETS.media, target.key)
        except StorageUnavailable as exc:
            # The message is an error code or class name only (StorageError).
            log.warning("photo_copy_leftovers_kept", copy_id=str(target.copy_id), error=str(exc)[:60])

    async def _discard_if_failed(self, target: CopyTarget) -> None:
        """A copy that ended FAILED keeps nothing; a QUEUED one keeps the object (its next attempt overwrites
        the same key); a READY one owns it."""
        current = await self._load_target(target.business_unit_id, target.copy_id)
        if current is not None and current.status == "FAILED":
            await self._discard(current)


__all__ = [
    "PHOTO_INPUT",
    "PHOTO_PREFIX",
    "PhotoCopyOutcome",
    "PhotoCopyProcessor",
    "accepted_file",
    "copy_key",
    "copy_steps",
    "judged_copy",
]
