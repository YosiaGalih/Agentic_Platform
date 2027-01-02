"""What the database lets the automations' scheduler do (docs/phase-6/DESIGN.md sections 6 and 8), as the real
roles.

* The scheduler writes nine tables and nothing else: no money, stock, price, setting or status of the
  business. It reads no contact, bank account, customer, session, draft or conversation.
* It cannot switch an automation on or renew it, only suspend one. For every role, a stage moves along the
  machine of section 5.4 only.
* A run it creates hangs on a live firing of its own and is requested by the person who switched the
  automation on; a task it touches is a firing's. The API cannot create a run that claims to be automatic.
* A period fires once, and what a firing came to never changes.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import asyncpg
import pytest
from app.core.config import to_asyncpg_url
from app.domains.agents.engine import current_engine
from app.domains.agents.evals.service import has_passing_eval
from app.domains.agents.notifications import NotificationKind
from app.domains.identity.sessions import load_grants, load_grants_of_active_users
from app.domains.stock.drafts import stock_context
from app.infrastructure.db import Database, RlsContext

from tests.conftest import SCHEDULER_ROLE, TestDatabase

HASH = "d" * 64
Denied = asyncpg.exceptions.InsufficientPrivilegeError
CheckFailed = asyncpg.exceptions.CheckViolationError
ForeignKeyFailed = asyncpg.exceptions.ForeignKeyViolationError
Duplicate = asyncpg.exceptions.UniqueViolationError
IDEAS = "stock_weekly_ideas"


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
async def scheduler_db(
    test_database: TestDatabase, business_units: dict[str, uuid.UUID]
) -> AsyncIterator[asyncpg.Connection]:
    conn = await _connect(test_database.scheduler_url)
    await _in_units(conn, *business_units.values())
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
def stock(business_units: dict[str, uuid.UUID]) -> uuid.UUID:
    return business_units["STOCK_VIDEO"]


@pytest.fixture
def kopi(business_units: dict[str, uuid.UUID]) -> uuid.UUID:
    return business_units["KOPI_RETAIL"]


async def _in_units(conn: asyncpg.Connection, *units: uuid.UUID) -> None:
    await conn.execute(
        "SELECT set_config('app.business_unit_ids', $1, false)", "{" + ",".join(str(u) for u in units) + "}"
    )


async def _user(admin_db: asyncpg.Connection, name: str) -> uuid.UUID:
    user_id = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject, "
        "created_at, updated_at) VALUES ($1, $2, $3, 'ACTIVE', 'https://idp', $4, now(), now())",
        user_id,
        f"{name.lower()}@kbt.test",
        name,
        f"sub-{user_id}",
    )
    return user_id


@pytest.fixture
async def owner(admin_db: asyncpg.Connection) -> uuid.UUID:
    return await _user(admin_db, "Pemilik")


async def _insert(conn: asyncpg.Connection, table: str, **values: Any) -> None:
    columns = ", ".join(values)
    places = ", ".join(f"${n}" for n in range(1, len(values) + 1))
    await conn.execute(f"INSERT INTO app.{table} ({columns}) VALUES ({places})", *values.values())


async def _set(conn: asyncpg.Connection, table: str, key: str, value: Any, **changes: Any) -> int:
    """How many rows changed."""
    columns = ", ".join(f"{name} = ${n}" for n, name in enumerate(changes, 2))
    status = await conn.execute(
        f"UPDATE app.{table} SET {columns} WHERE {key} = $1", value, *changes.values()
    )
    return int(status.split()[-1])


def _consent(owner: uuid.UUID, **changes: Any) -> dict[str, Any]:
    now = datetime.now(UTC)
    return {
        "activated_by": owner,
        "step_up_at": now,
        "enabled_since": now,
        "evidence_since": now,
        "valid_until": now + timedelta(days=90),
    } | changes


CONSENT = tuple(_consent(uuid.uuid4()))
NO_CONSENT = dict.fromkeys(CONSENT)


async def _automation(
    conn: asyncpg.Connection, owner: uuid.UUID, stage: str = "TRIAL", *, key: str = IDEAS, **changes: Any
) -> str:
    consent = NO_CONSENT if stage == "OFF" else _consent(owner)
    suspended = (
        {"stage_before_suspension": "TRIAL", "suspension_reason": "LOW_USE"} if stage == "SUSPENDED" else {}
    )
    values = {"key": key, "stage": stage, "updated_at": datetime.now(UTC)} | consent | suspended | changes
    await _insert(conn, "automations", **values)
    return key


async def _firing(
    conn: asyncpg.Connection, unit: uuid.UUID, *, key: str = IDEAS, period: str = "2026-W53", **changes: Any
) -> uuid.UUID:
    firing_id = uuid.uuid4()
    now = datetime.now(UTC)
    values = {
        "id": firing_id,
        "automation_key": key,
        "business_unit_id": unit,
        "period_key": period,
        "stage": "TRIAL",
        "status": "RUNNING",
        "created_at": now,
    } | changes
    if values["status"] not in ("WAITING", "RUNNING"):
        values.setdefault("finished_at", now)
    if values["status"] in ("WAITING", "FAILED", "SKIPPED"):
        values.setdefault("reason_code", "AGENTS_PAUSED")
    await _insert(conn, "automation_firings", **values)
    return firing_id


async def _task(conn: asyncpg.Connection, unit: uuid.UUID, by: uuid.UUID, task_id: uuid.UUID) -> uuid.UUID:
    await _insert(
        conn,
        "tasks",
        id=task_id,
        business_unit_id=unit,
        title="Ide video minggu ini",
        task_type="GENERAL",
        status="QUEUED",
        priority=3,
        requested_by=by,
    )
    return task_id


async def _run(
    conn: asyncpg.Connection, unit: uuid.UUID, task_id: uuid.UUID, by: uuid.UUID, **changes: Any
) -> uuid.UUID:
    run_id = uuid.uuid4()
    values = {
        "id": run_id,
        "business_unit_id": unit,
        "task_id": task_id,
        "agent_key": "orchestrator",
        "agent_version": 6,
        "mode": "PLAN_AND_EXECUTE",
        "status": "RECEIVED",
        "requested_by": by,
        "requester_mfa": True,
        "idempotency_key": f"run-{run_id}",
        "request_fingerprint": HASH,
        "model_alias": "planner",
        "prompt_version": "orchestrator.v6",
        "prompt_sha256": HASH,
        "input_snapshot": {},
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
    } | changes
    await _insert(conn, "agent_runs", **values)
    return run_id


async def _started(scheduler_db: asyncpg.Connection, unit: uuid.UUID, owner: uuid.UUID) -> tuple[Any, Any]:
    """A firing with its task, as the scheduler makes them: the firing names the task before it exists."""
    task_id = uuid.uuid4()
    async with scheduler_db.transaction():
        firing_id = await _firing(scheduler_db, unit, task_id=task_id)
        await _task(scheduler_db, unit, owner, task_id)
    return firing_id, task_id


# ---------------------------------------------------------------------- rights
SCHEDULER_MAY_NOT_READ = [
    ("users", "email"),
    ("users", "identity_subject"),
    ("user_sessions", "id"),
    ("user_sessions", "token_hash"),
    ("clients", "contact_name"),
    ("clients", "phone"),
    ("clients", "email"),
    ("clients", "npwp"),
    ("client_document_profiles", "bank_account_number"),
    ("client_payments", "bank_reference"),
    ("kopi_customers", "name"),
    ("kopi_customers", "phone"),
    ("kopi_orders", "customer_id"),
    ("kopi_payments", "reference"),
    ("royalty_lines", "title_text"),
    ("expenses", "payee"),
    ("expenses", "note"),
    ("kopi_cash_movements", "reason"),
    ("client_refunds", "reason"),
    ("stock_items", "release_names"),
    ("stock_submissions", "release_names"),
    ("agent_runs", "input_snapshot"),
    ("agent_runs", "plan_summary"),
    ("tool_executions", "input"),
    ("tool_executions", "output"),
    ("agent_events", "payload"),
    ("approvals", "id"),
    ("audit_logs", "safe_metadata"),
    ("delivery_links", "secret_hash"),
    ("notifications", "body"),
]


@pytest.mark.parametrize(("table", "column"), SCHEDULER_MAY_NOT_READ)
async def test_the_scheduler_cannot_read(scheduler_db: asyncpg.Connection, table: str, column: str) -> None:
    with pytest.raises(Denied):
        await scheduler_db.fetch(f"SELECT {column} FROM app.{table}")


PRIVATE = re.compile(
    r"email|phone|npwp|contact|address|bank|token|secret|identity|_ip$|user_agent|release_names|reference"
    r"|customer|snapshot|summary|session|safe_metadata|password|input$|output$|payload|note$|description"
)
HARMLESS = {"kopi_recipes.note"}  # how a drink is made


async def _columns(admin_db: asyncpg.Connection, privilege: str) -> dict[str, set[str]]:
    """What the scheduler may do, by table: the columns of each."""
    rows = await admin_db.fetch(
        "SELECT c.relname, a.attname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped "
        "WHERE n.nspname = 'app' AND c.relkind IN ('r', 'p', 'v', 'm') "
        "AND has_column_privilege($1, c.oid, a.attnum, $2)",
        SCHEDULER_ROLE,
        privilege,
    )
    found: dict[str, set[str]] = {}
    for table, column in rows:
        found.setdefault(table, set()).add(column)
    return found


async def test_no_private_column_is_readable_by_the_scheduler(admin_db: asyncpg.Connection) -> None:
    """Also one that a later migration adds to a table the scheduler reads whole."""
    readable = await _columns(admin_db, "SELECT")
    private = {
        f"{table}.{column}"
        for table, columns in readable.items()
        for column in columns
        if PRIVATE.search(column)
    }
    assert private <= HARMLESS


async def test_the_scheduler_writes_these_columns_and_nothing_else(admin_db: asyncpg.Connection) -> None:
    assert set(await _columns(admin_db, "INSERT")) == {
        "agent_events",
        "agent_jobs",
        "agent_runs",
        "audit_logs",
        "automation_firings",
        "notifications",
        "scheduler_heartbeats",
        "system_notices",
        "tasks",
    }
    assert await _columns(admin_db, "UPDATE") == {
        "automation_firings": {
            "stage",
            "status",
            "reason_code",
            "task_id",
            "recommendation_count",
            "finished_at",
        },
        "automations": {
            "stage",
            "stage_before_suspension",
            "suspension_reason",
            "consecutive_failures",
            "renewal_reminded_at",
            "version",
            "updated_at",
        },
        "scheduler_heartbeats": {"version", "started_at", "last_seen_at"},
        "tasks": {"status", "assigned_agent_key", "updated_at", "version"},
    }
    removable = await admin_db.fetch(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'app' AND c.relkind IN ('r', 'p') "
        "AND (has_table_privilege($1, c.oid, 'DELETE') OR has_table_privilege($1, c.oid, 'TRUNCATE'))",
        SCHEDULER_ROLE,
    )
    assert removable == []


async def test_the_scheduler_reads_what_the_gates_and_the_idea_context_need(
    test_database: TestDatabase,
    business_units: dict[str, uuid.UUID],
    stock: uuid.UUID,
    owner: uuid.UUID,
) -> None:
    """The recommendations are read as the scheduler in ``test_insight_facts.py``."""
    database = Database(to_asyncpg_url(test_database.scheduler_url), pool_size=1, max_overflow=0)
    now = datetime.now(UTC)
    try:
        async with database.session(RlsContext(None, frozenset(business_units.values()))) as session:
            assert await load_grants(session, owner) == ()
            assert await load_grants_of_active_users(session) == {}
            assert await current_engine(session, now) is None
            assert await has_passing_eval(session, HASH) is False
            found = await stock_context(
                session,
                task_id=uuid.uuid4(),
                business_unit_id=stock,
                can_edit=True,
                can_read=True,
                can_read_royalties=True,
                today=now.date(),
            )
    finally:
        await database.dispose()
    assert found["stock_idea_context"] == {"platforms": [], "recent_titles": [], "best_sellers": []}


# ---------------------------------------------------------------------- stages
async def test_the_scheduler_cannot_switch_an_automation_on_or_renew_it(
    admin_db: asyncpg.Connection, scheduler_db: asyncpg.Connection, owner: uuid.UUID
) -> None:
    with pytest.raises(Denied):
        await _automation(scheduler_db, owner)
    await _automation(admin_db, owner)
    for stage in ("ACTIVE", "OFF"):
        with pytest.raises(Denied, match="does nothing else"):
            await _set(scheduler_db, "automations", "key", IDEAS, stage=stage)
    for column, value in _consent(owner).items():
        with pytest.raises(Denied):
            await _set(scheduler_db, "automations", "key", IDEAS, **{column: value})
    with pytest.raises(Denied):
        await scheduler_db.execute("DELETE FROM app.automations")


async def test_the_scheduler_suspends_with_a_reason(
    admin_db: asyncpg.Connection, scheduler_db: asyncpg.Connection, owner: uuid.UUID
) -> None:
    await _automation(admin_db, owner, "ACTIVE")
    with pytest.raises(CheckFailed):
        await _set(scheduler_db, "automations", "key", IDEAS, stage="SUSPENDED")
    why = {"suspension_reason": "TOOL_NOT_ALLOWED"}
    with pytest.raises(Denied, match="before"):
        await _set(
            scheduler_db,
            "automations",
            "key",
            IDEAS,
            stage="SUSPENDED",
            stage_before_suspension="TRIAL",
            **why,
        )
    assert await _set(
        scheduler_db, "automations", "key", IDEAS, stage="SUSPENDED", stage_before_suspension="ACTIVE", **why
    )
    # The reason is what decides how it may come back: it stays as it was.
    with pytest.raises(Denied):
        await _set(scheduler_db, "automations", "key", IDEAS, suspension_reason="APPROVAL_EXPIRED")


async def test_the_api_does_not_suspend(
    admin_db: asyncpg.Connection, app_db: asyncpg.Connection, owner: uuid.UUID
) -> None:
    await _automation(admin_db, owner)
    with pytest.raises(Denied, match="scheduler"):
        await _set(
            app_db,
            "automations",
            "key",
            IDEAS,
            stage="SUSPENDED",
            stage_before_suspension="TRIAL",
            suspension_reason="LOW_USE",
        )


LIFT = {"stage_before_suspension": None, "suspension_reason": None}
EXPIRED = {"suspension_reason": "APPROVAL_EXPIRED"}


@pytest.mark.parametrize("role", ["api", "superuser"])
@pytest.mark.parametrize(
    ("start", "before", "changes", "allowed"),
    [
        ("OFF", {}, {"stage": "TRIAL"}, True),
        ("OFF", {}, {"stage": "ACTIVE"}, False),
        ("TRIAL", {}, {"stage": "ACTIVE"}, True),
        ("ACTIVE", {}, {"stage": "TRIAL"}, False),
        ("TRIAL", {}, {"stage": "OFF"}, True),
        ("ACTIVE", {}, {"stage": "OFF"}, True),
        ("SUSPENDED", {}, {"stage": "OFF"} | LIFT, True),
        ("SUSPENDED", {}, {"stage": "TRIAL"} | LIFT, True),
        ("SUSPENDED", {"stage_before_suspension": "ACTIVE"}, {"stage": "ACTIVE"} | LIFT, False),
        ("SUSPENDED", {"stage_before_suspension": "ACTIVE"} | EXPIRED, {"stage": "ACTIVE"} | LIFT, True),
        ("SUSPENDED", EXPIRED, {"stage": "ACTIVE"} | LIFT, False),
    ],
)
async def test_the_stage_moves_only_along_the_machine(
    admin_db: asyncpg.Connection,
    app_db: asyncpg.Connection,
    owner: uuid.UUID,
    role: str,
    start: str,
    before: dict[str, Any],
    changes: dict[str, Any],
    allowed: bool,
) -> None:
    conn = {"api": app_db, "superuser": admin_db}[role]
    await _automation(admin_db, owner, start, **before)
    consent: dict[str, Any] = {}
    if changes["stage"] == "OFF":
        consent = NO_CONSENT
    elif changes["stage"] == "TRIAL":
        consent = _consent(owner)
    if allowed:
        assert await _set(conn, "automations", "key", IDEAS, **changes, **consent) == 1
    else:
        with pytest.raises(Denied, match=start):
            await _set(conn, "automations", "key", IDEAS, **changes, **consent)


async def test_an_automation_starts_in_trial_and_is_never_removed(
    admin_db: asyncpg.Connection, app_db: asyncpg.Connection, owner: uuid.UUID
) -> None:
    with pytest.raises(Denied, match="TRIAL"):
        await _automation(app_db, owner, "ACTIVE")
    await _automation(app_db, owner)
    for conn in (app_db, admin_db):
        with pytest.raises(Denied):
            await conn.execute("DELETE FROM app.automations")


async def test_an_automation_that_runs_has_a_consent_that_ends(
    app_db: asyncpg.Connection, owner: uuid.UUID
) -> None:
    now = datetime.now(UTC)
    for changes in (
        {"activated_by": None},
        {"valid_until": None},
        {"valid_until": now + timedelta(days=91)},
        {"evidence_since": None},
    ):
        with pytest.raises(CheckFailed):
            await _automation(app_db, owner, **changes)


async def test_the_evidence_of_a_trial_starts_again_after_a_suspension_for_cause(
    admin_db: asyncpg.Connection, app_db: asyncpg.Connection, owner: uuid.UUID
) -> None:
    """Else yesterday's successes would lift an automation that was stopped for what it did."""
    old = datetime.now(UTC) - timedelta(days=40)
    await _automation(admin_db, owner, "SUSPENDED", evidence_since=old)
    again = {"stage": "TRIAL"} | LIFT | _consent(owner)
    with pytest.raises(Denied, match="evidence"):
        await _set(app_db, "automations", "key", IDEAS, **again | {"evidence_since": old})
    assert await _set(app_db, "automations", "key", IDEAS, **again)
    # Nor is it moved while the trial runs or as it is activated.
    for stage in ("TRIAL", "ACTIVE"):
        with pytest.raises(Denied, match="evidence"):
            await _set(app_db, "automations", "key", IDEAS, stage=stage, evidence_since=old)


