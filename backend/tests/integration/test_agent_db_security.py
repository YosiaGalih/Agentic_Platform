"""Database-level defences of the Phase 1 tables, proven as the real runtime role (``kbt_test_app``).

* Every table with a ``business_unit_id`` has row-level security, except the documented exemptions.
* Notifications are readable and markable only by their recipient.
* Agent history (runs, steps, approvals, events, usage ledger) cannot be rewritten or deleted by the
  application role, and the registry mirror only allows ``is_enabled`` to change.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import pytest

from tests.conftest import TestDatabase

# Tables with a business_unit_id column that deliberately have no RLS (docs/phase-1/DESIGN.md s9):
# audit_logs (append-only, read through audit.read only), user_roles (identity data, read by the
# authorizer before any unit is known), agent_jobs and media_jobs (routing data only: ids and timing;
# docs/phase-2/DESIGN.md s9).
RLS_EXEMPT = {"audit_logs", "user_roles", "agent_jobs", "media_jobs"}
HASH = "a" * 64


@pytest.fixture
async def app_db(test_database: TestDatabase) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(test_database.app_url)
    for json_type in ("json", "jsonb"):
        await conn.set_type_codec(json_type, encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
    try:
        yield conn
    finally:
        await conn.close()


async def _user(admin_db: asyncpg.Connection, name: str) -> uuid.UUID:
    user_id = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject, "
        "created_at, updated_at) VALUES ($1, $2, $3, 'ACTIVE', 'https://idp', $4, now(), now())",
        user_id,
        f"{name}@kbt.test",
        name.title(),
        f"sub-{name}-{user_id}",
    )
    return user_id


@pytest.fixture
async def agent_rows(admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]) -> dict[str, Any]:
    """Per unit: a task, a run, a step, an approval, an event, a ledger row and a notification for
    ``alice`` (inserted as superuser, which bypasses RLS)."""
    alice, bob = await _user(admin_db, "alice"), await _user(admin_db, "bob")
    rows: dict[str, Any] = {"alice": alice, "bob": bob, "units": {}}
    for code, unit_id in business_units.items():
        task_id, run_id, step_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        approval_id, notification_id = uuid.uuid4(), uuid.uuid4()
        await admin_db.execute(
            "INSERT INTO app.tasks (id, business_unit_id, title, task_type, status, priority, requested_by) "
            "VALUES ($1, $2, $3, 'GENERAL', 'ASSIGNED', 3, $4)",
            task_id,
            unit_id,
            f"Task {code}",
            alice,
        )
        await admin_db.execute(
            "INSERT INTO app.agent_runs (id, business_unit_id, task_id, agent_key, agent_version, mode, "
            "status, "
            "requested_by, requester_mfa, idempotency_key, request_fingerprint, model_alias, prompt_version, "
            "prompt_sha256, input_snapshot, created_at, updated_at) VALUES ($1, $2, $3, 'orchestrator', 1, "
            "'PLAN_AND_EXECUTE', 'WAITING_APPROVAL', $4, false, $5, $6, 'planner', 'orchestrator.v1', $6, "
            "'{}'::jsonb, now(), now())",
            run_id,
            unit_id,
            task_id,
            alice,
            f"key-{run_id}",
            HASH,
        )
        await admin_db.execute(
            "INSERT INTO app.tool_executions (id, business_unit_id, run_id, step_index, tool_name, "
            "tool_version, "
            "risk_level, requires_approval, input, input_hash, policy_decision, status, idempotency_key, "
            "created_at) VALUES ($1, $2, $3, 1, 'send_client_message', 1, 'MEDIUM', true, '{}'::jsonb, $4, "
            "'REQUIRES_APPROVAL', 'PENDING', 'step-1', now())",
            step_id,
            unit_id,
            run_id,
            HASH,
        )
        await admin_db.execute(
            "INSERT INTO app.approvals (id, business_unit_id, run_id, step_id, tool_name, risk_level, "
            "status, "
            "summary, payload, payload_hash, requested_by, requested_at, expires_at) VALUES ($1, $2, $3, $4, "
            "'send_client_message', 'MEDIUM', 'PENDING', 'Kirim pesan', '{}'::jsonb, $5, $6, now(), "
            "now() + interval '1 day')",
            approval_id,
            unit_id,
            run_id,
            step_id,
            HASH,
            alice,
        )
        await admin_db.execute(
            "INSERT INTO app.agent_events (id, business_unit_id, run_id, event_type, trust_level, "
            "actor_type, "
            "created_at) VALUES (gen_random_uuid(), $1, $2, 'run.created', 'USER', 'USER', now())",
            unit_id,
            run_id,
        )
        await admin_db.execute(
            "INSERT INTO app.model_usage_ledger (id, business_unit_id, run_id, agent_key, requested_by, "
            "model_alias, status, reserved_usd, cost_usd, created_at, settled_at) VALUES (gen_random_uuid(), "
            "$1, $2, 'orchestrator', $3, 'planner', 'SETTLED', 0.25, 0.10, now(), now())",
            unit_id,
            run_id,
            alice,
        )
        await admin_db.execute(
            "INSERT INTO app.notifications (id, business_unit_id, recipient_user_id, kind, title, link_path, "
            "created_at) VALUES ($1, $2, $3, 'APPROVAL_REQUESTED', 'Persetujuan', '/approvals/x', now())",
            notification_id,
            unit_id,
            alice,
        )
        rows["units"][code] = {
            "unit": unit_id,
            "task": task_id,
            "run": run_id,
            "step": step_id,
            "approval": approval_id,
            "notification": notification_id,
        }
    return rows


async def _in_context(
    conn: asyncpg.Connection,
    units: list[uuid.UUID],
    user_id: uuid.UUID | None,
    statement: str,
    *args: Any,
) -> list[asyncpg.Record]:
    async with conn.transaction():
        await conn.execute(
            "SELECT set_config('app.business_unit_ids', $1, true), set_config('app.user_id', $2, true)",
            "{" + ",".join(str(u) for u in units) + "}",
            str(user_id) if user_id else "",
        )
        return list(await conn.fetch(statement, *args))


# ---------------------------------------------------------------------- RLS coverage
async def test_every_business_unit_table_has_row_level_security(admin_db: asyncpg.Connection) -> None:
    rows = await admin_db.fetch(
        """
        SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
               (SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid) AS policies
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'app' AND c.relkind = 'r'
          AND EXISTS (SELECT 1 FROM pg_attribute a
                      WHERE a.attrelid = c.oid AND a.attname = 'business_unit_id' AND NOT a.attisdropped)
        """
    )
    tables = {row["relname"]: row for row in rows}
    assert {"tasks", "agent_runs", "tool_executions", "approvals", "agent_events"} <= set(tables)
    assert {"model_usage_ledger", "notifications"} <= set(tables)
    unprotected = {name for name, row in tables.items() if not row["relrowsecurity"] or not row["policies"]}
    assert unprotected == RLS_EXEMPT


async def test_runtime_role_owns_no_phase1_object(admin_db: asyncpg.Connection) -> None:
    owned = await admin_db.fetch(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "JOIN pg_roles r ON r.oid = c.relowner WHERE n.nspname = 'app' AND r.rolname = 'kbt_test_app'"
    )
    assert owned == []


async def test_rls_scopes_agent_history_to_the_units_in_context(
    app_db: asyncpg.Connection, agent_rows: dict[str, Any], business_units: dict[str, uuid.UUID]
) -> None:
    stock = agent_rows["units"]["STOCK_VIDEO"]
    for table, key in (
        ("agent_runs", "run"),
        ("tool_executions", "step"),
        ("approvals", "approval"),
    ):
        visible = await _in_context(app_db, [stock["unit"]], None, f"SELECT id FROM app.{table}")
        assert {r["id"] for r in visible} == {stock[key]}, table
    for table in ("agent_events", "model_usage_ledger"):
        visible = await _in_context(app_db, [stock["unit"]], None, f"SELECT run_id FROM app.{table}")
        assert {r["run_id"] for r in visible} == {stock["run"]}, table
        assert await _in_context(app_db, [], None, f"SELECT 1 FROM app.{table}") == []


async def test_rls_blocks_agent_rows_written_into_another_unit(
    app_db: asyncpg.Connection, agent_rows: dict[str, Any]
) -> None:
    stock, kopi = agent_rows["units"]["STOCK_VIDEO"], agent_rows["units"]["KOPI_RETAIL"]
    with pytest.raises(asyncpg.InsufficientPrivilegeError, match="row-level security"):
        await _in_context(
            app_db,
            [stock["unit"]],
            None,
            "INSERT INTO app.agent_events (id, business_unit_id, run_id, event_type, trust_level, "
            "actor_type, "
            "created_at) VALUES (gen_random_uuid(), $1, $2, 'forged', 'SYSTEM', 'SYSTEM', now())",
            kopi["unit"],
            kopi["run"],
        )
    # Updating another unit's approval silently matches nothing.
    result = await _in_context(
        app_db,
        [stock["unit"]],
        None,
        "UPDATE app.approvals SET status = 'APPROVED', decided_by = $2, decided_at = now() "
        "WHERE id = $1 RETURNING id",
        kopi["approval"],
        agent_rows["alice"],
    )
    assert result == []


async def test_notifications_are_visible_only_to_their_recipient(
    app_db: asyncpg.Connection, agent_rows: dict[str, Any]
) -> None:
    stock = agent_rows["units"]["STOCK_VIDEO"]
    units = [stock["unit"]]
    mine = await _in_context(app_db, units, agent_rows["alice"], "SELECT id FROM app.notifications")
    assert {r["id"] for r in mine} == {stock["notification"]}
    # Same unit, another user (or no user at all, like the worker): nothing to read or mark.
    for user in (agent_rows["bob"], None):
        assert await _in_context(app_db, units, user, "SELECT id FROM app.notifications") == []
        marked = await _in_context(
            app_db, units, user, "UPDATE app.notifications SET read_at = now() RETURNING id"
        )
        assert marked == []
    # The recipient cannot read a notification of a unit outside the context either.
    assert await _in_context(app_db, [], agent_rows["alice"], "SELECT id FROM app.notifications") == []


async def test_notifications_may_be_inserted_only_into_units_in_context(
    app_db: asyncpg.Connection, agent_rows: dict[str, Any]
) -> None:
    stock, kopi = agent_rows["units"]["STOCK_VIDEO"], agent_rows["units"]["KOPI_RETAIL"]
    insert = (
        "INSERT INTO app.notifications (id, business_unit_id, recipient_user_id, kind, title, link_path, "
        "created_at) VALUES (gen_random_uuid(), $1, $2, 'RUN_FAILED', 'x', '/agents/runs/x', now())"
    )
    await _in_context(app_db, [stock["unit"]], None, insert, stock["unit"], agent_rows["bob"])
    with pytest.raises(asyncpg.InsufficientPrivilegeError, match="row-level security"):
        await _in_context(app_db, [stock["unit"]], None, insert, kopi["unit"], agent_rows["bob"])


@pytest.mark.parametrize(
    "link",
    ["https://evil.test/x", "//evil.test/x", "/\\evil", "javascript:alert(1)", "/approvals/x?y=1", ""],
)
async def test_notification_links_must_be_internal_paths(
    app_db: asyncpg.Connection, agent_rows: dict[str, Any], link: str
) -> None:
    stock = agent_rows["units"]["STOCK_VIDEO"]
    with pytest.raises(asyncpg.CheckViolationError):
        await _in_context(
            app_db,
            [stock["unit"]],
            None,
            "INSERT INTO app.notifications (id, business_unit_id, recipient_user_id, kind, title, link_path, "
            "created_at) VALUES (gen_random_uuid(), $1, $2, 'RUN_FAILED', 'x', $3, now())",
            stock["unit"],
            agent_rows["alice"],
            link,
        )


async def test_daily_spend_function_sees_every_unit_but_returns_one_number(
    app_db: asyncpg.Connection, agent_rows: dict[str, Any]
) -> None:
    stock = agent_rows["units"]["STOCK_VIDEO"]
    total = await _in_context(
        app_db,
        [stock["unit"]],
        None,
        "SELECT app.model_usage_total(now() - interval '1 hour', now() + interval '1 hour') AS total",
    )
    # Three units x 0.10 settled: the aggregate covers the workspace while the rows stay hidden.
    assert str(total[0]["total"]) == "0.30000000"
    rows = await _in_context(app_db, [stock["unit"]], None, "SELECT cost_usd FROM app.model_usage_ledger")
    assert len(rows) == 1


async def test_current_user_id_is_null_without_context(app_db: asyncpg.Connection) -> None:
    assert await app_db.fetchval("SELECT app.current_user_id()") is None


# ---------------------------------------------------------------------- runtime role privileges
@pytest.mark.parametrize(
    "statement",
    [
        # registry mirror: only is_enabled (and its bookkeeping) may change at runtime
        "INSERT INTO app.agent_definitions (key, name, description, version, model_alias, prompt_version, "
        "allowed_tools, max_turns, max_tool_calls, max_runtime_seconds) VALUES ('rogue', 'R', 'r', 1, "
        "'planner', 'x', ARRAY['run_sql'], 1, 1, 5)",
        "UPDATE app.agent_definitions SET allowed_tools = ARRAY['run_sql']",
        "UPDATE app.agent_definitions SET max_tool_calls = 50",
        "UPDATE app.agent_definitions SET model_alias = 'x'",
        "DELETE FROM app.agent_definitions",
        "DELETE FROM app.agent_controls",
        "INSERT INTO app.agent_controls (id) VALUES (2)",
        # runs: identity, scope and request data are immutable; history cannot be deleted
        "UPDATE app.agent_runs SET business_unit_id = gen_random_uuid()",
        "UPDATE app.agent_runs SET requested_by = gen_random_uuid()",
        "UPDATE app.agent_runs SET input_snapshot = '{}'::jsonb",
        "UPDATE app.agent_runs SET idempotency_key = 'xxxxxxxx'",
        "UPDATE app.agent_runs SET agent_key = 'orchestrator'",
        "UPDATE app.agent_runs SET mode = 'PLAN_ONLY'",
        "UPDATE app.agent_runs SET prompt_sha256 = repeat('0', 64)",
        "DELETE FROM app.agent_runs",
        # steps: what was proposed (and approved) cannot be swapped
        "UPDATE app.tool_executions SET input = '{}'::jsonb",
        "UPDATE app.tool_executions SET input_hash = repeat('0', 64)",
        "UPDATE app.tool_executions SET tool_name = 'publish_social_post'",
        "UPDATE app.tool_executions SET policy_decision = 'ALLOW'",
        "UPDATE app.tool_executions SET risk_level = 'LOW'",
        "DELETE FROM app.tool_executions",
        # approvals: the approved payload and its hash are immutable
        "UPDATE app.approvals SET payload = '{}'::jsonb",
        "UPDATE app.approvals SET payload_hash = repeat('0', 64)",
        "UPDATE app.approvals SET risk_level = 'MEDIUM'",
        "UPDATE app.approvals SET requested_by = gen_random_uuid()",
        "UPDATE app.approvals SET expires_at = now() + interval '1 year'",
        "DELETE FROM app.approvals",
        # append-only timeline and ledger
        "UPDATE app.agent_events SET payload = '{}'::jsonb",
        "DELETE FROM app.agent_events",
        "TRUNCATE app.agent_events",
        "UPDATE app.model_usage_ledger SET reserved_usd = 0",
        "UPDATE app.model_usage_ledger SET created_at = now() - interval '2 days'",
        "UPDATE app.model_usage_ledger SET business_unit_id = gen_random_uuid()",
        "DELETE FROM app.model_usage_ledger",
        # notifications: only read_at may change
        "UPDATE app.notifications SET recipient_user_id = gen_random_uuid()",
        "UPDATE app.notifications SET title = 'phish', link_path = '/x'",
        "DELETE FROM app.notifications",
        # job queue: routing fields are fixed
        "UPDATE app.agent_jobs SET run_id = gen_random_uuid()",
        "UPDATE app.agent_jobs SET business_unit_id = gen_random_uuid()",
        "UPDATE app.agent_jobs SET max_attempts = 10",
        "DELETE FROM app.agent_jobs",
        "DELETE FROM app.worker_heartbeats",
        # functions
        "CREATE OR REPLACE FUNCTION app.model_usage_total(p_from timestamptz, p_to timestamptz) "
        "RETURNS numeric LANGUAGE sql AS 'SELECT 0::numeric'",
        "ALTER TABLE app.notifications DISABLE ROW LEVEL SECURITY",
        "DROP POLICY notifications_select ON app.notifications",
    ],
)
async def test_runtime_role_cannot_rewrite_agent_history(app_db: asyncpg.Connection, statement: str) -> None:
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await app_db.execute(statement)


async def test_database_enforces_one_active_run_per_task(
    admin_db: asyncpg.Connection, agent_rows: dict[str, Any]
) -> None:
    stock = agent_rows["units"]["STOCK_VIDEO"]
    with pytest.raises(asyncpg.UniqueViolationError):
        await admin_db.execute(
            "INSERT INTO app.agent_runs (id, business_unit_id, task_id, agent_key, agent_version, mode, "
            "status, "
            "requested_by, requester_mfa, idempotency_key, request_fingerprint, model_alias, prompt_version, "
            "prompt_sha256, input_snapshot, created_at, updated_at) VALUES (gen_random_uuid(), $1, $2, "
            "'orchestrator', 1, 'PLAN_ONLY', 'RECEIVED', $3, false, 'second-key', $4, 'planner', "
            "'orchestrator.v1', $4, '{}'::jsonb, now(), now())",
            stock["unit"],
            stock["task"],
            agent_rows["alice"],
            HASH,
        )


async def test_run_rows_cannot_point_at_another_units_task(
    admin_db: asyncpg.Connection, agent_rows: dict[str, Any]
) -> None:
    stock, kopi = agent_rows["units"]["STOCK_VIDEO"], agent_rows["units"]["KOPI_RETAIL"]
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await admin_db.execute(
            "INSERT INTO app.agent_runs (id, business_unit_id, task_id, agent_key, agent_version, mode, "
            "status, "
            "requested_by, requester_mfa, idempotency_key, request_fingerprint, model_alias, prompt_version, "
            "prompt_sha256, input_snapshot, created_at, updated_at) VALUES (gen_random_uuid(), $1, $2, "
            "'orchestrator', 1, 'PLAN_ONLY', 'COMPLETED', $3, false, 'cross-unit', $4, 'planner', "
            "'orchestrator.v1', $4, '{}'::jsonb, now(), now())",
            stock["unit"],
            kopi["task"],
            agent_rows["alice"],
            HASH,
        )
    # An approval cannot reference a step of another unit either (a KOPI step without an approval).
    kopi_step = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.tool_executions (id, business_unit_id, run_id, step_index, tool_name, tool_version, "
        "risk_level, requires_approval, input, input_hash, policy_decision, status, idempotency_key, "
        "created_at) VALUES ($1, $2, $3, 2, 'send_client_message', 1, 'MEDIUM', true, '{}'::jsonb, $4, "
        "'REQUIRES_APPROVAL', 'PENDING', 'step-2', now())",
        kopi_step,
        kopi["unit"],
        kopi["run"],
        HASH,
    )
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await admin_db.execute(
            "INSERT INTO app.approvals (id, business_unit_id, run_id, step_id, tool_name, risk_level, "
            "status, "
            "summary, payload, payload_hash, requested_by, requested_at, expires_at) VALUES "
            "(gen_random_uuid(), $1, $2, $3, 'x', 'MEDIUM', 'PENDING', 's', '{}'::jsonb, $4, $5, now(), "
            "now() + interval '1 hour')",
            stock["unit"],
            stock["run"],
            kopi_step,
            HASH,
            agent_rows["alice"],
        )
