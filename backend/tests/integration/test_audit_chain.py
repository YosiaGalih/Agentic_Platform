"""Tamper evidence of the audit log: one linear HMAC chain, verified independently of the database.

Tamper simulations run as the superuser (the only role that can disable the append-only trigger) and
restore the original rows, because every test shares the one append-only audit table.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import asyncpg
import pytest
from app.core.secrets import Keyring
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.audit.verify import VerifyResult, verify_chain

from tests.conftest import (
    AUDIT_KEY,
    CLIENT_SECRET,
    NEXT_AUDIT_KEY,
    Harness,
    HarnessFactory,
    TestDatabase,
    cli_env,
)
from tests.support.cli import run_cli


def _event(marker: str) -> AuditEvent:
    return AuditEvent(
        action="test.audit_chain",
        resource_type="test",
        resource_id=marker,
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.SYSTEM,
        metadata={"marker": marker},
    )


async def _verify(harness: Harness, keyring: Keyring | None = None) -> VerifyResult:
    async with harness.services.database.session() as session:
        return await verify_chain(session, keyring or harness.settings.audit_keyring, batch_size=7)


@asynccontextmanager
async def _trigger_disabled(admin_db: asyncpg.Connection) -> AsyncIterator[None]:
    await admin_db.execute("ALTER TABLE app.audit_logs DISABLE TRIGGER trg_audit_logs_append_only")
    try:
        yield
    finally:
        await admin_db.execute("ALTER TABLE app.audit_logs ENABLE TRIGGER trg_audit_logs_append_only")


async def test_concurrent_writers_form_one_verifiable_chain(
    harness: Harness, admin_db: asyncpg.Connection
) -> None:
    before = await _verify(harness)
    assert before.ok, before
    await asyncio.gather(*(harness.services.audit.record_independent(_event(f"c{i}")) for i in range(20)))
    after = await _verify(harness)
    assert after.ok, after
    assert after.entries_checked == before.entries_checked + 20
    links = await admin_db.fetchval(
        "SELECT count(*) FROM app.audit_logs a JOIN app.audit_logs b ON b.prev_hash = a.entry_hash"
    )
    total = await admin_db.fetchval("SELECT count(*) FROM app.audit_logs")
    assert links == total - 1  # every entry but the first links to exactly one predecessor


async def test_modified_entry_is_detected(harness: Harness, admin_db: asyncpg.Connection) -> None:
    await harness.services.audit.record_independent(_event("modify-target"))
    await harness.services.audit.record_independent(_event("after-target"))
    row = await admin_db.fetchrow(
        "SELECT id, seq, safe_metadata FROM app.audit_logs WHERE resource_id = 'modify-target'"
    )
    async with _trigger_disabled(admin_db):
        await admin_db.execute(
            "UPDATE app.audit_logs SET safe_metadata = $2 WHERE id = $1", row["id"], {"marker": "forged"}
        )
        try:
            result = await _verify(harness)
            assert not result.ok
            assert result.first_bad_seq == row["seq"]
            assert result.reason == "entry_hash does not match the entry content"
        finally:
            await admin_db.execute(
                "UPDATE app.audit_logs SET safe_metadata = $2 WHERE id = $1", row["id"], row["safe_metadata"]
            )
    assert (await _verify(harness)).ok


async def test_deleted_entry_is_detected(harness: Harness, admin_db: asyncpg.Connection) -> None:
    for marker in ("del-1", "del-2", "del-3"):
        await harness.services.audit.record_independent(_event(marker))
    victim = await admin_db.fetchrow("SELECT id FROM app.audit_logs WHERE resource_id = 'del-2'")
    successor_seq = await admin_db.fetchval("SELECT seq FROM app.audit_logs WHERE resource_id = 'del-3'")
    await admin_db.execute(
        "CREATE TEMP TABLE audit_backup AS SELECT * FROM app.audit_logs WHERE id = $1", victim["id"]
    )
    try:
        async with _trigger_disabled(admin_db):
            await admin_db.execute("DELETE FROM app.audit_logs WHERE id = $1", victim["id"])
            try:
                result = await _verify(harness)
                assert not result.ok
                assert result.first_bad_seq == successor_seq
                assert result.reason == "prev_hash does not link to the previous entry"
            finally:
                await admin_db.execute(
                    "INSERT INTO app.audit_logs OVERRIDING SYSTEM VALUE SELECT * FROM audit_backup"
                )
    finally:
        await admin_db.execute("DROP TABLE audit_backup")
    assert (await _verify(harness)).ok


async def test_key_rotation_keeps_history_verifiable(
    harness: Harness, make_harness: HarnessFactory, admin_db: asyncpg.Connection
) -> None:
    await harness.services.audit.record_independent(_event("old-key"))
    rotated = await make_harness(audit_hmac_keys=f"next2027:{NEXT_AUDIT_KEY},test2026:{AUDIT_KEY}")
    await rotated.services.audit.record_independent(_event("new-key"))
    kids = dict(
        await admin_db.fetch(
            "SELECT resource_id, hmac_key_id FROM app.audit_logs WHERE resource_id IN ('old-key', 'new-key')"
        )
    )
    assert kids == {"old-key": "test2026", "new-key": "next2027"}
    assert (await _verify(rotated)).ok

    dropped_old = await _verify(rotated, Keyring.parse(f"next2027:{NEXT_AUDIT_KEY}"))
    assert not dropped_old.ok
    assert dropped_old.reason == "unknown hmac key id 'test2026'"
    wrong_key = await _verify(rotated, Keyring.parse(f"next2027:{AUDIT_KEY},test2026:{AUDIT_KEY}"))
    assert not wrong_key.ok
    assert wrong_key.reason == "entry_hash does not match the entry content"


async def test_failed_business_transaction_leaves_no_audit_entry(
    harness: Harness, admin_db: asyncpg.Connection
) -> None:
    async with harness.services.database.session() as session:
        uow = UnitOfWork(session, harness.services.audit)
        uow.record(_event("rolled-back"))
        await uow.rollback()
    assert (
        await admin_db.fetchval("SELECT count(*) FROM app.audit_logs WHERE resource_id = 'rolled-back'") == 0
    )
    assert (await _verify(harness)).ok


async def test_audit_verify_cli(
    test_database: TestDatabase, harness: Harness, admin_db: asyncpg.Connection
) -> None:
    await harness.services.audit.record_independent(_event("cli"))
    env = cli_env(test_database)
    result = await run_cli("audit-verify", env=env)
    assert result.code == 0, result.output
    assert result.report["ok"] is True
    for secret in (AUDIT_KEY, NEXT_AUDIT_KEY, CLIENT_SECRET, urlsplit(test_database.app_url).password or "?"):
        assert secret not in result.output

    row = await admin_db.fetchrow("SELECT id, action FROM app.audit_logs WHERE resource_id = 'cli'")
    async with _trigger_disabled(admin_db):
        await admin_db.execute("UPDATE app.audit_logs SET action = 'test.forged' WHERE id = $1", row["id"])
        try:
            result = await run_cli("audit-verify", env=env)
        finally:
            await admin_db.execute(
                "UPDATE app.audit_logs SET action = $2 WHERE id = $1", row["id"], row["action"]
            )
    assert result.code == 2, result.output
    assert result.report["ok"] is False
    assert result.report["first_bad_seq"] is not None


@pytest.mark.parametrize(
    ("marker", "secret"), [("password=hunter2", "hunter2"), ("Bearer abc.def.ghi", "abc.def")]
)
async def test_secrets_in_metadata_are_redacted_before_hashing(
    harness: Harness, admin_db: asyncpg.Connection, marker: str, secret: str
) -> None:
    resource = str(uuid.uuid4())
    event = AuditEvent(
        action="test.audit_chain",
        resource_type="test",
        resource_id=resource,
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.SYSTEM,
        metadata={
            "note": marker,
            "access_token": "eyJhbGciOiJIUzI1NiJ9.e30.x",
            "nested": {"client_secret": "s"},
        },
    )
    await harness.services.audit.record_independent(event)
    stored = await admin_db.fetchval(
        "SELECT safe_metadata FROM app.audit_logs WHERE resource_id = $1", resource
    )
    assert "eyJhbGciOiJIUzI1NiJ9" not in json.dumps(stored)
    assert secret not in stored["note"]
    assert stored["access_token"] != "eyJhbGciOiJIUzI1NiJ9.e30.x"
    assert stored["nested"]["client_secret"] != "s"
    assert (await _verify(harness)).ok
