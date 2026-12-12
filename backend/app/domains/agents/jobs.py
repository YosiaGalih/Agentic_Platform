"""Durable job queue for the agent worker (ADR-009): a PostgreSQL table claimed with SKIP LOCKED.

``agent_jobs`` holds routing data only (run id, unit, kind, timing), so it has no row-level security;
everything the worker does with a job happens inside an RLS context scoped to the job's business unit.
At most one QUEUED/RUNNING job exists per run (partial unique index): a job that hands over to the next
phase must finish itself *before* enqueuing the next one in the same transaction.
"""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

BACKOFF_CAP_SECONDS = 60.0


class JobKind(StrEnum):
    PLAN = "PLAN"
    EXECUTE = "EXECUTE"


class JobStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    DONE = "DONE"
    DEAD = "DEAD"


@dataclass(frozen=True)
class ClaimedJob:
    id: uuid.UUID
    run_id: uuid.UUID
    business_unit_id: uuid.UUID
    kind: JobKind
    attempts: int
    max_attempts: int
    # Stored in ``locked_by``; unique per claim, so a worker whose lease was reclaimed cannot act on the
    # job again even if a restarted process (same host name and pid) claims it under the same worker id.
    lease: str


def backoff_seconds(attempt: int, *, rng: random.Random | None = None) -> float:
    """Exponential backoff with jitter: ``min(60, 2**attempt) * U(0.5, 1.5)`` seconds."""
    base = min(BACKOFF_CAP_SECONDS, float(2 ** max(0, attempt)))
    return base * (rng or random).uniform(0.5, 1.5)


async def enqueue(
    session: AsyncSession,
    *,
    run_id: uuid.UUID,
    business_unit_id: uuid.UUID,
    kind: JobKind,
    now: datetime,
    max_attempts: int,
) -> uuid.UUID:
    job_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO app.agent_jobs (id, run_id, business_unit_id, kind, status, run_after, attempts, "
            "max_attempts, created_at, updated_at) VALUES (:id, :run_id, :unit, :kind, 'QUEUED', :now, 0, "
            ":max_attempts, :now, :now)"
        ),
        {
            "id": job_id,
            "run_id": run_id,
            "unit": business_unit_id,
            "kind": kind.value,
            "now": now,
            "max_attempts": max_attempts,
        },
    )
    return job_id


async def claim(
    session: AsyncSession, *, worker_id: str, now: datetime, lease_seconds: int
) -> ClaimedJob | None:
    """Lease the oldest ready job (attempts counts claims, so a crash loop is bounded too)."""
    lease = f"{worker_id[:80]}/{uuid.uuid4().hex[:16]}"
    row = (
        await session.execute(
            text(
                """
                UPDATE app.agent_jobs SET status = 'RUNNING', attempts = attempts + 1, locked_by = :worker,
                    locked_until = :until, updated_at = :now
                WHERE id = (
                    SELECT id FROM app.agent_jobs WHERE status = 'QUEUED' AND run_after <= :now
                    ORDER BY run_after, created_at LIMIT 1 FOR UPDATE SKIP LOCKED
                )
                RETURNING id, run_id, business_unit_id, kind, attempts, max_attempts
                """
            ),
            {"worker": lease, "until": now + timedelta(seconds=lease_seconds), "now": now},
        )
    ).one_or_none()
    if row is None:
        return None
    return ClaimedJob(
        id=row.id,
        run_id=row.run_id,
        business_unit_id=row.business_unit_id,
        kind=JobKind(row.kind),
        attempts=int(row.attempts),
        max_attempts=int(row.max_attempts),
        lease=lease,
    )


async def finish(session: AsyncSession, job: ClaimedJob, *, now: datetime) -> bool:
    """Mark the job DONE if this worker still holds its lease. False means the lease was lost (another
    worker reclaimed it, or the run was cancelled): the caller must not hand over to a next phase."""
    result = await session.execute(
        text(
            "UPDATE app.agent_jobs SET status = 'DONE', updated_at = :now "
            "WHERE id = :id AND status = 'RUNNING' AND locked_by = :worker"
        ),
        {"id": job.id, "worker": job.lease, "now": now},
    )
    return int(getattr(result, "rowcount", 0) or 0) == 1


