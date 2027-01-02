"""Helpers for the automations' tests: a passed evaluation of an engine, firings, and drafts people rated.

Written as the superuser, for the state a test starts from; what the application itself writes is tested
through the API and the scheduler.
"""

from __future__ import annotations

import itertools
import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
from app.core.config import SchedulerSettings, to_asyncpg_url
from app.domains.agents.engine import Engine
from app.domains.agents.evals.cases import EvalConfig
from app.domains.agents.evals.fingerprint import eval_fingerprint
from app.domains.agents.providers.scripted import SCRIPTED_MODEL_ID
from app.domains.agents.registry import ORCHESTRATOR
from app.domains.agents.run_creation import Requester, create_run
from app.domains.agents.states import RunMode
from app.domains.audit.service import ActorType, AuditWriter
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.automations.registry import AUTOMATIONS, IDEAS_TASK_TEXT, IDEAS_TASK_TITLE, automation_block
from app.domains.automations.scheduler import Scheduler, SchedulerContext
from app.domains.identity.sessions import active_actor
from app.domains.stock.drafts import stock_context
from app.domains.system.monitor import SystemMonitor
from app.infrastructure.db import Database, RlsContext
from app.infrastructure.models import AutomationFiring, Task

from tests.conftest import Harness

HASH = "e" * 64
IDEAS = "stock_weekly_ideas"
SUMMARY = "kopi_daily_summary"
MORNING = "morning_recommendations"
_periods = itertools.count(1)

# What the stop button writes, for a test without a browser.
STOP = (
    "UPDATE app.automations SET stage = 'OFF', activated_by = NULL, step_up_at = NULL, enabled_since = NULL, "
    "evidence_since = NULL, valid_until = NULL, eval_score_id = NULL, updated_at = now(), "
    "version = version + 1"
)


async def insert(admin_db: asyncpg.Connection, table: str, **values: Any) -> None:
    columns = ", ".join(values)
    places = ", ".join(f"${n}" for n in range(1, len(values) + 1))
    await admin_db.execute(f"INSERT INTO app.{table} ({columns}) VALUES ({places})", *values.values())


async def finished_eval(
    admin_db: asyncpg.Connection,
    engine: Engine,
    *,
    by: uuid.UUID,
    at: datetime,
    suite: str = "stock_idea",
    config: EvalConfig = EvalConfig.AUTOMATION,
    passed: bool = True,
) -> uuid.UUID:
    """The score of an evaluation of ``engine`` that ran to its end at ``at``."""
    fingerprint = eval_fingerprint(engine, suite, config)
    run_id, score_id = uuid.uuid4(), uuid.uuid4()
    await insert(
        admin_db,
        "agent_eval_runs",
        id=run_id,
        status="FINISHED",
        provider=engine.provider,
        model_id=engine.model_id,
        effort=engine.effort,
        max_cost_usd=0,
        planned_calls=1,
        started_by=by,
        step_up_at=at,
        idempotency_key=f"seed-{run_id}",
        request_fingerprint=HASH,
        created_at=at,
        finished_at=at,
    )
    await insert(
        admin_db,
        "agent_eval_scores",
        id=score_id,
        eval_run_id=run_id,
        suite=suite,
        config=config.value,
        prompt_sha256=fingerprint.prompt_sha256,
        cases_sha256=fingerprint.cases_sha256,
        fingerprint=fingerprint.value,
        planned_calls=1,
        security_passed=1,
        security_total=1,
        function_passed=1 if passed else 0,
        function_total=1,
        passed=passed,
    )
    return score_id


async def live_automation(
    admin_db: asyncpg.Connection, key: str, *, by: uuid.UUID, at: datetime, stage: str = "TRIAL"
) -> None:
    """An automation someone switched on at ``at``."""
    await insert(
        admin_db,
        "automations",
        key=key,
        stage=stage,
        activated_by=by,
        step_up_at=at,
        enabled_since=at,
        evidence_since=at,
        valid_until=at + timedelta(days=90),
        updated_at=at,
        version=1,
    )


