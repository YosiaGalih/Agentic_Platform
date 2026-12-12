"""INGEST jobs: an uploaded file from ``kbt-incoming`` to a CLEAN, QUARANTINED or REJECTED version
(docs/phase-2/DESIGN.md sections 4 to 6, 15 and 19).

One job, in order, each step failing closed:

1. The version must still be SCANNING (anything else: the job is done, nothing changes).
2. The spool must hold the file and the outputs, or the job waits (``SpoolFull``).
3. The upload is copied into the spool, no more than its declared size; its size and SHA-256 must match the
   declaration, its first bytes the format of its extension, and they must not look like a web page.
4. clamd scans it (with signatures recent enough where that fails closed); a detection quarantines it.
5. The sandbox probes it against the limits, decodes it completely and makes its derivatives. The worker
   checks the result again: the probe and decode reports against the same limits, each output against its
   format. The duration stored is the decoded one, not the one the headers claim.
6. The original and the derivatives are stored in ``kbt-media``; one transaction then finishes the job (only
   while this claim holds the lease), updates the version and the asset, notifies the uploader and appends
   the audit event.
7. The incoming object is removed (the retention purge catches what this misses). A version that ends
   otherwise than CLEAN keeps nothing an earlier attempt stored for it (``_discard``): retries overwrite the
   same keys, so only an attempt whose outcome was never recorded leaves objects behind.

A version whose job dies (retries used up, a bug, a lost worker) is rejected by ``fail``, at once by the
worker that saw it die; ``stranded`` finds the versions that rejection missed (the worker stopped in between)
and the worker's periodic reclaim rejects them too, so no uploaded version stays SCANNING for good.

Transient failures (storage, clamd, the sandbox, the spool) raise ``TransientMediaError`` and the job is
retried; every other failure of the file is a rejection with its code.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, BinaryIO

from pydantic import ValidationError
from sqlalchemy import exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.agents.notifications import NotificationKind, asset_link, notify
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.media import magic
from app.domains.media.context import MediaContext, all_units, unit_context
from app.domains.media.declarations import FORMATS, MediaKind
from app.domains.media.errors import (
    LeaseLost,
    MediaRejected,
    SandboxResultInvalid,
    SandboxUnavailable,
    ScannerUnavailable,
    StorageUnreachable,
)
from app.domains.media.jobs import ClaimedMediaJob, MediaJobKind, MediaJobStatus, finish
from app.domains.media.limits import MediaLimits
from app.domains.media.scanner import ClamdVersion, ScanKind
from app.domains.media.spool import OUTPUT_ALLOWANCE_BYTES, SandboxRun, SpoolFile, Workspace
from app.infrastructure.models import Asset, AssetVersion, MediaJob, UploadIntent
from app.infrastructure.storage import BUCKETS, ObjectNotFound, ObjectTooLarge, StorageUnavailable
from app.media_sandbox import derivatives
from app.media_sandbox.decode import DecodeReport, check_decode
from app.media_sandbox.limits import DERIVATIVE_LIMITS, PROBE_LIMITS
from app.media_sandbox.probe import ProbeReport, check_probe, warnings
from app.media_sandbox.protocol import (
    PROTOCOL_VERSION,
    DecodeStep,
    DerivativesStep,
    JobEnvelope,
    ProbeStep,
    SandboxLimits,
    Step,
)
from app.media_sandbox.runner import DECODE_MIN_TIMEOUT_SECONDS, DECODE_TIME_FACTOR

log = get_logger("kbt.media.ingest")

_HASH_CHUNK = 1024 * 1024
_RESULT_SLACK_SECONDS = 60
_IMAGE_DECODE_SECONDS = 60
_TEXT_COLUMN = 60  # scanner_engine, scanner_signatures, ffmpeg_version
# What each derivative must sniff as, and the type it is stored with.
_OUTPUT_FORMATS = {
    derivatives.THUMBNAIL_NAME: ("jpeg", "image/jpeg"),
    derivatives.PREVIEW_NAME: ("mp4", "video/mp4"),
}


# Stranded versions rejected per reclaim (every minute); a backlog drains over a few of them.
STRANDED_BATCH = 50


class IngestOutcome(StrEnum):
    CLEAN = "CLEAN"
    QUARANTINED = "QUARANTINED"
    REJECTED = "REJECTED"
    SKIPPED = "SKIPPED"  # the version was no longer SCANNING


@dataclass(frozen=True)
class Target:
    """What the job needs of its version, read under the unit's RLS context."""

    version_id: uuid.UUID
    asset_id: uuid.UUID
    business_unit_id: uuid.UUID
    upload_intent_id: uuid.UUID | None
    kind: str
    title: str
    extension: str
    size_bytes: int
    sha256: str
    scan_status: str
    created_by: uuid.UUID | None