async def test_a_consent_that_ran_out_keeps_its_evidence(
    admin_db: asyncpg.Connection, app_db: asyncpg.Connection, owner: uuid.UUID
) -> None:
    old = datetime.now(UTC) - timedelta(days=90)
    await _automation(admin_db, owner, "SUSPENDED", evidence_since=old, **EXPIRED)
    renewed = {"stage": "TRIAL"} | LIFT | _consent(owner, evidence_since=old)
    assert await _set(app_db, "automations", "key", IDEAS, **renewed)


# ---------------------------------------------------------------------- firings
async def test_a_period_fires_once(
    admin_db: asyncpg.Connection, scheduler_db: asyncpg.Connection, owner: uuid.UUID, stock: uuid.UUID
) -> None:
    await _automation(admin_db, owner)
    await _firing(scheduler_db, stock)
    with pytest.raises(Duplicate):
        await _firing(scheduler_db, stock)
    await _firing(scheduler_db, stock, period="2027-W01")


async def test_a_firing_records_the_stage_the_automation_is_in(
    admin_db: asyncpg.Connection, scheduler_db: asyncpg.Connection, owner: uuid.UUID, stock: uuid.UUID
) -> None:
    await _automation(admin_db, owner)
    with pytest.raises(Denied, match="stage"):
        await _firing(scheduler_db, stock, stage="ACTIVE")
    waiting = await _firing(scheduler_db, stock, status="WAITING")
    await _set(admin_db, "automations", "key", IDEAS, stage="ACTIVE")
    with pytest.raises(Denied, match="stage"):
        await _firing(scheduler_db, stock, period="2027-W01")
    # One that waited while the Owner activated the automation fires as active, then keeps its stage.
    started = {"stage": "ACTIVE", "status": "RUNNING", "reason_code": None}
    assert await _set(scheduler_db, "automation_firings", "id", waiting, **started)
    await _set(admin_db, "automations", "key", IDEAS, stage="OFF", **NO_CONSENT)
    with pytest.raises(Denied):
        await _set(scheduler_db, "automation_firings", "id", waiting, stage="TRIAL")
    with pytest.raises(CheckFailed):
        await _firing(scheduler_db, stock, period="2027-W02", stage="OFF")