async def seed_firing(
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    *,
    key: str,
    at: datetime,
    status: str = "SUCCEEDED",
    **values: Any,
) -> uuid.UUID:
    """A firing of a period of its own."""
    firing_id = uuid.uuid4()
    day = datetime(2031, 1, 1) + timedelta(days=next(_periods))  # noqa: DTZ001 - only its date is used
    row = {
        "id": firing_id,
        "automation_key": key,
        "business_unit_id": unit,
        "period_key": day.date().isoformat(),
        "stage": "TRIAL",
        "status": status,
        "created_at": at,
        "finished_at": None if status in ("WAITING", "RUNNING") else at,
        "reason_code": "MODEL_ERROR" if status in ("WAITING", "FAILED", "SKIPPED") else None,
    } | values
    await insert(admin_db, "automation_firings", **row)
    return firing_id


def _ideas_prompt() -> str:
    engine = Engine(provider="scripted", model_id=SCRIPTED_MODEL_ID, effort="high")
    return eval_fingerprint(engine, "stock_idea", EvalConfig.AUTOMATION).prompt_sha256


async def seed_run(
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    *,
    by: uuid.UUID,
    at: datetime,
    key: str = IDEAS,
    status: str = "SUCCEEDED",
    failure_code: str | None = None,
    model_id: str = SCRIPTED_MODEL_ID,
    prompt_sha256: str | None = None,
) -> tuple[uuid.UUID, uuid.UUID]:
    """An automatic run with its firing and task, as the scheduler and the worker leave them; answered by the
    simulated model from today's prompt."""
    task_id, run_id = uuid.uuid4(), uuid.uuid4()
    await insert(
        admin_db,
        "tasks",
        id=task_id,
        business_unit_id=unit,
        title="Ide klip stock untuk minggu ini",
        task_type="GENERAL",
        status="COMPLETED" if status == "SUCCEEDED" else "FAILED",
        priority=3,
        requested_by=by,
    )
    firing_id = await seed_firing(admin_db, unit, key=key, at=at, status=status, task_id=task_id)
    await insert(
        admin_db,
        "agent_runs",
        id=run_id,
        business_unit_id=unit,
        task_id=task_id,
        agent_key="orchestrator",
        agent_version=6,
        mode="PLAN_AND_EXECUTE",
        status="COMPLETED" if status == "SUCCEEDED" else "FAILED",
        failure_code=failure_code or (None if status == "SUCCEEDED" else "PLAN_REJECTED_BY_POLICY"),
        requested_by=by,
        requester_mfa=True,
        automation_firing_id=firing_id,
        idempotency_key=f"run-{run_id}",
        request_fingerprint=HASH,
        model_alias="planner",
        prompt_version="orchestrator.v6",
        model_id=model_id,
        prompt_sha256=prompt_sha256 or _ideas_prompt(),
        input_snapshot={},
        created_at=at,
        updated_at=at,
        finished_at=at,
    )
    return run_id, firing_id


async def seed_step(
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    run_id: uuid.UUID,
    index: int,
    *,
    at: datetime,
    tool: str = "create_stock_idea_draft",
    reason: str | None = None,
) -> uuid.UUID:
    """A proposal of the run: written, or refused for ``reason``."""
    step_id = uuid.uuid4()
    await insert(
        admin_db,
        "tool_executions",
        id=step_id,
        business_unit_id=unit,
        run_id=run_id,
        step_index=index,
        tool_name=tool,
        tool_version=1,
        risk_level="LOW",
        requires_approval=False,
        input={},
        input_hash=HASH,
        policy_decision="DENY" if reason else "ALLOW",
        policy_reason=reason,
        status="DENIED" if reason else "SUCCEEDED",
        idempotency_key=f"step-{step_id}",
        output=None if reason else {},
        created_at=at,
        started_at=None if reason else at,
        finished_at=at,
    )
    return step_id


def scheduler_database(harness: Harness) -> Database:
    """A connection as the scheduler's own role."""
    url = to_asyncpg_url(harness.database.scheduler_url)
    database = Database(url, pool_size=1, max_overflow=1, application_name="kbt-scheduler-test")
    harness.on_close(database.dispose)
    return database


