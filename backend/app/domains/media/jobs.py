"""Durable queue of the media worker (the pattern of ADR-009 and ``agents.jobs``): ``media_jobs`` claimed with
``FOR UPDATE SKIP LOCKED``.

``media_jobs`` holds routing data only (kind, unit, target), so it has no row-level security (documented
exemption, like ``agent_jobs``); the worker does the real work inside an RLS context for the job's unit. At
most one QUEUED/RUNNING job exists per (kind, target) and one PURGE job at a time (partial unique indexes).

Every claim gets a fresh ``lease_token``, and every later write is conditional on it: a worker whose lease
expired and was reclaimed can never finish, retry or bury the job again. The API may only insert jobs (no
SELECT grant), so ``enqueue_media_job`` uses no ``RETURNING``.
"""

from __future__ import annotations

import random
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.backoff import backoff_seconds

# Claims per job. Only transient failures (storage, clamd or sandbox unreachable) are retried; a file that
# fails validation is rejected at once (docs/phase-2/DESIGN.md section 19, decision 8).
MAX_ATTEMPTS = 3
_WORKER_ID_MAX = 100
_ERROR_CODE_MAX = 60


class MediaJobKind(StrEnum):
    INGEST = "INGEST"
    RENDER = "RENDER"
    PURGE = "PURGE"
    SCAN_DOCUMENT = "SCAN_DOCUMENT"  # Phase 4: ClamAV scan of an uploaded client proof
    RENDER_PREVIEW = "RENDER_PREVIEW"  # Phase 4: 720p watermarked client preview of an approved render
    DRAW_STILLS = "DRAW_STILLS"  # Phase 7: three pictures of every scene of a video version, and their checks
    DRAW_VIDEO = "DRAW_VIDEO"  # Phase 7: the video of a version whose scenes are settled
    FINALIZE_VIDEO = "FINALIZE_VIDEO"  # Phase 7: the file of a final video, with its music, in the library
    COPY_PHOTO = "COPY_PHOTO"  # Phase 8: the copy of a photo that goes out, without the place and the camera
    COPY_VIDEO = "COPY_VIDEO"  # Phase 10: and of a video


class MediaJobStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    DONE = "DONE"
    DEAD = "DEAD"


@dataclass(frozen=True)
class ClaimedMediaJob:
    id: uuid.UUID
    kind: MediaJobKind
    business_unit_id: uuid.UUID | None  # None only for PURGE
    target_id: uuid.UUID | None  # INGEST: asset version; RENDER: render job; PURGE: None
    attempts: int
    max_attempts: int
    lease_token: uuid.UUID


@dataclass(frozen=True)
class ExpiredMediaLease:
    id: uuid.UUID
    kind: MediaJobKind
    business_unit_id: uuid.UUID | None
    target_id: uuid.UUID | None
    dead: bool


async def enqueue_media_job(
    session: AsyncSession,
    *,
    kind: MediaJobKind,
    business_unit_id: uuid.UUID | None,
    target_id: uuid.UUID | None,
    now: datetime,
    max_attempts: int = MAX_ATTEMPTS,
) -> uuid.UUID:
    job_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO app.media_jobs (id, kind, business_unit_id, target_id, status, run_after, attempts, "
            "max_attempts, created_at, updated_at) VALUES (:id, :kind, :unit, :target, 'QUEUED', :now, 0, "
            ":max_attempts, :now, :now)"
        ),
        {
            "id": job_id,
            "kind": kind.value,
            "unit": business_unit_id,
            "target": target_id,
            "now": now,
            "max_attempts": max_attempts,
        },
    )
    return job_id


async def enqueue_purge(session: AsyncSession, *, now: datetime) -> bool:
    """Queue the retention purge unless one is already queued or running. One attempt: a failed purge is
    not retried, the next one is queued an hour later. Returns True when a job was queued."""
    result = await session.execute(
        text(
            "INSERT INTO app.media_jobs (id, kind, business_unit_id, target_id, status, run_after, attempts, "
            "max_attempts, created_at, updated_at) VALUES (:id, 'PURGE', NULL, NULL, 'QUEUED', :now, 0, 1, "
            ":now, :now) ON CONFLICT DO NOTHING"
        ),
        {"id": uuid.uuid4(), "now": now},
    )
    return _changed(result)


