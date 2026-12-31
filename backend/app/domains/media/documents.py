"""SCAN_DOCUMENT jobs: the malware scan of a proof a person sent to the API (docs/phase-4/DESIGN.md section
5.8; ``app.domains.clients.proofs``).

The API is not on the storage network (ADR-012): it stores the proof's row (SCANNING, with its random key) and
stages the bytes in ``client_document_uploads``. One job, in order, each step failing closed:

1. The proof must still be SCANNING (anything else: its staged bytes, if any, are removed and the job is
done).
   Its staged bytes must be there and be the ones its row describes, by size and SHA-256; otherwise it is
   REJECTED (``SCAN_SOURCE_MISSING``, ``SCAN_SOURCE_INTEGRITY_FAILED``).
2. clamd scans the bytes, with signatures recent enough where that fails closed (``scanner_version``). An
   unreachable clamd is retried (the proof stays SCANNING and is never handed out); a detection makes it
   INFECTED, a file clamd cannot read whole makes it REJECTED (``SCAN_LIMIT_EXCEEDED``).
3. A clean proof is stored in ``kbt-media`` under its key (the same on every attempt), with its type as the
   API recognised it; an infected or rejected one is stored nowhere.
4. One transaction finishes the job (only while this claim holds the lease), records the verdict, removes the
   staged bytes and appends ``client.document.scanned``.

A proof whose job dies is rejected by ``fail`` (``SCAN_UNAVAILABLE`` or ``SCAN_ERROR``); ``stranded`` finds
the SCANNING proofs no job will scan, and the worker's reclaim rejects them. A rejected or infected proof is
final: the person sends it again. Scanning needs clamd alone, never the sandbox or the spool.

The media worker's role reads a proof's id, unit, purpose, key, type, size, digest and status, never who sent
it.
"""

from __future__ import annotations

import hashlib
import io
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy import delete, exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.media.context import MediaContext, all_units, unit_context
from app.domains.media.errors import LeaseLost, MediaRejected, StorageUnreachable
from app.domains.media.ingest import scanner_version
from app.domains.media.jobs import ClaimedMediaJob, MediaJobKind, MediaJobStatus, finish, renew_lease
from app.domains.media.scanner import ScanKind
from app.infrastructure.models import ClientDocumentFile, ClientDocumentUpload, MediaJob
from app.infrastructure.storage import BUCKETS, StorageUnavailable

log = get_logger("kbt.media.documents")

# The last one belongs to a cost (app.domains.finance.proofs).
PROOF_PURPOSES = ("PAYMENT_PROOF", "WITHHOLDING_PROOF", "ACCEPTANCE_PROOF", "EXPENSE_PROOF")
RESOURCE_TYPE = "client_document_file"
STRANDED_BATCH = 50


class DocumentOutcome(StrEnum):
    CLEAN = "CLEAN"
    INFECTED = "INFECTED"
    REJECTED = "REJECTED"
    SKIPPED = "SKIPPED"  # the proof was no longer SCANNING


@dataclass(frozen=True)
class DocumentTarget:
    file_id: uuid.UUID
    business_unit_id: uuid.UUID
    purpose: str
    storage_key: str
    mime_type: str
    size_bytes: int
    sha256: str
    scan_status: str


@dataclass(frozen=True)
class Verdict:
    """How a scan ended: the status to record, and the detection's name or the rejection's code."""

    status: DocumentOutcome
    signature: str | None = None
    code: str | None = None