async def holds_lease(session: AsyncSession, job: ClaimedJob) -> bool:
    row = (
        await session.execute(
            text(
                "SELECT 1 FROM app.agent_jobs WHERE id = :id AND status = 'RUNNING' AND locked_by = :worker"
            ),
            {"id": job.id, "worker": job.lease},
        )
    ).one_or_none()
    return row is not None


async def retry_or_bury(
    session: AsyncSession,
    job: ClaimedJob,
    *,
    error_code: str,
    now: datetime,
    rng: random.Random | None = None,
) -> bool:
    """After a transient failure: requeue with backoff, or mark DEAD when attempts are exhausted.

    Returns True only when this call buried the job (the caller then fails the run). A job whose lease
    was lost (reclaimed by the sweeper, or closed with its run) is not this worker's to bury."""
    dead = job.attempts >= job.max_attempts
    result = await session.execute(
        text(
            "UPDATE app.agent_jobs SET status = :status, run_after = :run_after, last_error_code = :code, "
            "updated_at = :now WHERE id = :id AND status = 'RUNNING' AND locked_by = :worker"
        ),
        {
            "status": JobStatus.DEAD.value if dead else JobStatus.QUEUED.value,
            "run_after": now + timedelta(seconds=0 if dead else backoff_seconds(job.attempts, rng=rng)),
            "code": error_code[:60],
            "now": now,
            "id": job.id,
            "worker": job.lease,
        },
    )
    return dead and int(getattr(result, "rowcount", 0) or 0) == 1


async def bury(session: AsyncSession, job: ClaimedJob, *, error_code: str, now: datetime) -> bool:
    """Dead-letter a job after an unexpected (non-retryable) error. Returns True only when this worker still
    held the lease: a worker that lost it must not touch the run another worker now owns."""
    result = await session.execute(
        text(
            "UPDATE app.agent_jobs SET status = 'DEAD', last_error_code = :code, updated_at = :now "
            "WHERE id = :id AND status = 'RUNNING' AND locked_by = :worker"
        ),
        {"code": error_code[:60], "now": now, "id": job.id, "worker": job.lease},
    )
    return int(getattr(result, "rowcount", 0) or 0) == 1


async def close_for_run(session: AsyncSession, run_id: uuid.UUID, *, now: datetime, error_code: str) -> None:
    """Retire every active job of a run that reached a final state (cancel, reject, expiry)."""
    await session.execute(
        text(
            "UPDATE app.agent_jobs SET status = 'DONE', last_error_code = :code, updated_at = :now "
            "WHERE run_id = :run_id AND status IN ('QUEUED', 'RUNNING')"
        ),
        {"run_id": run_id, "now": now, "code": error_code[:60]},
    )


@dataclass(frozen=True)
class ExpiredLease:
    id: uuid.UUID
    run_id: uuid.UUID
    business_unit_id: uuid.UUID
    dead: bool


async def reclaim_expired_leases(
    session: AsyncSession, *, now: datetime, limit: int = 50
) -> list[ExpiredLease]:
    """Requeue jobs whose worker died (lease expired); bury those that used every attempt."""
    rows = (
        await session.execute(
            text(
                """
                UPDATE app.agent_jobs AS j SET
                    status = CASE WHEN j.attempts >= j.max_attempts THEN 'DEAD' ELSE 'QUEUED' END,
                    run_after = :now, last_error_code = 'LEASE_EXPIRED', updated_at = :now
                WHERE j.id IN (
                    SELECT id FROM app.agent_jobs WHERE status = 'RUNNING' AND locked_until < :now
                    ORDER BY locked_until LIMIT :limit FOR UPDATE SKIP LOCKED
                )
                RETURNING j.id, j.run_id, j.business_unit_id, j.status
                """
            ),
            {"now": now, "limit": limit},
        )
    ).all()
    return [ExpiredLease(r.id, r.run_id, r.business_unit_id, r.status == JobStatus.DEAD.value) for r in rows]


async def has_queued_jobs(session: AsyncSession) -> bool:
    row = (
        await session.execute(text("SELECT 1 FROM app.agent_jobs WHERE status = 'QUEUED' LIMIT 1"))
    ).one_or_none()
    return row is not None