@pytest.mark.parametrize("role", ["scheduler", "superuser"])
async def test_a_finished_firing_never_changes(
    admin_db: asyncpg.Connection,
    scheduler_db: asyncpg.Connection,
    owner: uuid.UUID,
    stock: uuid.UUID,
    role: str,
) -> None:
    conn = {"scheduler": scheduler_db, "superuser": admin_db}[role]
    await _automation(admin_db, owner)
    firing = await _firing(scheduler_db, stock)
    with pytest.raises(Denied, match="WAITING"):
        await _set(conn, "automation_firings", "id", firing, status="WAITING", reason_code="AGENTS_PAUSED")
    done = {"status": "SUCCEEDED", "finished_at": datetime.now(UTC)}
    assert await _set(conn, "automation_firings", "id", firing, **done)
    for change in ({"status": "FAILED", "reason_code": "X_Y_Z"}, {"recommendation_count": 3}):
        with pytest.raises(Denied, match="finished"):
            await _set(conn, "automation_firings", "id", firing, **change)
    with pytest.raises(Denied):
        await conn.execute("DELETE FROM app.automation_firings")


async def test_the_api_only_reads_firings(
    admin_db: asyncpg.Connection, app_db: asyncpg.Connection, owner: uuid.UUID, stock: uuid.UUID
) -> None:
    await _automation(admin_db, owner)
    await _in_units(app_db, stock)
    with pytest.raises(Denied):
        await _firing(app_db, stock)
    firing = await _firing(admin_db, stock)
    with pytest.raises(Denied):
        await _set(app_db, "automation_firings", "id", firing, reason_code="AGENTS_PAUSED")
    assert await app_db.fetchval("SELECT count(*) FROM app.automation_firings") == 1