@dataclass(frozen=True)
class Clean:
    storage_key: str
    thumbnail_key: str | None
    preview_key: str | None
    report: ProbeReport
    probe: dict[str, Any]
    scanner: ClamdVersion
    ffmpeg_version: str | None


@dataclass(frozen=True)
class Quarantined:
    code: str
    signature: str | None
    quarantine_key: str
    scanner: ClamdVersion


@dataclass(frozen=True)
class Rejected:
    code: str


Result = Clean | Quarantined | Rejected


def sandbox_limits(limits: MediaLimits) -> SandboxLimits:
    return SandboxLimits(
        video_max_seconds=limits.video_max_seconds,
        video_max_long_side=limits.video_max_long_side,
        video_max_short_side=limits.video_max_short_side,
        video_max_fps=limits.video_max_fps,
        video_max_audio_streams=limits.video_max_audio_streams,
        image_max_side=limits.image_max_side,
        image_max_pixels=limits.image_max_pixels,
        audio_max_seconds=limits.audio_max_seconds,
    )


def decode_cap(kind: MediaKind, limits: MediaLimits) -> int:
    """The job's decode cap: three times the longest accepted duration (the sandbox lowers it to three times
    the probed duration), a minute for an image."""
    if kind is MediaKind.VIDEO:
        return max(DECODE_MIN_TIMEOUT_SECONDS, DECODE_TIME_FACTOR * limits.video_max_seconds)
    if kind is MediaKind.AUDIO:
        return max(DECODE_MIN_TIMEOUT_SECONDS, DECODE_TIME_FACTOR * limits.audio_max_seconds)
    return _IMAGE_DECODE_SECONDS


def ingest_steps(kind: MediaKind, demuxer: str, source: str, limits: MediaLimits) -> list[Step]:
    """Probe, decode and (video, image) derivatives: one sandbox job per upload."""
    common = {"input": source, "demuxer": demuxer}
    steps: list[Step] = [
        ProbeStep.model_validate({"op": "probe", **common, "expected_kind": kind.value}),
        DecodeStep.model_validate(
            {"op": "decode", **common, "kind": kind.value, "timeout_s": decode_cap(kind, limits)}
        ),
    ]
    if kind is not MediaKind.AUDIO:
        steps.append(DerivativesStep.model_validate({"op": "derivatives", **common, "kind": kind.value}))
    return steps


def wait_seconds(kind: MediaKind, limits: MediaLimits) -> float:
    """How long the sandbox may take at most: every step at its own limit, plus a minute."""
    outputs = {MediaKind.VIDEO: 2, MediaKind.IMAGE: 1, MediaKind.AUDIO: 0}[kind]
    return (
        PROBE_LIMITS.timeout_s
        + decode_cap(kind, limits)
        + outputs * DERIVATIVE_LIMITS.timeout_s
        + _RESULT_SLACK_SECONDS
    )


def media_prefix(target: Target) -> str:
    return f"{target.business_unit_id}/{target.asset_id}/{target.version_id}"


def quarantine_key(target: Target) -> str:
    return f"{target.business_unit_id}/{target.version_id}"


