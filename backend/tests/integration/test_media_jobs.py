"""The media job queue (``media.jobs``) against PostgreSQL with the real roles: the API may only enqueue, the
media worker claims with ``FOR UPDATE SKIP LOCKED``, every write after a claim needs that claim's lease token,
and attempts are bounded (docs/phase-2/DESIGN.md section 19, decision 8)."""

from __future__ import annotations

import asyncio
import random
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
from app.core.config import to_asyncpg_url
from app.domains.media.jobs import (
    MAX_ATTEMPTS,
    ClaimedMediaJob,
    MediaJobKind,
    bury,
    claim_media_job,
    enqueue_media_job,
    finish,
    reclaim_expired_media_leases,
    renew_lease,
    retry_or_bury,
)
from app.infrastructure.db import Database
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from tests.conftest import TestDatabase

LEASE = 60
T0 = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


@pytest.fixture
async def media(test_database: TestDatabase) -> AsyncIterator[Database]:
    database = Database(
        to_asyncpg_url(test_database.media_url),
        pool_size=6,
        max_overflow=0,
        application_name="kbt-media-test",
    )
    yield database
    await database.dispose()


@pytest.fixture
async def api(test_database: TestDatabase) -> AsyncIterator[Database]:
    database = Database(
        to_asyncpg_url(test_database.app_url), pool_size=2, max_overflow=0, application_name="kbt-api-test"
    )
    yield database
    await database.dispose()


@pytest.fixture
def unit(business_units: dict[str, uuid.UUID]) -> uuid.UUID:
    return business_units["STOCK_VIDEO"]


async def enqueue(
    database: Database,
    unit: uuid.UUID | None,
    *,
    kind: MediaJobKind = MediaJobKind.INGEST,
    target: uuid.UUID | None = None,
    now: datetime = T0,
) -> uuid.UUID:
    async with database.session() as session:
        job_id = await enqueue_media_job(
            session,
            kind=kind,
            business_unit_id=unit,
            target_id=target if target is not None or kind is MediaJobKind.PURGE else uuid.uuid4(),
            now=now,
        )
        await session.commit()
    return job_id


async def claim(database: Database, *, now: datetime = T0, worker: str = "media-1") -> ClaimedMediaJob | None:
    async with database.session() as session:
        job = await claim_media_job(session, worker_id=worker, now=now, lease_seconds=LEASE)
        await session.commit()
    return job


async def row(admin_db: asyncpg.Connection, job_id: uuid.UUID) -> asyncpg.Record:
    record = await admin_db.fetchrow("SELECT * FROM app.media_jobs WHERE id = $1", job_id)
    assert record is not None
    return record