async def test_firings_are_isolated_by_business_unit(
    admin_db: asyncpg.Connection,
    app_db: asyncpg.Connection,
    test_database: TestDatabase,
    owner: uuid.UUID,
    stock: uuid.UUID,
    kopi: uuid.UUID,
) -> None:
    await _automation(admin_db, owner)
    await _firing(admin_db, stock)
    await _in_units(app_db, kopi)
    assert await app_db.fetch("SELECT id FROM app.automation_firings") == []
    scheduler = await _connect(test_database.scheduler_url)
    try:
        assert await scheduler.fetch("SELECT id FROM app.automation_firings") == []
        await _in_units(scheduler, kopi)
        with pytest.raises(Denied):
            await _firing(scheduler, stock, period="2027-W01")
    finally:
        await scheduler.close()


@pytest.mark.parametrize(
    "changes",
    [
        {"period": "minggu-1"},
        {"status": "SUCCEEDED", "finished_at": None},
        {"finished_at": datetime(2026, 12, 25, tzinfo=UTC)},
        {"status": "FAILED", "reason_code": None},
        {"recommendation_count": -1},
    ],
)
async def test_a_firing_makes_sense(
    admin_db: asyncpg.Connection, owner: uuid.UUID, stock: uuid.UUID, changes: dict[str, Any]
) -> None:
    await _automation(admin_db, owner)
    with pytest.raises(CheckFailed):
        await _firing(admin_db, stock, **changes)


