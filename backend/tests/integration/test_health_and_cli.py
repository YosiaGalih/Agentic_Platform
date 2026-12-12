"""Liveness/readiness probes and the operator CLI (run as subprocesses, as in production)."""

from __future__ import annotations

import uuid

import asyncpg
import pytest

from tests.conftest import (
    CLIENT_SECRET,
    Harness,
    HarnessFactory,
    TestDatabase,
    cli_env,
    sync_agents,
    sync_rbac,
)
from tests.support.cli import run_cli


# ---------------------------------------------------------------------- probes
async def test_liveness_and_readiness(harness: Harness) -> None:
    client = harness.client()
    assert (await client.get("/healthz")).json() == {"status": "ok"}
    ready = await client.get("/readyz")
    assert ready.status_code == 200, ready.text


async def test_not_ready_when_rbac_mirror_drifts(
    harness: Harness, admin_db: asyncpg.Connection, test_database: TestDatabase
) -> None:
    await admin_db.execute(
        "DELETE FROM app.role_permissions WHERE role_code = 'finance' AND permission_code = 'tasks.read'"
    )
    try:
        response = await harness.client().get("/readyz")
        assert response.status_code == 503
        assert response.json() == {
            "status": "not_ready",
            "checks": {"database": True, "redis": True, "rbac_mirror": False, "agent_registry": True},
        }
    finally:
        await sync_rbac(test_database.migrator_url)
    assert (await harness.client().get("/readyz")).status_code == 200


@pytest.mark.parametrize(
    "drift",
    [
        "UPDATE app.agent_definitions SET max_turns = 30 WHERE key = 'orchestrator'",
        "UPDATE app.agent_definitions SET allowed_tools = allowed_tools || '{run_sql}' "
        "WHERE key = 'orchestrator'",
        "INSERT INTO app.agent_definitions SELECT 'rogue', name, description, version, model_alias, "
        "prompt_version, allowed_tools, max_turns, max_tool_calls, max_runtime_seconds, true, now(), NULL "
        "FROM app.agent_definitions WHERE key = 'orchestrator'",
    ],
)
async def test_not_ready_when_the_agent_registry_drifts(
    harness: Harness, admin_db: asyncpg.Connection, test_database: TestDatabase, drift: str
) -> None:
    assert (await harness.client().get("/readyz")).status_code == 200
    await admin_db.execute(drift)
    try:
        response = await harness.client().get("/readyz")
        assert response.status_code == 503
        assert response.json()["checks"]["agent_registry"] is False
    finally:
        await admin_db.execute("DELETE FROM app.agent_definitions WHERE key = 'rogue'")
        await sync_agents(test_database.migrator_url)
    assert (await harness.client().get("/readyz")).status_code == 200


async def test_disabling_an_agent_is_not_drift(harness: Harness, admin_db: asyncpg.Connection) -> None:
    await admin_db.execute("UPDATE app.agent_definitions SET is_enabled = false")
    assert (await harness.client().get("/readyz")).status_code == 200


@pytest.mark.parametrize(
    "override",
    [
        {"redis_url": "redis://127.0.0.1:1/0"},
        {"database_url": "postgresql://nobody:hunter2@127.0.0.1:1/nothing"},
    ],
)
async def test_not_ready_when_a_dependency_is_down(
    make_harness: HarnessFactory, override: dict[str, str]
) -> None:
    harness = await make_harness(**override)
    response = await harness.client().get("/readyz")
    assert response.status_code == 503
    assert "hunter2" not in response.text
    assert "127.0.0.1" not in response.text  # no connection details in public responses


# ---------------------------------------------------------------------- CLI
async def test_check_config(test_database: TestDatabase) -> None:
    ok = await run_cli("check-config", env=cli_env(test_database))
    assert ok.code == 0, ok.output
    assert ok.report == {"command": "check-config", "ok": True, "env": "test"}

    bad = await run_cli(
        "check-config",
        env=cli_env(
            test_database, APP_ENV="production", OIDC_CLIENT_SECRET="change-me", APP_BASE_URL="http://x"
        ),
    )
    assert bad.code == 1
    assert bad.report["ok"] is False
    assert bad.report["problems"]
    assert "change-me" not in bad.output
    assert CLIENT_SECRET not in bad.output


