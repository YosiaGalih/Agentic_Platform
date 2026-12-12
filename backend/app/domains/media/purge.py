"""The retention purge (docs/phase-2/DESIGN.md section 15), run by the media worker as a PURGE job every hour.

- Upload intents still PENDING past their expiry become EXPIRED (their upload URL has long expired too).
- Objects in ``kbt-incoming`` are removed for expired intents at once, and for completed intents after
  ``media_incoming_retention_hours`` once their version is no longer SCANNING (the ingest removes them itself;
  this catches what it could not, e.g. after its retries ran out).
- Quarantined files are removed from ``kbt-quarantine`` ``media_quarantine_retention_days`` after they were
  quarantined; the version keeps its status and reason, its ``quarantine_key`` becomes NULL.
- Delivery download records older than ``delivery_download_retention_days`` are deleted.
- Job directories left in the spool by a crashed worker are wiped.

Every step is bounded (``BATCH`` rows) and idempotent: an interrupted purge is finished by the next one. One
audit event (``media.purged``) summarises a purge that removed anything.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import Update, and_, delete, exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.media.context import MediaContext
from app.infrastructure.db import RlsContext
from app.infrastructure.models import AssetVersion, BusinessUnit, DeliveryDownload, UploadIntent
from app.infrastructure.storage import BUCKETS, StorageUnavailable

log = get_logger("kbt.media.purge")

BATCH = 500
# A job directory older than this belongs to no running job (the worker handles one job at a time).
STALE_SPOOL_MARGIN_SECONDS = 600


@dataclass
class PurgeReport:
    intents_expired: int = 0
    incoming_removed: int = 0
    quarantine_removed: int = 0
    downloads_deleted: int = 0
    spool_wiped: int = 0
    errors: list[str] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return {
            "intents_expired": self.intents_expired,
            "incoming_removed": self.incoming_removed,
            "quarantine_removed": self.quarantine_removed,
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
        rls = await self._all_units()
        if rls is not None:
            report.intents_expired = await self._expire_intents(rls, now)
            await self._remove_incoming(rls, now, report)
            await self._remove_quarantine(rls, now, report)
            report.downloads_deleted = await self._delete_downloads(rls, now)
        if report.changed_anything or report.errors:
            await self._audit(report)
        log.info("media_purge_done", **report.counts(), errors=report.errors)
        return report

    async def _all_units(self) -> RlsContext | None:
        """The purge spans every business unit: its RLS context lists them all (the role reads no more)."""
        async with self.ctx.database.session() as session:
            units = frozenset((await session.execute(select(BusinessUnit.id))).scalars())
        return RlsContext(user_id=None, business_unit_ids=units) if units else None

    async def _expire_intents(self, rls: RlsContext, now: datetime) -> int:
        async with self.ctx.database.session(rls=rls) as session:
            ids = (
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
        return len(ids)

    async def _remove_incoming(self, rls: RlsContext, now: datetime, report: PurgeReport) -> None:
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
                                UploadIntent.status == "EXPIRED",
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