def _week() -> str:
    """A week no other test of this process used; the key has room for two digits only."""
    years, week = divmod(next(_periods), 53)
    return f"{2032 + years}-W{week + 1:02d}"


async def automated_run(
    harness: Harness,
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    *,
    by: uuid.UUID,
    key: str = IDEAS,
) -> uuid.UUID:
    """A weekly task and its run, made with the scheduler's role as the scheduler makes them."""
    now = harness.clock.now()
    if await admin_db.fetchval("SELECT count(*) FROM app.automations WHERE key = $1", key) == 0:
        await live_automation(admin_db, key, by=by, at=now)
    stage = await admin_db.fetchval("SELECT stage FROM app.automations WHERE key = $1", key)
    task_id, firing_id = uuid.uuid4(), uuid.uuid4()
    database = scheduler_database(harness)
    audit = AuditWriter(database, harness.settings.audit_keyring, harness.clock)
    async with database.session(RlsContext(user_id=None, business_unit_ids=frozenset({unit}))) as session:
        uow = UnitOfWork(session, audit)
        firing = AutomationFiring(
            id=firing_id,
            automation_key=key,
            business_unit_id=unit,
            period_key=_week(),
            stage=stage,
            status="RUNNING",
            task_id=task_id,
            created_at=now,
        )
        session.add(firing)
        await session.flush()  # the firing names its task before the task exists
        task = Task(
            id=task_id,
            business_unit_id=unit,
            title=IDEAS_TASK_TITLE,
            description=IDEAS_TASK_TEXT,
            task_type="GENERAL",
            status="QUEUED",
            priority=3,
            requested_by=by,
            created_at=now,
            updated_at=now,
            version=1,
        )
        session.add(task)
        await session.flush()
        actor = await active_actor(session, by)
        assert actor is not None
        run = await create_run(
            uow,
            task=task,
            requester=Requester(actor, session_id=None, mfa=True, actor_type=ActorType.SYSTEM),
            spec=ORCHESTRATOR,
            mode=RunMode.PLAN_AND_EXECUTE,
            idempotency_key=f"automation-{firing_id}",
            fingerprint=HASH,
            snapshot={
                "task": {"id": str(task_id), "title": task.title, "description": task.description},
                "business_unit": {"id": str(unit), "code": "STOCK_VIDEO", "name": "Stock Video"},
                **await stock_context(
                    session,
                    task_id=task_id,
                    business_unit_id=unit,
                    can_edit=True,
                    can_read=True,
                    can_read_royalties=True,
                    today=now.date(),
                ),
                "automation": automation_block(AUTOMATIONS[IDEAS]),
            },
            settings=harness.settings,
            now=now,
            automation_firing_id=firing_id,
        )
        run_id = run.id
        await uow.commit()
    return run_id


async def rated_ideas(
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    *,
    by: uuid.UUID,
    at: datetime,
    used: int,
    unused: int,
    **run: Any,
) -> None:
    """Ideas of automatic runs of three each, in the order used, then not used; ``run`` as ``seed_run``."""
    verdicts = ["USED"] * used + ["NOT_USED"] * unused
    for start in range(0, len(verdicts), 3):
        run_id, _ = await seed_run(admin_db, unit, by=by, at=at, **run)
        for index, verdict in enumerate(verdicts[start : start + 3], start=1):
            step_id = await seed_step(admin_db, unit, run_id, index, at=at)
            await insert(
                admin_db,
                "agent_draft_feedback",
                id=uuid.uuid4(),
                business_unit_id=unit,
                step_id=step_id,
                verdict=verdict,
                reason=None if verdict == "USED" else "NOT_NEEDED",
                source="BUTTON",
                decided_by=by,
                decided_at=at,
                version=1,
            )


async def suspended(
    admin_db: asyncpg.Connection, key: str, reason: str, *, updated_at: datetime | None = None
) -> None:
    """What the scheduler does to an automation; the superuser may."""
    await admin_db.execute(
        "UPDATE app.automations SET stage_before_suspension = stage, stage = 'SUSPENDED', "
        "suspension_reason = $2, version = version + 1, updated_at = COALESCE($3, updated_at) WHERE key = $1",
        key,
        reason,
        updated_at,
    )