# ---------------------------------------------------------------------- roles
async def test_the_api_enqueues_but_cannot_read_or_claim(
    api: Database, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    target = uuid.uuid4()
    job_id = await enqueue(api, unit, target=target)  # no RETURNING: the API has no SELECT on the queue

    job = await row(admin_db, job_id)
    assert (job["kind"], job["status"], job["business_unit_id"], job["target_id"]) == (
        "INGEST",
        "QUEUED",
        unit,
        target,
    )
    assert (job["attempts"], job["max_attempts"], job["run_after"]) == (0, MAX_ATTEMPTS, T0)
    for statement in ("SELECT count(*) FROM app.media_jobs", "UPDATE app.media_jobs SET status = 'DONE'"):
        async with api.session() as session:
            with pytest.raises(DBAPIError, match="permission denied"):
                await session.execute(text(statement))
    async with api.session() as session:
        with pytest.raises(DBAPIError, match="permission denied"):
            await claim_media_job(session, worker_id="api", now=T0, lease_seconds=LEASE)


# ---------------------------------------------------------------------- claims
async def test_concurrent_workers_never_claim_the_same_job(
    media: Database, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    job_id = await enqueue(media, unit)

    claims = await asyncio.gather(*(claim(media, worker=f"media-{i}") for i in range(5)))

    claimed = [c for c in claims if c is not None]
    assert len(claimed) == 1
    job = claimed[0]
    assert (job.id, job.kind, job.business_unit_id, job.attempts, job.max_attempts) == (
        job_id,
        MediaJobKind.INGEST,
        unit,
        1,
        MAX_ATTEMPTS,
    )
    stored = await row(admin_db, job_id)
    assert (stored["status"], stored["lease_token"], stored["locked_until"]) == (
        "RUNNING",
        job.lease_token,
        T0 + timedelta(seconds=LEASE),
    )
    assert stored["locked_by"].startswith("media-")


async def test_jobs_are_claimed_oldest_first_and_never_before_run_after(
    media: Database, unit: uuid.UUID
) -> None:
    newer = await enqueue(media, unit, now=T0 + timedelta(seconds=5))
    older = await enqueue(media, unit, now=T0)

    assert await claim(media, now=T0 - timedelta(seconds=1)) is None  # nothing is ready yet
    first = await claim(media, now=T0 + timedelta(seconds=10))
    second = await claim(media, now=T0 + timedelta(seconds=10))
    assert (first and first.id, second and second.id) == (older, newer)
    assert await claim(media, now=T0 + timedelta(seconds=10)) is None


async def test_worker_ids_and_error_codes_are_bounded(
    media: Database, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    job_id = await enqueue(media, unit)
    job = await claim(media, worker="w" * 300)
    assert job is not None
    async with media.session() as session:
        assert await bury(session, job, error_code="E" * 200, now=T0) is True
        await session.commit()
    stored = await row(admin_db, job_id)
    assert (len(stored["locked_by"]), len(stored["last_error_code"])) == (100, 60)


# ---------------------------------------------------------------------- leases
async def test_a_renewed_lease_is_kept_and_a_stale_one_is_reclaimed(
    media: Database, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    job_id = await enqueue(media, unit)
    stale = await claim(media)
    assert stale is not None
    async with media.session() as session:
        assert await renew_lease(session, stale, now=T0 + timedelta(seconds=50), lease_seconds=LEASE) is True
        await session.commit()
    async with media.session() as session:
        assert await reclaim_expired_media_leases(session, now=T0 + timedelta(seconds=100)) == []
        await session.commit()

    async with media.session() as session:
        expired = await reclaim_expired_media_leases(session, now=T0 + timedelta(seconds=111))
        await session.commit()
    assert [(e.id, e.kind, e.business_unit_id, e.dead) for e in expired] == [
        (job_id, MediaJobKind.INGEST, unit, False)
    ]
    stored = await row(admin_db, job_id)
    assert (stored["status"], stored["last_error_code"], stored["lease_token"], stored["locked_until"]) == (
        "QUEUED",
        "LEASE_EXPIRED",
        None,
        None,
    )

    fresh = await claim(media, now=T0 + timedelta(seconds=112))
    assert fresh is not None
    assert (fresh.id, fresh.attempts) == (job_id, 2)
    assert fresh.lease_token != stale.lease_token
    # The worker that lost the lease can no longer touch the job, whatever it tries.
    async with media.session() as session:
        now = T0 + timedelta(seconds=113)
        assert await renew_lease(session, stale, now=now, lease_seconds=LEASE) is False
        assert await finish(session, stale, now=now) is False
        assert await retry_or_bury(session, stale, error_code="STORAGE_UNAVAILABLE", now=now) is False
        assert await bury(session, stale, error_code="UNEXPECTED", now=now) is False
        await session.commit()
    stored = await row(admin_db, job_id)
    assert (stored["status"], stored["lease_token"]) == ("RUNNING", fresh.lease_token)

    async with media.session() as session:
        assert await finish(session, fresh, now=T0 + timedelta(seconds=114)) is True
        assert await finish(session, fresh, now=T0 + timedelta(seconds=115)) is False  # only once
        await session.commit()
    assert (await row(admin_db, job_id))["status"] == "DONE"


async def test_a_crash_loop_ends_in_the_dead_letter_state(
    media: Database, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    job_id = await enqueue(media, unit)
    now = T0
    for attempt in range(1, MAX_ATTEMPTS + 1):
        job = await claim(media, now=now)
        assert job is not None
        assert job.attempts == attempt
        now += timedelta(seconds=LEASE + 1)  # the worker died: its lease runs out
        async with media.session() as session:
            expired = await reclaim_expired_media_leases(session, now=now)
            await session.commit()
        assert [e.dead for e in expired] == [attempt == MAX_ATTEMPTS]
    assert (await row(admin_db, job_id))["status"] == "DEAD"
    assert await claim(media, now=now + timedelta(hours=1)) is None


# ---------------------------------------------------------------------- failures
async def test_transient_failures_back_off_and_end_dead_after_three_attempts(
    media: Database, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    job_id = await enqueue(media, unit)
    rng = random.Random(7)
    now = T0
    for attempt in range(1, MAX_ATTEMPTS):
        job = await claim(media, now=now)
        assert job is not None
        assert job.attempts == attempt
        async with media.session() as session:
            assert (
                await retry_or_bury(session, job, error_code="CLAMD_UNAVAILABLE", now=now, rng=rng) is False
            )
            await session.commit()
        stored = await row(admin_db, job_id)
        delay = (stored["run_after"] - now).total_seconds()
        assert 2**attempt * 0.5 <= delay <= 2**attempt * 1.5  # exponential backoff with jitter
        assert (stored["status"], stored["last_error_code"], stored["lease_token"] is not None) == (
            "QUEUED",
            "CLAMD_UNAVAILABLE",
            True,
        )
        assert await claim(media, now=now) is None  # not before the backoff has passed
        now = stored["run_after"]

    last = await claim(media, now=now)
    assert last is not None
    assert last.attempts == MAX_ATTEMPTS
    async with media.session() as session:
        assert await retry_or_bury(session, last, error_code="CLAMD_UNAVAILABLE", now=now, rng=rng) is True
        await session.commit()
    stored = await row(admin_db, job_id)
    assert (stored["status"], stored["attempts"]) == ("DEAD", MAX_ATTEMPTS)
    assert await claim(media, now=now + timedelta(days=1)) is None


# ---------------------------------------------------------------------- uniqueness
async def test_one_active_job_per_target(media: Database, unit: uuid.UUID) -> None:
    target = uuid.uuid4()
    await enqueue(media, unit, target=target)
    with pytest.raises(IntegrityError):
        await enqueue(media, unit, target=target)
    # A render and an ingest are different kinds of work and may share an identifier space.
    await enqueue(media, unit, kind=MediaJobKind.RENDER, target=target)

    job = await claim(media)
    assert job is not None
    assert job.target_id == target
    with pytest.raises(IntegrityError):  # still active while RUNNING
        await enqueue(media, unit, target=target)
    async with media.session() as session:
        assert await finish(session, job, now=T0) is True
        await session.commit()
    await enqueue(media, unit, target=target)  # a finished job no longer blocks a new one


async def test_purge_is_global_and_runs_once_at_a_time(media: Database, unit: uuid.UUID) -> None:
    await enqueue(media, None, kind=MediaJobKind.PURGE)
    with pytest.raises(IntegrityError):
        await enqueue(media, None, kind=MediaJobKind.PURGE)
    with pytest.raises(IntegrityError):  # a purge names no unit and no target
        await enqueue(media, unit, kind=MediaJobKind.PURGE)
    for kind in (MediaJobKind.INGEST, MediaJobKind.RENDER):  # every other job names both
        with pytest.raises(IntegrityError):
            await enqueue(media, None, kind=kind, target=uuid.uuid4())
        async with media.session() as session:
            with pytest.raises(IntegrityError):
                await enqueue_media_job(session, kind=kind, business_unit_id=unit, target_id=None, now=T0)