async def claim_media_job(
    session: AsyncSession,
    *,
    worker_id: str,
    now: datetime,
    lease_seconds: int,
    kinds: Collection[MediaJobKind] = tuple(MediaJobKind),
) -> ClaimedMediaJob | None:
    """Lease the oldest ready job of one of ``kinds``. ``attempts`` counts claims, so a crash loop is bounded
    too. The worker narrows ``kinds`` to PURGE while the scanner or the sandbox is down, so that an outage
    delays uploads instead of using up their attempts."""
    if not kinds:
        return None
    token = uuid.uuid4()
    row = (
        await session.execute(
            text(
                """
                UPDATE app.media_jobs SET status = 'RUNNING', attempts = attempts + 1, locked_by = :worker,
                    locked_until = :until, lease_token = :token, updated_at = :now
                WHERE id = (
                    SELECT id FROM app.media_jobs
                    WHERE status = 'QUEUED' AND run_after <= :now AND kind = ANY(:kinds)
                    ORDER BY run_after, created_at LIMIT 1 FOR UPDATE SKIP LOCKED
                )
                RETURNING id, kind, business_unit_id, target_id, attempts, max_attempts
                """
            ),
            {
                "worker": worker_id[:_WORKER_ID_MAX],
                "until": now + timedelta(seconds=lease_seconds),
                "token": token,
                "now": now,
                "kinds": sorted(MediaJobKind(kind).value for kind in kinds),
            },
        )
    ).one_or_none()
    if row is None:
        return None
    return ClaimedMediaJob(
        id=row.id,
        kind=MediaJobKind(row.kind),
        business_unit_id=row.business_unit_id,
        target_id=row.target_id,
        attempts=int(row.attempts),
        max_attempts=int(row.max_attempts),
        lease_token=token,
    )


def _changed(result: object) -> bool:
    return int(getattr(result, "rowcount", 0) or 0) == 1


async def renew_lease(
    session: AsyncSession, job: ClaimedMediaJob, *, now: datetime, lease_seconds: int
) -> bool:
    """Extend the lease of a long job (the worker renews every 60 s). False: the lease was lost, stop."""
    result = await session.execute(
        text(
            "UPDATE app.media_jobs SET locked_until = :until, updated_at = :now "
            "WHERE id = :id AND status = 'RUNNING' AND lease_token = :token"
        ),
        {"until": now + timedelta(seconds=lease_seconds), "now": now, "id": job.id, "token": job.lease_token},
    )
    return _changed(result)


async def finish(session: AsyncSession, job: ClaimedMediaJob, *, now: datetime) -> bool:
    """Mark the job DONE if this claim still holds the lease. False: another worker owns it now."""
    result = await session.execute(
        text(
            "UPDATE app.media_jobs SET status = 'DONE', updated_at = :now "
            "WHERE id = :id AND status = 'RUNNING' AND lease_token = :token"
        ),
        {"now": now, "id": job.id, "token": job.lease_token},
    )
    return _changed(result)


async def retry_or_bury(
    session: AsyncSession,
    job: ClaimedMediaJob,
    *,
    error_code: str,
    now: datetime,
    rng: random.Random | None = None,
) -> bool:
    """After a transient failure: requeue with backoff, or mark DEAD when every attempt is used.

    Returns True only when this call buried the job (the caller then fails its target)."""
    dead = job.attempts >= job.max_attempts
    delay = 0.0 if dead else backoff_seconds(job.attempts, rng=rng)
    result = await session.execute(
        text(
            "UPDATE app.media_jobs SET status = :status, run_after = :run_after, last_error_code = :code, "
            "updated_at = :now WHERE id = :id AND status = 'RUNNING' AND lease_token = :token"
        ),
        {
            "status": (MediaJobStatus.DEAD if dead else MediaJobStatus.QUEUED).value,
            "run_after": now + timedelta(seconds=delay),
            "code": error_code[:_ERROR_CODE_MAX],
            "now": now,
            "id": job.id,
            "token": job.lease_token,
        },
    )
    return dead and _changed(result)


async def bury(session: AsyncSession, job: ClaimedMediaJob, *, error_code: str, now: datetime) -> bool:
    """Dead-letter a job after an unexpected error. True only while this claim held the lease."""
    result = await session.execute(
        text(
            "UPDATE app.media_jobs SET status = 'DEAD', last_error_code = :code, updated_at = :now "
            "WHERE id = :id AND status = 'RUNNING' AND lease_token = :token"
        ),
        {"code": error_code[:_ERROR_CODE_MAX], "now": now, "id": job.id, "token": job.lease_token},
    )
    return _changed(result)


async def reclaim_expired_media_leases(
    session: AsyncSession, *, now: datetime, limit: int = 50
) -> list[ExpiredMediaLease]:
    """Requeue jobs whose worker died (lease expired); bury those that used every attempt."""
    rows = (
        await session.execute(
            text(
                """
                UPDATE app.media_jobs AS j SET
                    status = CASE WHEN j.attempts >= j.max_attempts THEN 'DEAD' ELSE 'QUEUED' END,
                    run_after = :now, last_error_code = 'LEASE_EXPIRED', locked_until = NULL,
                    lease_token = NULL, updated_at = :now
                WHERE j.id IN (
                    SELECT id FROM app.media_jobs WHERE status = 'RUNNING' AND locked_until < :now
                    ORDER BY locked_until LIMIT :limit FOR UPDATE SKIP LOCKED
                )
                RETURNING j.id, j.kind, j.business_unit_id, j.target_id, j.status
                """
            ),
            {"now": now, "limit": limit},
        )
    ).all()
    return [
        ExpiredMediaLease(
            id=r.id,
            kind=MediaJobKind(r.kind),
            business_unit_id=r.business_unit_id,
            target_id=r.target_id,
            dead=r.status == MediaJobStatus.DEAD.value,
        )
        for r in rows
    ]
