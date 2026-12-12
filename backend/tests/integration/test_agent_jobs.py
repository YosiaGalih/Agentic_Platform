"""The PostgreSQL job queue: exclusive claims, lease expiry, bounded attempts, one open job per run."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

import asyncpg
import httpx
import pytest
from app.domains.agents.jobs import ClaimedJob
from app.domains.agents.providers.base import ProviderError

from tests.conftest import Harness, SeedUser
from tests.support.agents import (
    SUBTASK,
    FakeProvider,
    create_task,
    drain,
    make_worker,
    plan,
    run_detail,
    signed_in,
    start_run,
)


async def _queued_run(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> tuple[httpx.AsyncClient, str]:
    _, client = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    task = await create_task(client, business_units["STOCK_VIDEO"])
    return client, (await start_run(client, task["id"])).json()["id"]


async def _job(admin_db: asyncpg.Connection, run_id: str) -> asyncpg.Record:
    row = await admin_db.fetchrow(
        "SELECT status, attempts, locked_by, last_error_code FROM app.agent_jobs "
        "WHERE run_id = $1 ORDER BY created_at DESC LIMIT 1",
        uuid.UUID(run_id),
    )
    assert row is not None
    return row


async def test_concurrent_workers_never_claim_the_same_job(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    await _queued_run(harness, seed_user, business_units)
    workers = [make_worker(harness, worker_id=f"worker-{i}") for i in range(4)]
    claims = await asyncio.gather(*(w.claim() for w in workers))
    claimed = [c for c in claims if c is not None]
    assert len(claimed) == 1
    assert claimed[0].attempts == 1


async def test_each_claim_gets_its_own_lease(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    _, run_id = await _queued_run(harness, seed_user, business_units)
    worker = make_worker(harness, worker_id="same-host-1")
    first = await worker.claim()
    assert first is not None
    harness.clock.advance(timedelta(seconds=worker.ctx.settings.worker_job_lease_seconds + 1))
    assert (await worker.sweeper.sweep()).leases_reclaimed == 1
    restarted = make_worker(harness, worker_id="same-host-1")  # a restarted process, same id
    second = await restarted.claim()
    assert second is not None
    assert (second.id, second.attempts) == (first.id, 2)
    assert first.lease != second.lease
    assert (await _job(admin_db, run_id))["locked_by"] == second.lease


async def test_a_worker_that_lost_its_lease_does_nothing(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    client, run_id = await _queued_run(harness, seed_user, business_units)
    slow_provider = FakeProvider(plan(SUBTASK))
    slow = make_worker(harness, slow_provider, worker_id="slow")
    stale_job = await slow.claim()
    assert stale_job is not None
    harness.clock.advance(timedelta(seconds=slow.ctx.settings.worker_job_lease_seconds + 1))
    await slow.sweeper.sweep()
    fast_provider = FakeProvider(plan(SUBTASK))
    fast = make_worker(harness, fast_provider, worker_id="fast")
    fresh_job = await fast.claim()
    assert fresh_job is not None

    await slow.process(stale_job)  # wakes up late: must not call the model or touch the run
    assert slow_provider.requests == []
    assert (await run_detail(client, run_id))["run"]["status"] == "RECEIVED"
    await fast.process(fresh_job)
    await drain(fast)
    detail = await run_detail(client, run_id)
    assert (detail["run"]["status"], detail["run"]["model_calls"]) == ("COMPLETED", 1)
    assert len(detail["steps"]) == 1
    assert len(fast_provider.requests) == 1


async def test_a_worker_that_lost_its_lease_cannot_fail_the_run(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    client, run_id = await _queued_run(harness, seed_user, business_units)
    fast = make_worker(harness, FakeProvider(plan(SUBTASK)), worker_id="fast")
    taken: list[ClaimedJob] = []

    async def stall_then_crash(_: object) -> object:
        harness.clock.advance(timedelta(seconds=201))
        await fast.sweeper.sweep()  # the stalled worker's lease expired and is reclaimed
        job = await fast.claim()
        assert job is not None
        taken.append(job)
        raise RuntimeError("the stalled worker wakes up broken")

    slow = make_worker(
        harness, FakeProvider(stall_then_crash), worker_id="slow", worker_job_lease_seconds=200
    )
    assert await slow.run_once()
    assert (await run_detail(client, run_id))["run"]["status"] == "PLANNING"  # not the stale worker's
    await fast.process(taken[0])
    await drain(fast)
    detail = await run_detail(client, run_id)
    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("COMPLETED", None)


async def test_a_job_whose_worker_keeps_dying_is_buried(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    client, run_id = await _queued_run(harness, seed_user, business_units)
    worker = make_worker(harness)
    lease = worker.ctx.settings.worker_job_lease_seconds
    for attempt in range(1, 4):
        job = await worker.claim()  # ... and the worker crashes before finishing
        assert job is not None
        assert job.attempts == attempt
        harness.clock.advance(timedelta(seconds=lease + 1))
        report = await worker.sweeper.sweep()
        assert (report.leases_reclaimed, report.jobs_dead) == (1, 1 if attempt == 3 else 0)
    row = await _job(admin_db, run_id)
    assert (row["status"], row["attempts"], row["last_error_code"]) == ("DEAD", 3, "LEASE_EXPIRED")
    detail = await run_detail(client, run_id)
    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("FAILED", "WORKER_RETRIES_EXHAUSTED")
    assert await worker.claim() is None


async def test_a_run_has_at_most_one_open_job(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    _, run_id = await _queued_run(harness, seed_user, business_units)
    with pytest.raises(asyncpg.UniqueViolationError):
        await admin_db.execute(
            "INSERT INTO app.agent_jobs (id, run_id, business_unit_id, kind, status, attempts, max_attempts, "
            "run_after, created_at, updated_at) "
            "SELECT $1, run_id, business_unit_id, 'EXECUTE', 'QUEUED', 0, 3, now(), now(), now() "
            "FROM app.agent_jobs WHERE run_id = $2",
            uuid.uuid4(),
            uuid.UUID(run_id),
        )


async def test_a_job_is_not_claimed_before_its_backoff_elapses(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    _, run_id = await _queued_run(harness, seed_user, business_units)
    worker = make_worker(harness, FakeProvider(ProviderError("overloaded", transient=True, status=529)))
    assert await worker.run_once()
    row = await _job(admin_db, run_id)
    assert (row["status"], row["attempts"], row["last_error_code"]) == ("QUEUED", 1, "overloaded")
    assert await worker.claim() is None  # backing off
    harness.clock.advance(timedelta(seconds=100))
    assert await worker.claim() is not None
