"""What the database lets each role do with the records about the system (migration 0019)."""

# ruff: noqa: F811 - fixtures of another module are parameters here
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import asyncpg
import pytest

from tests.integration.test_kopi_db_security import agent_db, app_db, media_db  # noqa: F401
from tests.integration.test_scheduler_db_security import scheduler_db  # noqa: F401

Denied = asyncpg.exceptions.InsufficientPrivilegeError
CheckFailed = asyncpg.exceptions.CheckViolationError
NOW = datetime(2027, 1, 5, 3, tzinfo=UTC)
RECORD = "INSERT INTO app.system_records (id, kind, ok, finished_at) VALUES ($1, $2, true, $3)"
HEARTBEAT = (
    "INSERT INTO app.service_heartbeats (service, instance, version, last_seen_at, facts) "
    "VALUES ($1, 'x', '1', now(), $2)"
)
QUEUES = "SELECT * FROM app.system_queues(now())"
REFUSALS = "SELECT app.most_refusals('infinity')"  # after everything that other tests left


async def test_the_api_records_the_night_and_no_backup(app_db: asyncpg.Connection) -> None:
    for kind in ("AUDIT_CHAIN", "KOPI_STOCK"):
        await app_db.execute(RECORD, uuid.uuid4(), kind, NOW)
    for kind in ("BACKUP_DATABASE", "BACKUP_STORAGE", "RESTORE_DRILL"):
        with pytest.raises(Denied):
            await app_db.execute(RECORD, uuid.uuid4(), kind, NOW)
    for statement in ("UPDATE app.system_records SET ok = true", "DELETE FROM app.system_records"):
        with pytest.raises(Denied):
            await app_db.execute(statement)
    with pytest.raises(Denied):
        await app_db.execute(HEARTBEAT, "MEDIA_WORKER", {})


async def test_the_scheduler_reads_all_of_it_and_writes_none(scheduler_db: asyncpg.Connection) -> None:
    for query in ("SELECT * FROM app.system_records", "SELECT * FROM app.service_heartbeats"):
        await scheduler_db.fetch(query)
    assert {row["queue"] for row in await scheduler_db.fetch(QUEUES)} == {"AI", "MEDIA"}
    assert await scheduler_db.fetchval(REFUSALS) == 0
    with pytest.raises(Denied):
        await scheduler_db.execute(RECORD, uuid.uuid4(), "AUDIT_CHAIN", NOW)
    with pytest.raises(Denied):
        await scheduler_db.fetch("SELECT status FROM app.media_jobs")


async def test_the_media_worker_speaks_for_itself_only(media_db: asyncpg.Connection) -> None:
    await media_db.execute(HEARTBEAT, "MEDIA_WORKER", {})
    with pytest.raises(CheckFailed):
        await media_db.execute(HEARTBEAT, "SCHEDULER", {})
    for query in ("SELECT * FROM app.system_records", QUEUES, REFUSALS):
        with pytest.raises(Denied):
            await media_db.fetch(query)


async def test_the_agent_worker_sees_nothing_of_it(agent_db: asyncpg.Connection) -> None:
    for query in (
        "SELECT * FROM app.system_records",
        "SELECT * FROM app.service_heartbeats",
        QUEUES,
        REFUSALS,
    ):
        with pytest.raises(Denied):
            await agent_db.fetch(query)