def _digest_and_head(handle: BinaryIO) -> tuple[str, bytes]:
    handle.seek(0)
    digest = hashlib.sha256()
    head = b""
    while chunk := handle.read(_HASH_CHUNK):
        if len(head) < magic.RESOURCE_HEADER_BYTES:
            head += chunk[: magic.RESOURCE_HEADER_BYTES - len(head)]
        digest.update(chunk)
    handle.seek(0)
    return digest.hexdigest(), head


def _head(handle: BinaryIO) -> bytes:
    handle.seek(0)
    head = handle.read(magic.RESOURCE_HEADER_BYTES)
    handle.seek(0)
    return head


def _text(value: str | None) -> str | None:
    return value[:_TEXT_COLUMN] if value else None


class IngestProcessor:
    def __init__(self, ctx: MediaContext) -> None:
        self.ctx = ctx

    # ------------------------------------------------------------------ the job
    async def handle(self, job: ClaimedMediaJob) -> IngestOutcome:
        """Process one INGEST job; returns an ``IngestOutcome``. Raises ``TransientMediaError`` (retry),
        ``LeaseLost`` (stop), or anything else for a bug (the worker buries the job: INGEST_FAILED)."""
        if job.business_unit_id is None or job.target_id is None:
            raise ValueError("an INGEST job names its business unit and its version")
        target = await self._load_target(job.business_unit_id, job.target_id)
        if target is None or target.scan_status != "SCANNING":
            async with self.ctx.database.session(rls=unit_context(job.business_unit_id)) as session:
                await self._finish(session, job)
                await session.commit()
            return IngestOutcome.SKIPPED
        try:
            result = await self._process(target)
        except MediaRejected as exc:
            if isinstance(exc, SandboxResultInvalid):
                # A sandbox that breaks the protocol may be compromised: worth an operator's attention.
                log.error("sandbox_result_invalid", version_id=str(target.version_id), detail=exc.detail)
            result = Rejected(exc.code)
        try:
            applied = await self._record(job, target, result)
        except LeaseLost:
            if isinstance(result, Clean):
                await self._discard_if_decided(target)  # what this run stored may belong to no version
            raise
        outcome = _outcome(result) if applied else IngestOutcome.SKIPPED
        log.info("ingest_done", version_id=str(target.version_id), outcome=outcome, code=_code(result))
        if applied and not isinstance(result, Clean):
            await self._discard(target, rejected=isinstance(result, Rejected))
        elif not applied and isinstance(result, Clean):
            await self._discard_if_decided(target)
        await self._purge_incoming(target)
        return outcome

    async def fail(self, *, business_unit_id: uuid.UUID, version_id: uuid.UUID, code: str) -> bool:
        """Reject a version whose job is dead (retries exhausted, a bug, a lost worker). True when it was
        still SCANNING. The incoming object stays for the retention purge."""
        target = await self._load_target(business_unit_id, version_id)
        if target is None or target.scan_status != "SCANNING":
            return False
        async with self.ctx.database.session(rls=unit_context(business_unit_id)) as session:
            uow = UnitOfWork(session, self.ctx.audit)
            applied = await self._apply(uow, target, Rejected(code))
            await uow.commit()
        log.warning("ingest_failed", version_id=str(version_id), code=code, applied=applied)
        if applied:
            await self._discard(target, rejected=True)
        return applied

    async def stranded(self, *, limit: int = STRANDED_BATCH) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """Uploaded versions still SCANNING that no INGEST job will finish (none is QUEUED or RUNNING: it died
        and its rejection did not follow, or it is gone), oldest first, as ``(business_unit_id, version_id)``.
        The API inserts a version and its job in one transaction, so a live upload always has its job."""
        rls = await all_units(self.ctx.database)
        if rls is None:
            return []
        live_job = exists().where(
            MediaJob.kind == MediaJobKind.INGEST.value,
            MediaJob.target_id == AssetVersion.id,
            MediaJob.status.in_((MediaJobStatus.QUEUED.value, MediaJobStatus.RUNNING.value)),
        )
        async with self.ctx.database.session(rls=rls) as session:
            rows = await session.execute(
                select(AssetVersion.business_unit_id, AssetVersion.id)
                .where(AssetVersion.scan_status == "SCANNING", AssetVersion.provenance == "UPLOAD", ~live_job)
                .order_by(AssetVersion.created_at)
                .limit(limit)
            )
            return [(unit_id, version_id) for unit_id, version_id in rows.all()]

    async def _finish(self, session: AsyncSession, job: ClaimedMediaJob) -> None:
        """Mark the job DONE in the transaction that records its outcome, only while this claim holds it."""
        if not await finish(session, job, now=self.ctx.clock.now()):
            raise LeaseLost()

    async def _record(self, job: ClaimedMediaJob, target: Target, result: Result) -> bool:
        """Finish the job and record its outcome in one transaction. False: the version was already decided
        (its outcome is someone else's)."""
        async with self.ctx.database.session(rls=unit_context(target.business_unit_id)) as session:
            await self._finish(session, job)
            uow = UnitOfWork(session, self.ctx.audit)
            applied = await self._apply(uow, target, result)
            await uow.commit()
        return applied

    async def _load_target(self, business_unit_id: uuid.UUID, version_id: uuid.UUID) -> Target | None:
        async with self.ctx.database.session(rls=unit_context(business_unit_id)) as session:
            row = (
                await session.execute(
                    select(AssetVersion, Asset)
                    .join(Asset, Asset.id == AssetVersion.asset_id)
                    .where(AssetVersion.id == version_id)
                )
            ).one_or_none()
        if row is None:
            return None
        version, asset = row
        return Target(
            version_id=version.id,
            asset_id=asset.id,
            business_unit_id=version.business_unit_id,
            upload_intent_id=version.upload_intent_id,
            kind=asset.kind,
            title=asset.title,
            extension=version.extension,
            size_bytes=version.size_bytes,
            sha256=version.sha256,
            scan_status=version.scan_status,
            created_by=asset.created_by,
        )

    # ------------------------------------------------------------------ processing
    async def _process(self, target: Target) -> Result:
        if target.upload_intent_id is None:
            raise ValueError("an INGEST job targets an uploaded version")
        spec = FORMATS.get(target.extension)
        if spec is None or spec.kind.value != target.kind:
            raise MediaRejected("UNSUPPORTED_FORMAT")
        spool = self.ctx.spool
        spool.ensure_space(target.size_bytes + OUTPUT_ALLOWANCE_BYTES)
        workspace = spool.open_workspace()
        try:
            source = f"original.{target.extension}"
            original = workspace.create_input(source)
            await self._download(target, original)
            await self._check_file(target, original)
            scanner = await self._scanner()
            verdict = await self.ctx.clamd.scan(original, max_bytes=target.size_bytes)
            if verdict.kind is not ScanKind.CLEAN:
                code = "MALWARE_DETECTED" if verdict.kind is ScanKind.INFECTED else "SCAN_LIMIT_EXCEEDED"
                key = quarantine_key(target)
                await self._store(BUCKETS.quarantine, key, original, "application/octet-stream")
                return Quarantined(code, verdict.signature, key, scanner)
            limits = self.ctx.settings.media_limits
            run = await self._run_sandbox(workspace, spec.kind, spec.demuxer, source, limits)
            report = self._accepted_reports(run, spec.kind, spec.demuxer, limits)
            return await self._store_clean(target, original, spec.mime, run, report, scanner)
        finally:
            spool.remove(workspace)

    async def _download(self, target: Target, handle: BinaryIO) -> None:
        try:
            size = await self.ctx.storage.download_into(
                BUCKETS.incoming, str(target.upload_intent_id), handle, max_bytes=target.size_bytes
            )
        except ObjectNotFound:
            raise MediaRejected("UPLOAD_NOT_FOUND") from None
        except ObjectTooLarge:
            raise MediaRejected("UPLOAD_SIZE_MISMATCH") from None
        except StorageUnavailable as exc:
            raise StorageUnreachable("STORAGE_UNAVAILABLE") from exc
        if size != target.size_bytes:
            raise MediaRejected("UPLOAD_SIZE_MISMATCH")

    @staticmethod
    async def _check_file(target: Target, handle: BinaryIO) -> None:
        digest, head = await asyncio.to_thread(_digest_and_head, handle)
        if digest != target.sha256:
            raise MediaRejected("SHA256_MISMATCH")
        if not magic.matches_extension(target.extension, magic.sniff(head)):
            raise MediaRejected("TYPE_MISMATCH")
        if magic.has_markup(head):
            raise MediaRejected("EMBEDDED_MARKUP")

    async def _scanner(self) -> ClamdVersion:
        """clamd's version; signatures older than the setting (or of unknown age) fail closed in staging and
        production, and are logged elsewhere."""
        version = await self.ctx.clamd.version()
        age = version.signature_age_days(self.ctx.clock.now())
        limit = self.ctx.settings.clamav_max_signature_age_days
        if age is None or age > limit:
            if self.ctx.settings.app_env.is_hardened:
                raise ScannerUnavailable("CLAMAV_SIGNATURES_STALE")
            log.warning("clamav_signatures_stale", age_days=None if age is None else round(age, 1))
        return version

    async def _run_sandbox(
        self, workspace: Workspace, kind: MediaKind, demuxer: str, source: str, limits: MediaLimits
    ) -> SandboxRun:
        envelope = JobEnvelope(
            version=PROTOCOL_VERSION,
            job_id=workspace.job_id,
            steps=tuple(ingest_steps(kind, demuxer, source, limits)),
            limits=sandbox_limits(limits),
        )
        run = await self.ctx.spool.run(workspace, envelope, wait_s=wait_seconds(kind, limits))
        result = run.result
        if result.code == "JOB_INVALID":
            raise RuntimeError("the sandbox refused a job of the worker")  # a bug on one side: bury
        if result.code != "OK":
            raise SandboxUnavailable(result.code)  # SANDBOX_ERROR: an internal error of the sandbox
        if any(step.code == "INPUT_MISSING" for step in result.steps):
            raise SandboxUnavailable("INPUT_MISSING")  # the spool, not the file
        failed = next((step for step in result.steps if not step.ok), None)
        if failed is not None:
            raise MediaRejected(failed.code)
        return run

    @staticmethod
    def _accepted_reports(run: SandboxRun, kind: MediaKind, demuxer: str, limits: MediaLimits) -> ProbeReport:
        """The probe and decode reports (the first two steps of every ingest job), validated again and checked
        against the limits again, on this side. A video or audio file gets its decoded duration."""
        probed = dict(run.result.steps[0].report)
        decoded = dict(run.result.steps[1].report)
        for details in (probed, decoded):
            details.pop("reasons", None)
            details.pop("warnings", None)
        try:
            report = ProbeReport.model_validate(probed)
            decode = DecodeReport.model_validate(decoded)
        except ValidationError:
            raise SandboxResultInvalid("a report does not follow the protocol") from None
        checked = sandbox_limits(limits)
        reasons = [
            *check_probe(report, kind.value, checked),
            *check_decode(decode, kind.value, demuxer, checked),
        ]
        if reasons:
            raise MediaRejected(reasons[0])
        if kind is MediaKind.IMAGE:
            return report
        return report.model_copy(update={"duration_s": decode.duration_s})

    async def _store(self, bucket: str, key: str, handle: BinaryIO, content_type: str) -> None:
        try:
            await self.ctx.storage.upload_from(bucket, key, handle, content_type=content_type)
        except StorageUnavailable as exc:
            raise StorageUnreachable("STORAGE_UNAVAILABLE") from exc

    async def _store_clean(
        self,
        target: Target,
        original: BinaryIO,
        mime: str,
        run: SandboxRun,
        report: ProbeReport,
        scanner: ClamdVersion,
    ) -> Clean:
        prefix = media_prefix(target)
        for output in run.outputs.values():
            self._check_output(output)
        keys: dict[str, str] = {}
        for name, output in run.outputs.items():
            keys[name] = f"{prefix}/{name}"
            await self._store(BUCKETS.media, keys[name], output.handle, _OUTPUT_FORMATS[name][1])
        storage_key = f"{prefix}/original.{target.extension}"
        await self._store(BUCKETS.media, storage_key, original, mime)
        probe = {**report.model_dump(mode="json"), "warnings": warnings(report)}
        return Clean(
            storage_key=storage_key,
            thumbnail_key=keys.get(derivatives.THUMBNAIL_NAME),
            preview_key=keys.get(derivatives.PREVIEW_NAME),
            report=report,
            probe=probe,
            scanner=scanner,
            ffmpeg_version=run.result.tool_versions.get("ffmpeg"),
        )

    @staticmethod
    def _check_output(output: SpoolFile) -> None:
        expected, _ = _OUTPUT_FORMATS[output.name]
        sniffed = magic.sniff(_head(output.handle))
        if sniffed != expected:
            raise SandboxResultInvalid(f"{output.name} is not a {expected} file")

    # ------------------------------------------------------------------ recording the outcome
    async def _apply(self, uow: UnitOfWork, target: Target, result: Result) -> bool:
        """Write the outcome if the version is still SCANNING. False: somebody else already did."""
        session = uow.session
        now = self.ctx.clock.now()
        values: dict[str, Any] = {"updated_at": now, "processed_at": now}
        if isinstance(result, Clean):
            report = result.report
            values |= {
                "scan_status": "CLEAN",
                "probe": result.probe,
                "duration_seconds": None
                if report.duration_s is None
                else Decimal(str(round(report.duration_s, 3))),
                "display_width": report.display_width,
                "display_height": report.display_height,
                "has_audio": report.has_audio,
                "hdr": report.hdr,
                "storage_key": result.storage_key,
                "thumbnail_key": result.thumbnail_key,
                "preview_key": result.preview_key,
                "ffmpeg_version": _text(result.ffmpeg_version),
            }
        elif isinstance(result, Quarantined):
            values |= {
                "scan_status": "QUARANTINED",
                "reason_code": result.code,
                "quarantine_key": result.quarantine_key,
            }
        else:
            values |= {"scan_status": "REJECTED", "reason_code": result.code}
        if not isinstance(result, Rejected):
            values |= {
                "scanner_engine": _text(result.scanner.engine),
                "scanner_signatures": _text(result.scanner.signatures),
                "scanner_signature_date": result.scanner.signature_date,
            }
        changed = await session.execute(
            update(AssetVersion)
            .where(AssetVersion.id == target.version_id, AssetVersion.scan_status == "SCANNING")
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        if int(getattr(changed, "rowcount", 0) or 0) != 1:
            return False
        asset_values: dict[str, Any] = {
            "status": {Clean: "READY", Quarantined: "QUARANTINED", Rejected: "REJECTED"}[type(result)],
            "updated_at": now,
            "version": Asset.version + 1,
        }
        if isinstance(result, Clean):
            asset_values["current_version_id"] = target.version_id
        await session.execute(
            update(Asset)
            .where(Asset.id == target.asset_id, Asset.status == "PROCESSING")
            .values(**asset_values)
            .execution_options(synchronize_session=False)
        )
        await self._notify(session, target, result, now)
        uow.record(self._audit_event(target, result))
        return True

    @staticmethod
    async def _notify(session: AsyncSession, target: Target, result: Result, now: datetime) -> None:
        if target.created_by is None:
            return
        if isinstance(result, Clean):
            kind, title, body = NotificationKind.ASSET_READY, "Aset siap dipakai", target.title
        elif isinstance(result, Quarantined):
            kind, title = NotificationKind.ASSET_QUARANTINED, "Upload dikarantina"
            body = f"{target.title} (kode {result.code})"
        else:
            kind, title = NotificationKind.ASSET_REJECTED, "Upload ditolak"
            body = f"{target.title} (kode {result.code})"
        await notify(
            session,
            business_unit_id=target.business_unit_id,
            recipients=[target.created_by],
            kind=kind,
            title=title,
            body=body,
            link_path=asset_link(target.asset_id),
            now=now,
        )

    @staticmethod
    def _audit_event(target: Target, result: Result) -> AuditEvent:
        metadata: dict[str, Any] = {
            "version_id": str(target.version_id),
            "kind": target.kind,
            "size_bytes": target.size_bytes,
        }
        if isinstance(result, Clean):
            action, outcome, reason = "asset.scan.clean", Outcome.SUCCESS, None
            metadata |= {
                "warnings": result.probe["warnings"],
                "scanner_signatures": result.scanner.signatures,
                "ffmpeg_version": result.ffmpeg_version,
            }
        elif isinstance(result, Quarantined):
            action, outcome, reason = "asset.scan.quarantined", Outcome.FAILED, result.code
            metadata |= {"signature": result.signature, "scanner_signatures": result.scanner.signatures}
        else:
            action, outcome, reason = "asset.ingest.rejected", Outcome.FAILED, result.code
        return AuditEvent(
            action=action,
            resource_type="asset",
            resource_id=str(target.asset_id),
            outcome=outcome,
            actor_type=ActorType.SYSTEM,
            business_unit_id=target.business_unit_id,
            reason_code=reason,
            metadata=metadata,
        )

    # ------------------------------------------------------------------ after the outcome
    async def _discard(self, target: Target, *, rejected: bool) -> None:
        """Best effort, once the version is decided otherwise than CLEAN (a decision is final): remove what an
        attempt whose outcome was never recorded may have stored for it, the original and derivatives in
        kbt-media and, for a REJECTED version, a quarantine copy (nothing refers to it, so the retention
        purge never would). A QUARANTINED version keeps its quarantine copy for that purge."""
        prefix = media_prefix(target)
        names = [f"original.{target.extension}", *_OUTPUT_FORMATS]
        leftovers = [(BUCKETS.media, f"{prefix}/{name}") for name in names]
        if rejected:
            leftovers.append((BUCKETS.quarantine, quarantine_key(target)))
        for bucket, key in leftovers:
            try:
                await self.ctx.storage.delete(bucket, key)
            except StorageUnavailable as exc:
                # The message is an error code or class name only (StorageError).
                log.warning("media_leftovers_kept", prefix=prefix, bucket=bucket, error=str(exc)[:60])
                return

    async def _discard_if_decided(self, target: Target) -> None:
        """After a run that stored a CLEAN result could not record it: if the version was decided otherwise
        meanwhile (a REJECTED or QUARANTINED version never becomes CLEAN), what the run stored is removed.
        A version still SCANNING keeps the objects: its next attempt overwrites the same keys."""
        current = await self._load_target(target.business_unit_id, target.version_id)
        if current is not None and current.scan_status in ("REJECTED", "QUARANTINED"):
            await self._discard(current, rejected=current.scan_status == "REJECTED")

    async def _purge_incoming(self, target: Target) -> None:
        """Best effort: the retention purge removes whatever this misses."""
        if target.upload_intent_id is None:
            return
        try:
            await self.ctx.storage.delete(BUCKETS.incoming, str(target.upload_intent_id))
        except StorageUnavailable:
            log.warning("incoming_purge_deferred", version_id=str(target.version_id))
            return
        async with self.ctx.database.session(rls=unit_context(target.business_unit_id)) as session:
            await session.execute(
                update(UploadIntent)
                .where(UploadIntent.id == target.upload_intent_id, UploadIntent.incoming_purged_at.is_(None))
                .values(incoming_purged_at=self.ctx.clock.now())
                .execution_options(synchronize_session=False)
            )
            await session.commit()


def _outcome(result: Result) -> IngestOutcome:
    if isinstance(result, Clean):
        return IngestOutcome.CLEAN
    if isinstance(result, Quarantined):
        return IngestOutcome.QUARANTINED
    return IngestOutcome.REJECTED


def _code(result: Result) -> str | None:
    return None if isinstance(result, Clean) else result.code