class DocumentScanner:
    def __init__(self, ctx: MediaContext) -> None:
        self.ctx = ctx

    # ------------------------------------------------------------------ the job
    async def handle(self, job: ClaimedMediaJob) -> DocumentOutcome:
        """Process one SCAN_DOCUMENT job. Raises ``TransientMediaError`` (retry), ``LeaseLost`` (stop), or
        anything else for a bug (the worker buries the job: SCAN_ERROR)."""
        if job.business_unit_id is None or job.target_id is None:
            raise ValueError("a SCAN_DOCUMENT job names its business unit and its file")
        target, content = await self._load(job.business_unit_id, job.target_id)
        if target is None or target.scan_status != "SCANNING":
            async with self.ctx.database.session(rls=unit_context(job.business_unit_id)) as session:
                await self._finish(session, job)
                await _unstage(session, job.target_id)
                await session.commit()
            return DocumentOutcome.SKIPPED
        try:
            verdict = await self._scan(job, target, content)
        except MediaRejected as exc:
            verdict = Verdict(DocumentOutcome.REJECTED, code=exc.code)
        async with self.ctx.database.session(rls=unit_context(target.business_unit_id)) as session:
            await self._finish(session, job)
            uow = UnitOfWork(session, self.ctx.audit)
            recorded = await self._apply(uow, target, verdict)
            await uow.commit()
        outcome = DocumentOutcome.SKIPPED if recorded is None else recorded.status
        log.info("document_scanned", file_id=str(target.file_id), outcome=outcome, code=verdict.code)
        if outcome is DocumentOutcome.SKIPPED:
            current, _ = await self._load(target.business_unit_id, target.file_id, with_content=False)
            final = current is not None and current.scan_status in ("INFECTED", "REJECTED")
        else:
            final = outcome is not DocumentOutcome.CLEAN
        if final:
            await self._discard(target)  # what an attempt whose outcome was never recorded may have stored
        return outcome

    async def fail(self, *, business_unit_id: uuid.UUID, file_id: uuid.UUID, code: str) -> bool:
        """Reject a proof whose job is dead (retries used up, a bug, a lost worker). True when it was still
        SCANNING."""
        target, _ = await self._load(business_unit_id, file_id, with_content=False)
        if target is None or target.scan_status != "SCANNING":
            return False
        async with self.ctx.database.session(rls=unit_context(business_unit_id)) as session:
            uow = UnitOfWork(session, self.ctx.audit)
            recorded = await self._apply(uow, target, Verdict(DocumentOutcome.REJECTED, code=code))
            await uow.commit()
        log.warning("document_rejected", file_id=str(file_id), code=code, applied=recorded is not None)
        if recorded is not None:
            await self._discard(target)
        return recorded is not None

    async def stranded(self, *, limit: int = STRANDED_BATCH) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """SCANNING proofs that no SCAN_DOCUMENT job will scan (none is QUEUED or RUNNING: it died and the
        rejection did not follow), oldest first, as ``(business_unit_id, file_id)``. The API inserts the proof
        and its job in one transaction."""
        rls = await all_units(self.ctx.database)
        if rls is None:
            return []
        live_job = exists().where(
            MediaJob.kind == MediaJobKind.SCAN_DOCUMENT.value,
            MediaJob.target_id == ClientDocumentFile.id,
            MediaJob.status.in_((MediaJobStatus.QUEUED.value, MediaJobStatus.RUNNING.value)),
        )
        async with self.ctx.database.session(rls=rls) as session:
            rows = await session.execute(
                select(ClientDocumentFile.business_unit_id, ClientDocumentFile.id)
                .where(
                    ClientDocumentFile.scan_status == "SCANNING",
                    ClientDocumentFile.purpose.in_(PROOF_PURPOSES),
                    ~live_job,
                )
                .order_by(ClientDocumentFile.created_at)
                .limit(limit)
            )
            return [(unit_id, file_id) for unit_id, file_id in rows.all()]

    # ------------------------------------------------------------------ reading
    async def _load(
        self, business_unit_id: uuid.UUID, file_id: uuid.UUID, *, with_content: bool = True
    ) -> tuple[DocumentTarget | None, bytes | None]:
        """The proof (the columns the media role reads) and its staged bytes, if any."""
        columns: list[Any] = [
            ClientDocumentFile.id,
            ClientDocumentFile.business_unit_id,
            ClientDocumentFile.purpose,
            ClientDocumentFile.storage_key,
            ClientDocumentFile.mime_type,
            ClientDocumentFile.size_bytes,
            ClientDocumentFile.sha256,
            ClientDocumentFile.scan_status,
        ]
        statement = select(*columns).where(
            ClientDocumentFile.id == file_id, ClientDocumentFile.purpose.in_(PROOF_PURPOSES)
        )
        if with_content:
            statement = statement.add_columns(ClientDocumentUpload.content).outerjoin(
                ClientDocumentUpload, ClientDocumentUpload.file_id == ClientDocumentFile.id
            )
        async with self.ctx.database.session(rls=unit_context(business_unit_id)) as session:
            row = (await session.execute(statement)).one_or_none()
        if row is None or row.storage_key is None:
            return None, None
        target = DocumentTarget(
            file_id=row.id,
            business_unit_id=row.business_unit_id,
            purpose=row.purpose,
            storage_key=row.storage_key,
            mime_type=row.mime_type,
            size_bytes=row.size_bytes,
            sha256=row.sha256,
            scan_status=row.scan_status,
        )
        content = row.content if with_content else None
        return target, None if content is None else bytes(content)

    # ------------------------------------------------------------------ scanning
    async def _scan(self, job: ClaimedMediaJob, target: DocumentTarget, content: bytes | None) -> Verdict:
        if content is None:
            log.error("document_source_missing", file_id=str(target.file_id))
            raise MediaRejected("SCAN_SOURCE_MISSING")
        if len(content) != target.size_bytes or hashlib.sha256(content).hexdigest() != target.sha256:
            log.error("document_source_integrity_failed", file_id=str(target.file_id))
            raise MediaRejected("SCAN_SOURCE_INTEGRITY_FAILED")
        await scanner_version(self.ctx)
        verdict = await self.ctx.clamd.scan(io.BytesIO(content), max_bytes=target.size_bytes)
        if verdict.kind is ScanKind.INFECTED:
            log.warning("document_detected", file_id=str(target.file_id), signature=verdict.signature)
            return Verdict(DocumentOutcome.INFECTED, signature=verdict.signature, code="MALWARE_DETECTED")
        if verdict.kind is not ScanKind.CLEAN:
            return Verdict(DocumentOutcome.REJECTED, code="SCAN_LIMIT_EXCEEDED")
        await self._renew(job, target)
        await self._upload(target, content)
        return Verdict(DocumentOutcome.CLEAN)

    async def _renew(self, job: ClaimedMediaJob, target: DocumentTarget) -> None:
        """Renewed just before the proof is stored: another claim does not start while it is."""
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

    async def _upload(self, target: DocumentTarget, content: bytes) -> None:
        try:
            await self.ctx.storage.upload_from(
                BUCKETS.media, target.storage_key, io.BytesIO(content), content_type=target.mime_type
            )
        except StorageUnavailable as exc:
            raise StorageUnreachable("STORAGE_UNAVAILABLE") from exc

    # ------------------------------------------------------------------ recording the verdict
    async def _finish(self, session: AsyncSession, job: ClaimedMediaJob) -> None:
        if not await finish(session, job, now=self.ctx.clock.now()):
            raise LeaseLost()

    async def _apply(self, uow: UnitOfWork, target: DocumentTarget, verdict: Verdict) -> Verdict | None:
        """Record the verdict on a proof still SCANNING and remove its staged bytes; None when it was already
        decided (the bytes are removed all the same)."""
        session = uow.session
        now = self.ctx.clock.now()
        status = (
            await session.execute(
                select(ClientDocumentFile.scan_status)
                .where(ClientDocumentFile.id == target.file_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        await _unstage(session, target.file_id)
        if status != "SCANNING":
            return None
        await session.execute(
            update(ClientDocumentFile)
            .where(ClientDocumentFile.id == target.file_id)
            .values(scan_status=verdict.status.value, scanned_at=now, updated_at=now)
        )
        metadata: dict[str, Any] = {"purpose": target.purpose, "scan_status": verdict.status.value}
        if verdict.signature is not None:
            metadata["signature"] = verdict.signature
        if verdict.status is DocumentOutcome.REJECTED:
            metadata["code"] = verdict.code
        clean = verdict.status is DocumentOutcome.CLEAN
        uow.record(
            AuditEvent(
                action="client.document.scanned",
                resource_type=RESOURCE_TYPE,
                resource_id=str(target.file_id),
                outcome=Outcome.SUCCESS if clean else Outcome.FAILED,
                actor_type=ActorType.SYSTEM,
                business_unit_id=target.business_unit_id,
                reason_code=None if clean else verdict.code,
                metadata=metadata,
            )
        )
        return verdict

    async def _discard(self, target: DocumentTarget) -> None:
        """Best effort, once a proof ended INFECTED or REJECTED (final): remove what an attempt whose outcome
        was never recorded may have stored under its key."""
        try:
            await self.ctx.storage.delete(BUCKETS.media, target.storage_key)
        except StorageUnavailable as exc:
            # The message is an error code or class name only (StorageError).
            log.warning("document_leftovers_kept", file_id=str(target.file_id), error=str(exc)[:60])


async def _unstage(session: AsyncSession, file_id: uuid.UUID) -> None:
    await session.execute(delete(ClientDocumentUpload).where(ClientDocumentUpload.file_id == file_id))


__all__ = ["PROOF_PURPOSES", "DocumentOutcome", "DocumentScanner", "Verdict"]
