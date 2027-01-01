"""COPY_PHOTO and COPY_VIDEO jobs: the copy of a photo or a video that goes out with a post
(docs/phase-8/DESIGN.md section 8, docs/phase-10/DESIGN.md section 6), without the place, the camera or a
word of the original in it. The original in the library stays as it is. What a copy of each kind is made
of, and what is accepted as one, is its maker's: ``app.domains.media.photo_copy`` and
``app.domains.media.video_copy``.

One job, in order, each step failing closed (``<KIND>`` is ``PHOTO`` or ``VIDEO``):

1. The copy must still be QUEUED (anything else: the job is done, nothing changes) and its file CLEAN and
   stored (``<KIND>_SOURCE_INVALID``).
2. The spool must have room, or the job waits. The stored file is copied into it and must have the size and
   SHA-256 recorded when it was uploaded (``<KIND>_SOURCE_INTEGRITY_FAILED``; ``<KIND>_SOURCE_MISSING`` when
   storage lost it).
3. The sandbox probes the file and makes the copy. The worker checks both again and reads the copy itself: the
   maker accepts only what has nothing of the original but its picture or its film.
4. clamd scans the copy.
5. The copy is stored in ``kbt-media`` under ``<kind>-copies/<unit>/<copy id>.<extension>`` (the same key on
   every attempt). One transaction then finishes the job (only while this claim holds the lease), marks the
   copy READY with its key, size, hash and measures, and appends ``<kind>.copy.ready``.

A copy that cannot be made ends FAILED with a code (``<kind>.copy.failed``): whoever writes the post sees it
and may ask again, which makes a new one. A copy already READY or FAILED never changes (a database guard)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, BinaryIO

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.media.context import MediaContext, all_units, unit_context
from app.domains.media.errors import LeaseLost, MediaRejected, SandboxResultInvalid, StorageUnreachable
from app.domains.media.jobs import ClaimedMediaJob, MediaJobKind, MediaJobStatus, finish, renew_lease
from app.domains.media.sandbox_jobs import digest_of, run_steps
from app.domains.media.scanner import ScanKind
from app.domains.media.spool import SandboxRun, SpoolFile
from app.infrastructure.models import AssetVersion, MediaJob, PhotoCopy
from app.infrastructure.storage import BUCKETS, ObjectNotFound, ObjectTooLarge, StorageUnavailable
from app.media_sandbox.protocol import Step

log = get_logger("kbt.media.copies")

STRANDED_BATCH = 50


class CopyOutcome(StrEnum):
    READY = "READY"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"  # the copy was no longer QUEUED


@dataclass(frozen=True)
class CopyMaker:
    """What is different between a photo and a video."""

    kind: str  # as ``photo_copies`` says it: PHOTO or VIDEO
    job: MediaJobKind
    input: str  # its name in the spool
    wait_seconds: float  # for the sandbox
    room: Callable[[int], int]  # what the spool must hold besides the file itself, from its size
    steps: Callable[[str], tuple[Step, ...]]  # of a file stored with this extension
    accepted: Callable[[SandboxRun], tuple[SpoolFile, tuple[int, int]]]  # the copy, and how large it is shown
    extension: Callable[[str], str]  # of the copy, from the one of the file
    content_type: Callable[[str], str]

    @property
    def resource(self) -> str:
        return f"{self.kind.lower()}_copy"

    def code(self, what: str) -> str:
        return f"{self.kind}_{what}"

    def key(self, business_unit_id: uuid.UUID, copy_id: uuid.UUID, extension: str) -> str:
        return f"{self.kind.lower()}-copies/{business_unit_id}/{copy_id}.{self.extension(extension)}"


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
    key: str  # where the copy is stored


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


# ---------------------------------------------------------------------------------- the job
class CopyProcessor:
    def __init__(self, ctx: MediaContext, maker: CopyMaker) -> None:
        self.ctx = ctx
        self.maker = maker

    async def handle(self, job: ClaimedMediaJob) -> CopyOutcome:
        """Process one job of the maker's kind. Raises ``TransientMediaError`` (retry), ``LeaseLost`` (stop),
        or anything else for a bug (the worker buries the job: ``<KIND>_ERROR``)."""
        if job.business_unit_id is None or job.target_id is None:
            raise ValueError(f"a {self.maker.job.value} job names its business unit and its copy")
        target = await self._load_target(job.business_unit_id, job.target_id)
        if target is None or target.status != "QUEUED":
            async with self.ctx.database.session(rls=unit_context(job.business_unit_id)) as session:
                await self._finish(session, job)
                await session.commit()
            return CopyOutcome.SKIPPED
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
            CopyOutcome.SKIPPED
            if recorded is None
            else CopyOutcome.READY
            if isinstance(recorded, Made)
            else CopyOutcome.FAILED
        )
        log.info(
            f"{self.maker.resource}_done",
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
        log.warning(
            f"{self.maker.resource}_failed", copy_id=str(copy_id), code=code, applied=recorded is not None
        )
        if recorded is not None:
            await self._discard(target)
        return recorded is not None

    async def stranded(self, *, limit: int = STRANDED_BATCH) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """QUEUED copies that no job will make (it died and the failure did not follow), oldest first, as
        ``(business_unit_id, copy_id)``. ``queue_copy`` inserts both in one transaction."""
        rls = await all_units(self.ctx.database)
        if rls is None:
            return []
        live_job = exists().where(
            MediaJob.kind == self.maker.job.value,
            MediaJob.target_id == PhotoCopy.id,
            MediaJob.status.in_((MediaJobStatus.QUEUED.value, MediaJobStatus.RUNNING.value)),
        )
        async with self.ctx.database.session(rls=rls) as session:
            rows = await session.execute(
                select(PhotoCopy.business_unit_id, PhotoCopy.id)
                .where(PhotoCopy.kind == self.maker.kind, PhotoCopy.status == "QUEUED", ~live_job)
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
                    .where(PhotoCopy.id == copy_id, PhotoCopy.kind == self.maker.kind)
                )
            ).one_or_none()
        if row is None:
            return None
        copy, storage_key, size_bytes, sha256, extension, scan_status = row
        return CopyTarget(
            key=self.maker.key(copy.business_unit_id, copy.id, extension),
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
            raise MediaRejected(self.maker.code("SOURCE_INVALID"))
        steps = self.maker.steps(target.extension)
        spool = self.ctx.spool
        spool.ensure_space(target.size_bytes + self.maker.room(target.size_bytes))
        workspace = spool.open_workspace()
        try:
            await self._download(target, target.storage_key, workspace.create_input(self.maker.input))
            run = await run_steps(self.ctx, workspace, steps, wait_s=self.maker.wait_seconds)
            output, size = await asyncio.to_thread(self.maker.accepted, run)
            digest = await asyncio.to_thread(digest_of, output.handle)
            await self._scan(output)
            await self._renew(job, target)
            await self._upload(target, output.handle)
        finally:
            spool.remove(workspace)
        return Made(sha256=digest, size_bytes=output.size, width=size[0], height=size[1])

    async def _download(self, target: CopyTarget, key: str, handle: BinaryIO) -> None:
        try:
            size = await self.ctx.storage.download_into(
                BUCKETS.media, key, handle, max_bytes=target.size_bytes
            )
        except ObjectNotFound:
            log.error(self.maker.code("SOURCE_MISSING").lower(), version_id=str(target.asset_version_id))
            raise MediaRejected(self.maker.code("SOURCE_MISSING")) from None
        except ObjectTooLarge:
            size = -1
        except StorageUnavailable as exc:
            raise StorageUnreachable("STORAGE_UNAVAILABLE") from exc
        if size != target.size_bytes or await asyncio.to_thread(digest_of, handle) != target.sha256:
            # Storage served other bytes than the ones recorded: corruption, or someone else's hand.
            log.error(
                self.maker.code("SOURCE_INTEGRITY_FAILED").lower(), version_id=str(target.asset_version_id)
            )
            raise MediaRejected(self.maker.code("SOURCE_INTEGRITY_FAILED"))

    async def _scan(self, output: SpoolFile) -> None:
        verdict = await self.ctx.clamd.scan(output.handle, max_bytes=output.size)
        output.handle.seek(0)
        if verdict.kind is ScanKind.INFECTED:
            # Made by the sandbox from a clean file: a compromised sandbox, or a false positive.
            log.error(self.maker.code("OUTPUT_DETECTED").lower(), signature=verdict.signature)
            raise MediaRejected(self.maker.code("OUTPUT_INFECTED"))
        if verdict.kind is not ScanKind.CLEAN:
            raise MediaRejected(self.maker.code("OUTPUT_UNSCANNABLE"))

    async def _upload(self, target: CopyTarget, handle: BinaryIO) -> None:
        try:
            await self.ctx.storage.upload_from(
                BUCKETS.media, target.key, handle, content_type=self.maker.content_type(target.extension)
            )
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
                action=f"{self.maker.kind.lower()}.copy.{'failed' if failed else 'ready'}",
                resource_type=self.maker.resource,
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
            log.warning(
                f"{self.maker.resource}_leftovers_kept", copy_id=str(target.copy_id), error=str(exc)[:60]
            )

    async def _discard_if_failed(self, target: CopyTarget) -> None:
        """A copy that ended FAILED keeps nothing; a QUEUED one keeps the object (its next attempt overwrites
        the same key); a READY one owns it."""
        current = await self._load_target(target.business_unit_id, target.copy_id)
        if current is not None and current.status == "FAILED":
            await self._discard(current)


__all__ = ["CopyMaker", "CopyOutcome", "CopyProcessor"]