async def automation(client: httpx.AsyncClient, key: str) -> dict[str, Any]:
    response = await client.get("/api/v1/automations")
    assert response.status_code == 200, response.text
    return dict(next(item for item in response.json()["items"] if item["key"] == key))


async def command(
    client: httpx.AsyncClient, key: str, name: str, version: int | None = None
) -> httpx.Response:
    """``name`` as the page sends it: with the version it shows, unless the test names another."""
    if name == "stop":
        return await client.post(f"/api/v1/automations/{key}/stop")
    if version is None:
        version = (await automation(client, key))["version"]
    return await client.post(f"/api/v1/automations/{key}/{name}", json={"version": version})


def make_scheduler(
    harness: Harness, *, scheduler_id: str = "test-scheduler-1", **overrides: Any
) -> Scheduler:
    """A scheduler connected as its own database role, on the harness clock."""
    api = harness.settings
    values: dict[str, Any] = {
        "app_env": "test",
        "database_url": harness.database.scheduler_url,
        "audit_hmac_keys": api.audit_hmac_keys.get_secret_value(),
        "scheduler_id": scheduler_id,
        "agent_daily_budget_usd": api.agent_daily_budget_usd,
        "agent_job_max_attempts": api.agent_job_max_attempts,
    }
    settings = SchedulerSettings(**(values | overrides))
    database = scheduler_database(harness)
    return Scheduler(
        SchedulerContext(
            database=database,
            audit=AuditWriter(database, settings.audit_keyring, harness.clock),
            clock=harness.clock,
            settings=settings,
            scheduler_id=scheduler_id,
        )
    )


def set_clock(harness: Harness, when: datetime) -> None:
    harness.clock.offset += when - harness.clock.now()


async def close_day(
    admin_db: asyncpg.Connection, unit: uuid.UUID, day: date, *, by: uuid.UUID, at: datetime
) -> uuid.UUID:
    """A business date of the coffee shop that was closed at ``at``."""
    close_id = uuid.uuid4()
    zero = Decimal(0)
    await insert(
        admin_db,
        "kopi_day_closes",
        id=close_id,
        business_unit_id=unit,
        business_date=day,
        expected_cash=Decimal(7310042),
        expected_qris=zero,
        expected_transfer=zero,
        counted_cash=Decimal(7310042),
        counted_qris=zero,
        counted_transfer=zero,
        currency_code="IDR",
        closed_by=by,
        closed_at=at,
        step_up_at=at,
        closed_by_recorder=False,
        idempotency_key=f"tutup-{day}",
        request_fingerprint=HASH,
    )
    return close_id


async def firings_of(admin_db: asyncpg.Connection, key: str) -> list[asyncpg.Record]:
    return list(
        await admin_db.fetch(
            "SELECT * FROM app.automation_firings WHERE automation_key = $1 ORDER BY period_key", key
        )
    )


async def stage_of(admin_db: asyncpg.Connection, key: str) -> tuple[str, str | None, int]:
    """Stage, reason of a suspension, failures in a row."""
    row = await admin_db.fetchrow("SELECT * FROM app.automations WHERE key = $1", key)
    return (row["stage"], row["suspension_reason"], row["consecutive_failures"])


def make_monitor(
    harness: Harness, *, monotonic: Callable[[], float] = lambda: 0.0, **overrides: Any
) -> SystemMonitor:
    """The scheduler's look at the system, as the scheduler's role, on the harness clock."""
    ctx = make_scheduler(harness, **overrides).ctx
    return SystemMonitor(database=ctx.database, clock=ctx.clock, settings=ctx.settings, monotonic=monotonic)


async def notices(admin_db: asyncpg.Connection, kind: str) -> list[asyncpg.Record]:
    return list(
        await admin_db.fetch("SELECT * FROM app.notifications WHERE kind = $1 ORDER BY created_at, id", kind)
    )


async def told(admin_db: asyncpg.Connection, kind: str) -> list[uuid.UUID]:
    """Who got a notice of ``kind``, once per notice, sorted."""
    return sorted((row["recipient_user_id"] for row in await notices(admin_db, kind)), key=str)
