"""The retention purge (docs/phase-2/DESIGN.md section 15), run by the media worker as a PURGE job every hour.

- Upload intents still PENDING past their expiry become EXPIRED, and their uploads are removed at once.
- The final pass over ``kbt-incoming`` removes the upload of an intent a retention window
  (``media_incoming_retention_hours``) after its expiry, or after its completion once its version is no
  longer SCANNING, and only then marks the intent (``incoming_purged_at``). The ingest removes the upload
  as soon as it is done, but a PUT through an upload URL that is still valid (or one that started in time
  and finished late) can store it again, after the ingest or after the expiry. Upload URLs are issued only
  while an intent is PENDING and last ``upload_url_ttl_seconds`` (300 at most), so the window covers every
  PUT shorter than about a day; a PUT kept open longer than that is a residual risk (DESIGN section 15).
- Quarantined files are removed from ``kbt-quarantine`` ``media_quarantine_retention_days`` after they were
  quarantined; the version keeps its status and reason, its ``quarantine_key`` becomes NULL.
- The files of automatic videos that did not become final go after a while (``video_retention``).
- A proof somebody sent in (of a payment, a slip, an approval or a cost) that nothing refers to after
  ``UNUSED_PROOF_RETENTION`` becomes PURGED and its file is removed: it can hold an account number, and nobody
  needs it. Which ones those are is decided in the database (``app.retire_unused_proofs``), because this role
  may not read payments or costs.
- Delivery download records older than ``delivery_download_retention_days`` are deleted.
- Job directories left in the spool by a crashed worker are wiped.

Every step is bounded (``BATCH`` rows) and idempotent: an interrupted purge is finished by the next one. One
audit event (``media.purged``) summarises a purge that removed anything.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import Update, and_, delete, exists, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.media import video_retention
from app.domains.media.context import MediaContext, all_units
from app.infrastructure.db import RlsContext
from app.infrastructure.models import AssetVersion, ClientDocumentFile, DeliveryDownload, UploadIntent
from app.infrastructure.storage import BUCKETS, StorageUnavailable

log = get_logger("kbt.media.purge")

BATCH = 500
# A job directory older than this belongs to no running job (the worker handles one job at a time).
STALE_SPOOL_MARGIN_SECONDS = 600
UNUSED_PROOF_RETENTION = timedelta(days=30)


_RETIRE_PROOFS = text("SELECT file_id, key FROM app.retire_unused_proofs(:before, :now, :limit)")


@dataclass
class PurgeReport:
    intents_expired: int = 0
    incoming_removed: int = 0
    quarantine_removed: int = 0
    video_files_removed: int = 0
    proofs_removed: int = 0
    downloads_deleted: int = 0
    spool_wiped: int = 0
    errors: list[str] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return {
            "intents_expired": self.intents_expired,
            "incoming_removed": self.incoming_removed,
            "quarantine_removed": self.quarantine_removed,
            "video_files_removed": self.video_files_removed,
            "proofs_removed": self.proofs_removed,
            "downloads_deleted": self.downloads_deleted,
            "spool_wiped": self.spool_wiped,
        }

    @property
    def changed_anything(self) -> bool:
        return any(self.counts().values())


class PurgeService:
    def __init__(self, ctx: MediaContext) -> None:
        self.ctx = ctx

    async def sweep(self) -> PurgeReport:
        report = PurgeReport()
        now = self.ctx.clock.now()
        settings = self.ctx.settings
        report.spool_wiped = self.ctx.spool.wipe_stale(
            older_than_s=settings.media_sandbox_timeout_seconds + STALE_SPOOL_MARGIN_SECONDS
        )
        rls = await all_units(self.ctx.database)
        if rls is not None:
            expired = await self._expire_intents(rls, now)
            report.intents_expired = len(expired)
            # At once, unmarked and uncounted: the final pass comes a retention window later.
            await self._delete_objects(BUCKETS.incoming, [(i, str(i)) for i in expired], report)
            await self._remove_incoming(rls, now, report)
            await self._remove_quarantine(rls, now, report)
            await self._remove_video_files(rls, now, report)
            await self._remove_unused_proofs(rls, now, report)
            report.downloads_deleted = await self._delete_downloads(rls, now)
        if report.changed_anything or report.errors:
            await self._audit(report)
        log.info("media_purge_done", **report.counts(), errors=report.errors)
        return report

    async def _expire_intents(self, rls: RlsContext, now: datetime) -> list[uuid.UUID]:
        async with self.ctx.database.session(rls=rls) as session:
            ids = list(
                (
                    await session.execute(
                        select(UploadIntent.id)
                        .where(UploadIntent.status == "PENDING", UploadIntent.expires_at <= now)
                        .order_by(UploadIntent.expires_at)
                        .limit(BATCH)
                        .with_for_update(skip_locked=True)
                    )
                )
                .scalars()
                .all()
            )
            if ids:
                await session.execute(
                    update(UploadIntent)
                    .where(UploadIntent.id.in_(ids), UploadIntent.status == "PENDING")
                    .values(status="EXPIRED")
                    .execution_options(synchronize_session=False)
                )
            await session.commit()
        return ids

    async def _remove_incoming(self, rls: RlsContext, now: datetime, report: PurgeReport) -> None:
        """The final pass: the only step that marks an intent, a retention window after the last moment an
        upload URL could be issued for it (its expiry, or its completion)."""
        cutoff = now - timedelta(hours=self.ctx.settings.media_incoming_retention_hours)
        still_scanning = exists().where(
            AssetVersion.upload_intent_id == UploadIntent.id, AssetVersion.scan_status == "SCANNING"
        )
        async with self.ctx.database.session(rls=rls) as session:
            ids = (
                (
                    await session.execute(
                        select(UploadIntent.id)
                        .where(
                            UploadIntent.incoming_purged_at.is_(None),
                            or_(
                                and_(UploadIntent.status == "EXPIRED", UploadIntent.expires_at < cutoff),
                                and_(
                                    UploadIntent.status == "COMPLETED",
                                    UploadIntent.completed_at < cutoff,
                                    ~still_scanning,
                                ),
                            ),
                        )
                        .order_by(UploadIntent.created_at)
                        .limit(BATCH)
                    )
                )
                .scalars()
                .all()
            )
        removed = await self._delete_objects(BUCKETS.incoming, [(i, str(i)) for i in ids], report)
        if removed:
            async with self.ctx.database.session(rls=rls) as session:
                await self._mark(
                    session,
                    update(UploadIntent)
                    .where(UploadIntent.id.in_(removed), UploadIntent.incoming_purged_at.is_(None))
                    .values(incoming_purged_at=now),
                )
        report.incoming_removed = len(removed)

    async def _remove_quarantine(self, rls: RlsContext, now: datetime, report: PurgeReport) -> None:
        cutoff = now - timedelta(days=self.ctx.settings.media_quarantine_retention_days)
        async with self.ctx.database.session(rls=rls) as session:
            rows = (
                await session.execute(
                    select(AssetVersion.id, AssetVersion.quarantine_key)
                    .where(
                        AssetVersion.scan_status == "QUARANTINED",
                        AssetVersion.quarantine_key.is_not(None),
                        AssetVersion.processed_at < cutoff,
                    )
                    .order_by(AssetVersion.processed_at)
                    .limit(BATCH)
                )
            ).all()
        removed = await self._delete_objects(
            BUCKETS.quarantine, [(row.id, row.quarantine_key) for row in rows], report
        )
        if removed:
            async with self.ctx.database.session(rls=rls) as session:
                await self._mark(
                    session,
                    update(AssetVersion)
                    .where(AssetVersion.id.in_(removed), AssetVersion.quarantine_key.is_not(None))
                    .values(quarantine_key=None, updated_at=now),
                )
        report.quarantine_removed = len(removed)

    async def _remove_video_files(self, rls: RlsContext, now: datetime, report: PurgeReport) -> None:
        async with self.ctx.database.session(rls=rls) as session:
            found = await video_retention.removable(session, now, limit=BATCH)
        for project_id, version_id in found:
            try:
                removed = await video_retention.remove(self.ctx, rls, project_id, version_id, now)
            except StorageUnavailable as exc:
                report.errors.append(f"{BUCKETS.media}:{exc}"[:120])
                break
            report.video_files_removed += removed

    async def _remove_unused_proofs(self, rls: RlsContext, now: datetime, report: PurgeReport) -> None:
        """Retired first, so that nothing can refer to a file which is about to go; one whose file could not
        be removed yet comes back with the next purge."""
        async with self.ctx.database.session(rls=rls) as session:
            rows = (
                await session.execute(
                    _RETIRE_PROOFS, {"before": now - UNUSED_PROOF_RETENTION, "now": now, "limit": BATCH}
                )
            ).all()
            await session.commit()
        removed = await self._delete_objects(
            BUCKETS.media, [(row.file_id, row.key) for row in rows if row.key is not None], report
        )
        if removed:
            async with self.ctx.database.session(rls=rls) as session:
                await self._mark(
                    session,
                    update(ClientDocumentFile)
                    .where(ClientDocumentFile.id.in_(removed))
                    .values(removed_at=now, updated_at=now),
                )
            report.proofs_removed = len(removed)

    async def _delete_downloads(self, rls: RlsContext, now: datetime) -> int:
        cutoff = now - timedelta(days=self.ctx.settings.delivery_download_retention_days)
        async with self.ctx.database.session(rls=rls) as session:
            ids = (
                (
                    await session.execute(
                        select(DeliveryDownload.id)
                        .where(DeliveryDownload.downloaded_at < cutoff)
                        .limit(BATCH)
                    )
                )
                .scalars()
                .all()
            )
            if ids:
                await session.execute(
                    delete(DeliveryDownload)
                    .where(DeliveryDownload.id.in_(ids))
                    .execution_options(synchronize_session=False)
                )
            await session.commit()
        return len(ids)

    async def _delete_objects(
        self, bucket: str, objects: list[tuple[uuid.UUID, str]], report: PurgeReport
    ) -> list[uuid.UUID]:
        """Delete each object; stop at the first storage failure (the next purge resumes)."""
        removed: list[uuid.UUID] = []
        for row_id, key in objects:
            try:
                await self.ctx.storage.delete(bucket, key)
            except StorageUnavailable as exc:
                report.errors.append(f"{bucket}:{exc}"[:120])
                break
            removed.append(row_id)
        return removed

    @staticmethod
    async def _mark(session: AsyncSession, statement: Update) -> None:
        await session.execute(statement.execution_options(synchronize_session=False))
        await session.commit()

    async def _audit(self, report: PurgeReport) -> None:
        event = AuditEvent(
            action="media.purged",
            resource_type="media_retention",
            outcome=Outcome.FAILED if report.errors else Outcome.SUCCESS,
            actor_type=ActorType.SYSTEM,
            reason_code="STORAGE_UNAVAILABLE" if report.errors else None,
            metadata={**report.counts(), "errors": len(report.errors)},
        )
        async with self.ctx.database.session() as session:
            await self.ctx.audit.record_in(session, event)
            await session.commit()