# ---------------------------------------------------------------------- tasks and runs
async def test_the_scheduler_starts_a_run_for_its_own_live_firing(
    admin_db: asyncpg.Connection, scheduler_db: asyncpg.Connection, owner: uuid.UUID, stock: uuid.UUID
) -> None:
    await _automation(admin_db, owner)
    firing, task = await _started(scheduler_db, stock, owner)
    run = await _run(scheduler_db, stock, task, owner, automation_firing_id=firing)
    assert await scheduler_db.fetchval("SELECT status FROM app.agent_runs WHERE id = $1", run) == "RECEIVED"
    assert await _set(scheduler_db, "tasks", "id", task, status="ASSIGNED") == 1
    with pytest.raises(Duplicate):  # one run per firing
        await _run(scheduler_db, stock, task, owner, automation_firing_id=firing)


@pytest.mark.parametrize(
    "wrong", ["no_firing", "requester", "task", "unit", "session", "status", "finished", "stopped", "expired"]
)
async def test_a_scheduler_run_needs_its_own_live_firing_and_the_activator(
    admin_db: asyncpg.Connection,
    scheduler_db: asyncpg.Connection,
    owner: uuid.UUID,
    stock: uuid.UUID,
    kopi: uuid.UUID,
    wrong: str,
) -> None:
    await _automation(admin_db, owner)
    firing, task = await _started(scheduler_db, stock, owner)
    changes: dict[str, Any] = {"automation_firing_id": firing}
    unit = stock
    match wrong:
        case "no_firing":
            changes = {}
        case "requester":
            changes["requested_by"] = await _user(admin_db, "Admin")
        case "task":
            task = await _task(admin_db, stock, owner, uuid.uuid4())
        case "unit":
            unit = kopi
        case "session":
            changes["requester_session_id"] = uuid.uuid4()
        case "status":
            changes["status"] = "RUNNING"
        case "finished":
            done = {"status": "FAILED", "reason_code": "TIMEOUT", "finished_at": datetime.now(UTC)}
            await _set(scheduler_db, "automation_firings", "id", firing, **done)
        case "stopped":
            await _set(admin_db, "automations", "key", IDEAS, stage="OFF", **NO_CONSENT)
        case "expired":
            past = datetime.now(UTC) - timedelta(days=1)
            await _set(admin_db, "automations", "key", IDEAS, valid_until=past)
    with pytest.raises(Denied):
        await _run(scheduler_db, unit, task, owner, **changes)


