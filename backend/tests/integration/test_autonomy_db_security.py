"""Database-level defences of the Phase 6 tables (docs/phase-6/DESIGN.md section 8), as the real roles.

* A model call is booked on a run or on an evaluation, never both or neither; the workspace's daily total
  leaves evaluations out, and evaluations have a total of their own.
* One evaluation is open at a time. The API cannot write a score, a result or a pass; the agent worker cannot
  start an evaluation; what is finished never changes and is never removed, by any role.
* Ratings of drafts are isolated by business unit, name a succeeded step of their unit once, and are never
  removed.
* A snooze or a dismissal of a recommendation is isolated by business unit, always ends, says why when it is a
  dismissal, and is a record: the API only adds one. A rule's setting is the workspace's and is never removed.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import asyncpg
import pytest

from tests.conftest import TestDatabase

HASH = "d" * 64
Denied = asyncpg.exceptions.InsufficientPrivilegeError
CheckFailed = asyncpg.exceptions.CheckViolationError
ForeignKeyFailed = asyncpg.exceptions.ForeignKeyViolationError
Duplicate = asyncpg.exceptions.UniqueViolationError
DAY = datetime(2026, 12, 25, tzinfo=UTC)


async def _connect(url: str) -> asyncpg.Connection:
    conn = await asyncpg.connect(url)
    for json_type in ("json", "jsonb"):
        await conn.set_type_codec(json_type, encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
    return conn


@pytest.fixture
async def app_db(test_database: TestDatabase) -> AsyncIterator[asyncpg.Connection]:
    conn = await _connect(test_database.app_url)
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
async def agent_db(test_database: TestDatabase) -> AsyncIterator[asyncpg.Connection]:
    conn = await _connect(test_database.agent_worker_url)
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
async def media_db(test_database: TestDatabase) -> AsyncIterator[asyncpg.Connection]:
    conn = await _connect(test_database.media_url)
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
def roles(
    app_db: asyncpg.Connection, agent_db: asyncpg.Connection, admin_db: asyncpg.Connection
) -> dict[str, asyncpg.Connection]:
    """The API, the agent worker and a superuser, for what must hold for every role."""
    return {"api": app_db, "agent": agent_db, "superuser": admin_db}


async def _in_units(conn: asyncpg.Connection, *units: uuid.UUID) -> None:
    """The unit context the application sets for a request (here for the whole connection)."""
    await conn.execute(
        "SELECT set_config('app.business_unit_ids', $1, false)", "{" + ",".join(str(u) for u in units) + "}"
    )


@pytest.fixture
async def owner(admin_db: asyncpg.Connection) -> uuid.UUID:
    user_id = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject, "
        "created_at, updated_at) VALUES ($1, 'pemilik@kbt.test', 'Pemilik', 'ACTIVE', 'https://idp', $2, "
        "now(), now())",
        user_id,
        f"sub-{user_id}",
    )
    return user_id


async def _start(conn: asyncpg.Connection, owner: uuid.UUID, *, status: str = "QUEUED") -> uuid.UUID:
    eval_id = uuid.uuid4()
    await conn.execute(
        "INSERT INTO app.agent_eval_runs (id, status, provider, model_id, effort, max_cost_usd, "
        "planned_calls, started_by, step_up_at, idempotency_key, request_fingerprint, created_at) "
        "VALUES ($1, $2, 'scripted', 'scripted-planner-v1', 'medium', 1, 1, $3, now(), $4, $5, now())",
        eval_id,
        status,
        owner,
        f"eval-{eval_id}",
        HASH,
    )
    return eval_id


async def _score(conn: asyncpg.Connection, eval_id: uuid.UUID, *, passed: bool | None = None) -> uuid.UUID:
    score_id = uuid.uuid4()
    await conn.execute(
        "INSERT INTO app.agent_eval_scores (id, eval_run_id, suite, config, prompt_sha256, cases_sha256, "
        "fingerprint, planned_calls, passed) VALUES ($1, $2, 'stock_idea', 'AUTOMATION', $3, $3, $3, 1, $4)",
        score_id,
        eval_id,
        HASH,
        passed,
    )
    return score_id


async def _result(
    conn: asyncpg.Connection, eval_id: uuid.UUID, score_id: uuid.UUID, *, status: str = "PENDING"
) -> uuid.UUID:
    result_id = uuid.uuid4()
    await conn.execute(
        "INSERT INTO app.agent_eval_results (id, eval_run_id, score_id, position, case_key, repeat, status, "
        "finished_at) VALUES ($1, $2, $3, 1, 'ide_barista', 1, $4::varchar, "
        "CASE WHEN $4::varchar IN ('DONE', 'ERROR') THEN now() END)",
        result_id,
        eval_id,
        score_id,
        status,
    )
    return result_id


async def _ledger(
    conn: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,
    *,
    run_id: uuid.UUID | None = None,
    eval_run_id: uuid.UUID | None = None,
    cost: str = "0.10",
) -> None:
    await conn.execute(
        "INSERT INTO app.model_usage_ledger (id, business_unit_id, run_id, eval_run_id, agent_key, "
        "requested_by, model_alias, status, reserved_usd, cost_usd, created_at, settled_at) "
        "VALUES (gen_random_uuid(), $1, $2, $3, 'orchestrator', $4, 'planner', 'SETTLED', 1, $5, $6, $6)",
        unit,
        run_id,
        eval_run_id,
        owner,
        Decimal(cost),
        DAY + timedelta(hours=1),
    )


async def _draft_step(
    admin_db: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID
) -> dict[str, uuid.UUID]:
    task_id, run_id, step_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.tasks (id, business_unit_id, title, task_type, status, priority, requested_by) "
        "VALUES ($1, $2, 'Ide', 'GENERAL', 'COMPLETED', 3, $3)",
        task_id,
        unit,
        owner,
    )
    await admin_db.execute(
        "INSERT INTO app.agent_runs (id, business_unit_id, task_id, agent_key, agent_version, mode, status, "
        "requested_by, requester_mfa, idempotency_key, request_fingerprint, model_alias, prompt_version, "
        "prompt_sha256, input_snapshot, created_at, updated_at, finished_at) VALUES ($1, $2, $3, "
        "'orchestrator', 6, 'PLAN_AND_EXECUTE', 'COMPLETED', $4, true, $5, $6, 'planner', 'orchestrator.v6', "
        "$6, '{}'::jsonb, now(), now(), now())",
        run_id,
        unit,
        task_id,
        owner,
        f"key-{run_id}",
        HASH,
    )
    await admin_db.execute(
        "INSERT INTO app.tool_executions (id, business_unit_id, run_id, step_index, tool_name, tool_version, "
        "risk_level, requires_approval, input, input_hash, policy_decision, status, idempotency_key, "
        "created_at) VALUES ($1, $2, $3, 1, 'create_stock_idea_draft', 1, 'LOW', false, '{}'::jsonb, $4, "
        "'ALLOW', 'SUCCEEDED', 'step-1', now())",
        step_id,
        unit,
        run_id,
        HASH,
    )
    return {"unit": unit, "task": task_id, "run": run_id, "step": step_id}


async def _rate(
    conn: asyncpg.Connection,
    draft: dict[str, uuid.UUID],
    owner: uuid.UUID,
    *,
    verdict: str = "USED",
    reason: str | None = None,
    note: str | None = None,
) -> uuid.UUID:
    feedback_id = uuid.uuid4()
    await conn.execute(
        "INSERT INTO app.agent_draft_feedback (id, business_unit_id, step_id, verdict, reason, note, source, "
        "decided_by, decided_at) VALUES ($1, $2, $3, $4, $5, $6, 'BUTTON', $7, now())",
        feedback_id,
        draft["unit"],
        draft["step"],
        verdict,
        reason,
        note,
        owner,
    )
    return feedback_id


# ---------------------------------------------------------------------- the usage ledger
async def test_a_model_call_belongs_to_a_run_or_an_evaluation_never_both_or_neither(
    admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID], owner: uuid.UUID
) -> None:
    unit = business_units["STOCK_VIDEO"]
    draft = await _draft_step(admin_db, unit, owner)
    eval_id = await _start(admin_db, owner)
    with pytest.raises(CheckFailed):
        await _ledger(admin_db, unit, owner)
    with pytest.raises(CheckFailed):
        await _ledger(admin_db, unit, owner, run_id=draft["run"], eval_run_id=eval_id)
    await _ledger(admin_db, unit, owner, run_id=draft["run"])
    await _ledger(admin_db, unit, owner, eval_run_id=eval_id)


async def test_the_workspace_total_leaves_evaluations_out(
    admin_db: asyncpg.Connection,
    app_db: asyncpg.Connection,
    agent_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    owner: uuid.UUID,
) -> None:
    unit = business_units["STOCK_VIDEO"]
    draft = await _draft_step(admin_db, unit, owner)
    eval_id = await _start(admin_db, owner)
    await _ledger(admin_db, unit, owner, run_id=draft["run"], cost="0.10")
    await _ledger(admin_db, unit, owner, eval_run_id=eval_id, cost="0.40")
    day = (DAY, DAY + timedelta(days=1))
    for conn in (app_db, agent_db):
        assert await conn.fetchval("SELECT app.model_usage_total($1, $2)", *day) == Decimal("0.10")
        assert await conn.fetchval("SELECT app.eval_usage_total($1, $2)", *day) == Decimal("0.40")
        assert await conn.fetchval("SELECT app.eval_run_usage($1)", eval_id) == Decimal("0.40")


# ---------------------------------------------------------------------- evaluations
async def test_only_one_evaluation_is_open_at_a_time(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, owner: uuid.UUID
) -> None:
    first = await _start(app_db, owner)
    with pytest.raises(Duplicate):
        await _start(app_db, owner)
    await app_db.execute(
        "UPDATE app.agent_eval_runs SET status = 'CANCELLED', cancelled_by = $2, finished_at = now() "
        "WHERE id = $1",
        first,
        owner,
    )
    await _start(app_db, owner)


@pytest.mark.parametrize("status", ["FINISHED", "FAILED", "STOPPED_BUDGET"])
async def test_the_api_only_cancels_an_evaluation(
    app_db: asyncpg.Connection, owner: uuid.UUID, status: str
) -> None:
    eval_id = await _start(app_db, owner)
    with pytest.raises(Denied):
        await app_db.execute(
            "UPDATE app.agent_eval_runs SET status = $2, finished_at = now() WHERE id = $1", eval_id, status
        )


async def test_the_api_cannot_forge_a_pass_or_a_result(app_db: asyncpg.Connection, owner: uuid.UUID) -> None:
    eval_id = await _start(app_db, owner)
    with pytest.raises(Denied):
        await _score(app_db, eval_id, passed=True)
    score_id = await _score(app_db, eval_id)
    with pytest.raises(Denied):
        await _result(app_db, eval_id, score_id, status="DONE")
    result_id = await _result(app_db, eval_id, score_id)
    for statement in (
        "UPDATE app.agent_eval_scores SET passed = true WHERE id = $1",
        "UPDATE app.agent_eval_results SET status = 'DONE' WHERE id = $1",
        "UPDATE app.agent_eval_runs SET max_cost_usd = 99 WHERE id = $1",
    ):
        with pytest.raises(Denied):
            await app_db.execute(statement, result_id)


async def test_an_evaluation_starts_queued(app_db: asyncpg.Connection, owner: uuid.UUID) -> None:
    with pytest.raises(Denied):
        await _start(app_db, owner, status="RUNNING")


async def test_the_agent_worker_works_on_an_evaluation_but_cannot_start_one(
    app_db: asyncpg.Connection, agent_db: asyncpg.Connection, owner: uuid.UUID
) -> None:
    with pytest.raises(Denied):
        await _start(agent_db, owner)
    eval_id = await _start(app_db, owner)
    score_id = await _score(app_db, eval_id)
    result_id = await _result(app_db, eval_id, score_id)
    with pytest.raises(Denied):
        await _score(agent_db, eval_id)
    with pytest.raises(Denied):
        await agent_db.execute("UPDATE app.agent_eval_runs SET max_cost_usd = 99 WHERE id = $1", eval_id)
    with pytest.raises(Denied):  # a pass is recorded while the evaluation runs, not before
        await agent_db.execute("UPDATE app.agent_eval_scores SET passed = true WHERE id = $1", score_id)
    await agent_db.execute("UPDATE app.agent_eval_runs SET status = 'RUNNING' WHERE id = $1", eval_id)
    await agent_db.execute(
        "UPDATE app.agent_eval_results SET status = 'RUNNING', locked_by = 'w', locked_until = now(), "
        "attempts = 1 WHERE id = $1",
        result_id,
    )
    await agent_db.execute(
        "UPDATE app.agent_eval_results SET status = 'DONE', proposals = '[]'::jsonb, checks = '[]'::jsonb, "
        "cost_usd = 0, duration_ms = 5, finished_at = now() WHERE id = $1",
        result_id,
    )
    await agent_db.execute("UPDATE app.agent_eval_scores SET passed = true WHERE id = $1", score_id)
    await agent_db.execute(
        "UPDATE app.agent_eval_runs SET status = 'FINISHED', finished_at = now() WHERE id = $1", eval_id
    )


@pytest.mark.parametrize("role", ["api", "agent", "superuser"])
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.agent_eval_runs SET status = 'RUNNING', finished_at = NULL",
        "DELETE FROM app.agent_eval_runs",
        "UPDATE app.agent_eval_scores SET passed = false",
        "DELETE FROM app.agent_eval_scores",
        "UPDATE app.agent_eval_results SET status = 'PENDING', finished_at = NULL",
        "DELETE FROM app.agent_eval_results",
    ],
)
async def test_a_finished_evaluation_never_changes_for_any_role(
    roles: dict[str, asyncpg.Connection],
    admin_db: asyncpg.Connection,
    owner: uuid.UUID,
    role: str,
    statement: str,
) -> None:
    eval_id = await _start(admin_db, owner, status="RUNNING")
    score_id = await _score(admin_db, eval_id, passed=True)
    await _result(admin_db, eval_id, score_id, status="DONE")
    await admin_db.execute(
        "UPDATE app.agent_eval_runs SET status = 'FINISHED', finished_at = now() WHERE id = $1", eval_id
    )
    with pytest.raises(Denied):
        await roles[role].execute(statement)


async def test_the_media_worker_sees_no_evaluation_and_no_rating(media_db: asyncpg.Connection) -> None:
    for table in ("agent_eval_runs", "agent_eval_scores", "agent_eval_results", "agent_draft_feedback"):
        with pytest.raises(Denied):
            await media_db.execute(f"SELECT 1 FROM app.{table}")


# ---------------------------------------------------------------------- ratings
async def test_ratings_are_isolated_by_business_unit(
    admin_db: asyncpg.Connection,
    app_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    owner: uuid.UUID,
) -> None:
    stock, kopi = business_units["STOCK_VIDEO"], business_units["KOPI_RETAIL"]
    mine = await _draft_step(admin_db, stock, owner)
    theirs = await _draft_step(admin_db, kopi, owner)
    await _rate(admin_db, theirs, owner)
    assert await app_db.fetchval("SELECT count(*) FROM app.agent_draft_feedback") == 0  # no context, no rows
    await _in_units(app_db, stock)
    await _rate(app_db, mine, owner)
    assert await app_db.fetchval("SELECT count(*) FROM app.agent_draft_feedback") == 1
    with pytest.raises(Denied):
        await _rate(app_db, await _draft_step(admin_db, kopi, owner), owner)
    assert await app_db.execute(
        "UPDATE app.agent_draft_feedback SET version = 2 WHERE step_id = $1", theirs["step"]
    ) == ("UPDATE 0")


async def test_a_rating_names_a_step_of_its_own_unit_once(
    admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID], owner: uuid.UUID
) -> None:
    draft = await _draft_step(admin_db, business_units["STOCK_VIDEO"], owner)
    with pytest.raises(ForeignKeyFailed):
        await _rate(admin_db, draft | {"unit": business_units["KOPI_RETAIL"]}, owner)
    await _rate(admin_db, draft, owner)
    with pytest.raises(Duplicate):
        await _rate(admin_db, draft, owner)


@pytest.mark.parametrize(
    ("verdict", "reason", "note"),
    [
        ("NOT_USED", None, None),
        ("USED", "INACCURATE", None),
        ("USED", None, "catatan"),
        ("NOT_USED", "LAINNYA", None),
        ("NOT_USED", "OTHER", "x" * 301),
        ("MAYBE", None, None),
    ],
)
async def test_a_rating_states_why_a_draft_was_not_used(
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    owner: uuid.UUID,
    verdict: str,
    reason: str | None,
    note: str | None,
) -> None:
    draft = await _draft_step(admin_db, business_units["STOCK_VIDEO"], owner)
    with pytest.raises((CheckFailed, asyncpg.exceptions.StringDataRightTruncationError)):
        await _rate(admin_db, draft, owner, verdict=verdict, reason=reason, note=note)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.agent_draft_feedback SET step_id = gen_random_uuid()",
        "UPDATE app.agent_draft_feedback SET business_unit_id = gen_random_uuid()",
        "DELETE FROM app.agent_draft_feedback",
    ],
)
@pytest.mark.parametrize("role", ["api", "agent", "superuser"])
async def test_a_rating_keeps_its_draft_and_is_never_removed(
    roles: dict[str, asyncpg.Connection],
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    owner: uuid.UUID,
    role: str,
    statement: str,
) -> None:
    unit = business_units["STOCK_VIDEO"]
    await _rate(admin_db, await _draft_step(admin_db, unit, owner), owner)
    await _in_units(roles[role], unit)
    with pytest.raises(Denied):
        await roles[role].execute(statement)


async def test_the_agent_worker_reads_and_writes_no_rating(agent_db: asyncpg.Connection) -> None:
    with pytest.raises(Denied):
        await agent_db.execute("SELECT 1 FROM app.agent_draft_feedback")
    with pytest.raises(Denied):
        await agent_db.execute("INSERT INTO app.agent_draft_feedback (id) VALUES (gen_random_uuid())")


# ---------------------------------------------------------------------- recommendations
async def _hide(
    conn: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,
    *,
    kind: str = "SNOOZE",
    reason: str | None = None,
    days: int = 7,
) -> uuid.UUID:
    dismissal_id = uuid.uuid4()
    await conn.execute(
        "INSERT INTO app.insight_dismissals (id, business_unit_id, rule, subject_id, kind, until_at, reason, "
        "dismissed_by, created_at) VALUES ($1, $2, 'KOPI_STOCK_LOW', 'barang-1', $3, $4, $5, $6, $7)",
        dismissal_id,
        unit,
        kind,
        DAY + timedelta(days=days),
        reason,
        owner,
        DAY,
    )
    return dismissal_id


async def test_hidden_recommendations_are_isolated_by_business_unit(
    admin_db: asyncpg.Connection,
    app_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    owner: uuid.UUID,
) -> None:
    kopi, stock = business_units["KOPI_RETAIL"], business_units["STOCK_VIDEO"]
    await _hide(admin_db, stock, owner)
    assert await app_db.fetchval("SELECT count(*) FROM app.insight_dismissals") == 0  # no context, no rows
    await _in_units(app_db, kopi)
    await _hide(app_db, kopi, owner)
    assert await app_db.fetchval("SELECT count(*) FROM app.insight_dismissals") == 1
    with pytest.raises(Denied):
        await _hide(app_db, stock, owner)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.insight_dismissals SET until_at = now() + interval '9 years'",
        "DELETE FROM app.insight_dismissals",
        "DELETE FROM app.insight_rule_settings",
    ],
)
async def test_the_api_only_adds_dismissals_and_never_removes_a_setting(
    app_db: asyncpg.Connection, statement: str
) -> None:
    with pytest.raises(Denied):
        await app_db.execute(statement)


@pytest.mark.parametrize(
    ("kind", "reason", "days"),
    [
        ("DISMISS", None, 90),
        ("DISMISS", "   ", 90),
        ("SNOOZE", "alasan", 7),
        ("DISMISS", "x" * 301, 90),
        ("FOREVER", None, 7),
        ("SNOOZE", None, 0),
        ("SNOOZE", None, -1),
        ("DISMISS", "alasan", 91),
    ],
)
async def test_a_dismissal_says_why_and_always_ends(
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    owner: uuid.UUID,
    kind: str,
    reason: str | None,
    days: int,
) -> None:
    with pytest.raises((CheckFailed, asyncpg.exceptions.StringDataRightTruncationError)):
        await _hide(admin_db, business_units["KOPI_RETAIL"], owner, kind=kind, reason=reason, days=days)


async def test_a_rule_has_one_setting_the_api_may_change(
    app_db: asyncpg.Connection, owner: uuid.UUID
) -> None:
    add = (
        "INSERT INTO app.insight_rule_settings (rule, enabled, threshold, updated_by, updated_at) "
        "VALUES ('KOPI_STOCK_LOW', true, 7, $1, now())"
    )
    await app_db.execute(add, owner)
    with pytest.raises(Duplicate):
        await app_db.execute(add, owner)
    assert await app_db.execute(
        "UPDATE app.insight_rule_settings SET enabled = false, threshold = 10, version = 2"
    ) == ("UPDATE 1")
    with pytest.raises(Denied):
        await app_db.execute("UPDATE app.insight_rule_settings SET rule = 'KOPI_PAYOUT_LATE'")


@pytest.mark.parametrize("table", ["insight_dismissals", "insight_rule_settings"])
async def test_no_worker_reads_recommendation_settings(
    agent_db: asyncpg.Connection, media_db: asyncpg.Connection, table: str
) -> None:
    for conn in (agent_db, media_db):
        with pytest.raises(Denied):
            await conn.execute(f"SELECT 1 FROM app.{table}")