async def test_sync_rbac_is_idempotent(test_database: TestDatabase) -> None:
    for _ in range(2):
        result = await run_cli("sync-rbac", env=cli_env(test_database))
        assert result.code == 0, result.output
        assert result.report["ok"] is True
    assert test_database.migrator_url.split("@")[0].split(":")[-1] not in result.output  # no DSN password


async def test_sync_agents_restores_the_registry_but_never_enables(
    test_database: TestDatabase, admin_db: asyncpg.Connection
) -> None:
    await admin_db.execute(
        "UPDATE app.agent_definitions SET max_turns = 30, is_enabled = false WHERE key = 'orchestrator'"
    )
    for _ in range(2):
        result = await run_cli("sync-agents", env=cli_env(test_database))
        assert result.code == 0, result.output
        assert result.report["ok"] is True
    row = await admin_db.fetchrow(
        "SELECT max_turns, is_enabled FROM app.agent_definitions WHERE key = 'orchestrator'"
    )
    assert (row["max_turns"], row["is_enabled"]) == (3, False)  # a disabled agent stays disabled


async def test_bootstrap_owner(test_database: TestDatabase, admin_db: asyncpg.Connection) -> None:
    env = cli_env(test_database)
    invalid = await run_cli(
        "bootstrap-owner", "--email", "not-an-email", "--display-name", "Boss\x1b[31m", env=env
    )
    assert invalid.code == 1
    assert invalid.report["fields"] == ["display_name", "email"]

    created = await run_cli(
        "bootstrap-owner", "--email", " Boss@KBT.test ", "--display-name", " Boss ", env=env
    )
    assert created.code == 0, created.output
    user = await admin_db.fetchrow(
        "SELECT u.email, u.display_name, u.status, r.role_code, r.scope_type FROM app.users u "
        "JOIN app.user_roles r ON r.user_id = u.id WHERE u.id = $1",
        uuid.UUID(created.report["user_id"]),
    )
    assert dict(user) == {
        "email": "Boss@kbt.test",
        "display_name": "Boss",
        "status": "INVITED",
        "role_code": "owner",
        "scope_type": "GLOBAL",
    }
    audit = await admin_db.fetchrow(
        "SELECT actor_type, safe_metadata FROM app.audit_logs WHERE action = 'system.bootstrap_owner' "
        "AND resource_id = $1",
        created.report["user_id"],
    )
    assert audit["actor_type"] == "SYSTEM"
    assert "Boss@kbt.test" not in str(audit["safe_metadata"])  # no personal data in the audit trail

    again = await run_cli("bootstrap-owner", "--email", "other@kbt.test", "--display-name", "Other", env=env)
    assert again.code == 1
    assert again.report["reason"] == "an owner already exists"


async def test_seed_dev_only_in_local_or_test(
    test_database: TestDatabase, admin_db: asyncpg.Connection
) -> None:
    seeded = await run_cli("seed-dev", env=cli_env(test_database))
    assert seeded.code == 0, seeded.output
    assert len(seeded.report["created"]) == 7
    again = await run_cli("seed-dev", env=cli_env(test_database))
    assert again.report["created"] == []  # idempotent
    statuses = await admin_db.fetch("SELECT DISTINCT status FROM app.users WHERE email LIKE '%@kbt.test'")
    assert [row["status"] for row in statuses] == ["INVITED"]

    refused = await run_cli(
        "seed-dev",
        env=cli_env(
            test_database,
            APP_ENV="staging",
            APP_BASE_URL="https://office.kbt.test",
            OIDC_ISSUER="https://idp.kbt.test",
        ),
    )
    assert refused.code != 0
    assert refused.report.get("ok") is not True