async def test_the_api_cannot_create_a_run_that_claims_to_be_automatic(
    admin_db: asyncpg.Connection,
    app_db: asyncpg.Connection,
    scheduler_db: asyncpg.Connection,
    owner: uuid.UUID,
    stock: uuid.UUID,
) -> None:
    await _automation(admin_db, owner)
    firing, task = await _started(scheduler_db, stock, owner)
    await _in_units(app_db, stock)
    with pytest.raises(Denied):
        await _run(app_db, stock, task, owner, automation_firing_id=firing)
    await _run(app_db, stock, task, owner)


async def test_the_scheduler_touches_only_the_tasks_of_its_firings(
    admin_db: asyncpg.Connection, scheduler_db: asyncpg.Connection, owner: uuid.UUID, stock: uuid.UUID
) -> None:
    await _automation(admin_db, owner)
    theirs = await _task(admin_db, stock, owner, uuid.uuid4())
    assert await scheduler_db.fetch("SELECT id FROM app.tasks") == []
    assert await _set(scheduler_db, "tasks", "id", theirs, status="COMPLETED") == 0
    with pytest.raises(Denied):
        await _task(scheduler_db, stock, owner, uuid.uuid4())
    # Nor by naming a person's task in a firing.
    with pytest.raises(Denied, match="new task"):
        await _firing(scheduler_db, stock, task_id=theirs)
    waiting = await _firing(scheduler_db, stock, status="WAITING")
    with pytest.raises(Denied, match="new task"):
        await _set(scheduler_db, "automation_firings", "id", waiting, task_id=theirs)

    other = await _user(admin_db, "Admin")
    with pytest.raises(Denied):
        await _started_for(scheduler_db, stock, other, waiting)
    task = await _started_for(scheduler_db, stock, owner, waiting)
    with pytest.raises(Denied, match="keeps"):
        await _set(scheduler_db, "automation_firings", "id", waiting, task_id=uuid.uuid4())
    # It closes the task after the firing has finished, when people have rated the drafts.
    done = {"status": "SUCCEEDED", "finished_at": datetime.now(UTC)}
    await _set(scheduler_db, "automation_firings", "id", waiting, **done)
    assert await _set(scheduler_db, "tasks", "id", task, status="COMPLETED") == 1


async def _started_for(
    scheduler_db: asyncpg.Connection, unit: uuid.UUID, by: uuid.UUID, firing: uuid.UUID
) -> uuid.UUID:
    task_id = uuid.uuid4()
    async with scheduler_db.transaction():
        started = {"task_id": task_id, "status": "RUNNING", "reason_code": None}
        await _set(scheduler_db, "automation_firings", "id", firing, **started)
        return await _task(scheduler_db, unit, by, task_id)


async def test_a_firing_cannot_name_a_task_that_never_comes(
    admin_db: asyncpg.Connection, scheduler_db: asyncpg.Connection, owner: uuid.UUID, stock: uuid.UUID
) -> None:
    await _automation(admin_db, owner)
    with pytest.raises(ForeignKeyFailed):
        await _firing(scheduler_db, stock, task_id=uuid.uuid4())


async def test_the_scheduler_sees_only_automatic_runs(
    admin_db: asyncpg.Connection, scheduler_db: asyncpg.Connection, owner: uuid.UUID, stock: uuid.UUID
) -> None:
    task_id = await _task(admin_db, stock, owner, uuid.uuid4())
    run_id = await _run(admin_db, stock, task_id, owner)
    assert await scheduler_db.fetch("SELECT id FROM app.agent_runs") == []
    # Of people's runs it learns only whether one is going on, so that it closes no task under it.
    going_on = "SELECT app.task_has_active_run($1)"
    assert await scheduler_db.fetchval(going_on, task_id) is True
    assert await scheduler_db.fetchval(going_on, uuid.uuid4()) is False
    await _set(admin_db, "agent_runs", "id", run_id, status="COMPLETED")
    assert await scheduler_db.fetchval(going_on, task_id) is False


# ---------------------------------------------------------------------- notices and heartbeats
async def test_a_notice_of_the_system_is_sent_once_a_day(scheduler_db: asyncpg.Connection) -> None:
    today = date(2026, 12, 25)
    values = {"kind": "BUDGET_WARNING", "day": today, "created_at": datetime.now(UTC)}
    await _insert(scheduler_db, "system_notices", **values)
    with pytest.raises(Duplicate):
        await _insert(scheduler_db, "system_notices", **values)
    await _insert(scheduler_db, "system_notices", **values | {"day": today + timedelta(days=1)})


async def test_people_see_when_the_scheduler_was_last_alive(
    app_db: asyncpg.Connection, scheduler_db: asyncpg.Connection
) -> None:
    now = datetime.now(UTC)
    beat = {"scheduler_id": "scheduler-1", "version": "dev", "started_at": now, "last_seen_at": now}
    await _insert(scheduler_db, "scheduler_heartbeats", **beat)
    later = now + timedelta(seconds=30)
    assert await _set(scheduler_db, "scheduler_heartbeats", "scheduler_id", "scheduler-1", last_seen_at=later)
    assert await app_db.fetchval("SELECT last_seen_at FROM app.scheduler_heartbeats") == later
    with pytest.raises(Denied):
        await _insert(app_db, "scheduler_heartbeats", **beat | {"scheduler_id": "scheduler-2"})


@pytest.mark.parametrize("kind", list(NotificationKind))
async def test_every_kind_of_notification_is_accepted(
    scheduler_db: asyncpg.Connection, owner: uuid.UUID, kopi: uuid.UUID, kind: NotificationKind
) -> None:
    await _insert(
        scheduler_db,
        "notifications",
        id=uuid.uuid4(),
        business_unit_id=kopi,
        recipient_user_id=owner,
        kind=kind.value,
        title="Ringkasan hari ini",
        link_path="/insights",
        created_at=datetime.now(UTC),
    )


def test_the_four_kinds_of_automations_exist() -> None:
    assert {"AUTOMATION_RESULT", "AUTOMATION_SUSPENDED", "INSIGHTS_DAILY", "BUDGET_WARNING"} <= {
        kind.value for kind in NotificationKind
    }
