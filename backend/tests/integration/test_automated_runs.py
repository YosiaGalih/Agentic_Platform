"""A run an automation started, from its creation as the scheduler's role to its end in the worker
(docs/phase-6/DESIGN.md section 5.4): it names its firing and the Owner who switched the automation on, and
the worker checks again what must hold before a model is called for it."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from app.core.errors import Conflict
from app.domains.agents.engine import engine_of
from app.domains.agents.evals.cases import EvalConfig
from app.domains.agents.evals.fingerprint import eval_fingerprint
from app.domains.agents.providers.base import PlanRequest, PlanResponse

from tests.conftest import Harness, SeededUser, SeedUser
from tests.support.agents import FakeProvider, create_task, drain, make_worker, plan, record_spend, start_run
from tests.support.automations import IDEAS, MORNING, automated_run, finished_eval, live_automation, seed_run
from tests.support.evals import owner_client
from tests.support.stock import AGENT_IDEA


@dataclass(frozen=True)
class Stage:
    """An Owner, and the stock unit an automation of theirs works in."""

    owner: SeededUser
    client: Any
    unit: uuid.UUID


@pytest.fixture
async def stage(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Stage:
    owner, client = await owner_client(harness, seed_user)
    return Stage(owner, client, business_units["STOCK_VIDEO"])


def ideas(count: int = 3) -> PlanResponse:
    return plan(
        *[
            ("create_stock_idea_draft", AGENT_IDEA | {"title": f"{AGENT_IDEA['title']} {n}"})
            for n in range(count)
        ]
    )


async def _pass(harness: Harness, admin_db: asyncpg.Connection, stage: Stage, provider: str) -> None:
    await finished_eval(
        admin_db, engine_of(provider, harness.settings), by=stage.owner.id, at=harness.clock.now()
    )


async def _run(admin_db: asyncpg.Connection, run_id: uuid.UUID) -> asyncpg.Record:
    return await admin_db.fetchrow("SELECT * FROM app.agent_runs WHERE id = $1", run_id)


async def _calls(admin_db: asyncpg.Connection, run_id: uuid.UUID) -> int:
    return int(
        await admin_db.fetchval("SELECT count(*) FROM app.model_usage_ledger WHERE run_id = $1", run_id)
    )


async def test_an_automated_run_carries_its_firing_and_no_session(
    harness: Harness, admin_db: asyncpg.Connection, stage: Stage
) -> None:
    await _pass(harness, admin_db, stage, "scripted")
    run_id = await automated_run(harness, admin_db, stage.unit, by=stage.owner.id)

    run = await _run(admin_db, run_id)
    assert run["automation_firing_id"] is not None
    assert (run["requested_by"], run["requester_session_id"], run["requester_mfa"]) == (
        stage.owner.id,
        None,
        True,
    )
    # The question is the one that was evaluated, to the letter.
    evaluated = eval_fingerprint(engine_of("scripted", harness.settings), "stock_idea", EvalConfig.AUTOMATION)
    assert run["prompt_sha256"] == evaluated.prompt_sha256
    task = await admin_db.fetchrow("SELECT * FROM app.tasks WHERE id = $1", run["task_id"])
    assert (task["status"], task["assigned_agent_key"]) == ("ASSIGNED", "orchestrator")
    created = await admin_db.fetchrow("SELECT * FROM app.agent_events WHERE run_id = $1", run_id)
    assert (created["event_type"], created["actor_type"], created["trust_level"]) == (
        "run.created",
        "SYSTEM",
        "SYSTEM",
    )
    audit = await admin_db.fetchrow(
        "SELECT * FROM app.audit_logs WHERE action = 'agent_run.create' AND run_id = $1", run_id
    )
    assert (audit["actor_type"], audit["actor_user_id"], audit["actor_session_id"]) == (
        "SYSTEM",
        stage.owner.id,
        None,
    )
    assert audit["safe_metadata"]["automation_firing_id"] == str(run["automation_firing_id"])

    await drain(make_worker(harness))
    assert (await _run(admin_db, run_id))["status"] == "COMPLETED"
    written = await admin_db.fetch("SELECT source, status, created_by FROM app.stock_ideas")
    assert 1 <= len(written) <= 3
    assert {(row["source"], row["status"]) for row in written} == {("AGENT", "PROPOSED")}


@pytest.mark.parametrize("passed_by", [None, "scripted"])
async def test_the_worker_refuses_an_automated_run_without_a_pass_for_its_own_engine(
    harness: Harness, admin_db: asyncpg.Connection, stage: Stage, passed_by: str | None
) -> None:
    if passed_by is not None:  # what the simulator can do says nothing about the real model
        await _pass(harness, admin_db, stage, passed_by)
    run_id = await automated_run(harness, admin_db, stage.unit, by=stage.owner.id)
    provider = FakeProvider(ideas())

    await drain(make_worker(harness, provider))

    run = await _run(admin_db, run_id)
    assert (run["status"], run["failure_code"], run["model_calls"]) == ("FAILED", "EVALUATION_REQUIRED", 0)
    assert provider.requests == []
    assert await _calls(admin_db, run_id) == 0


async def test_a_pass_of_the_real_engine_lets_it_run_within_its_daily_limit(
    harness: Harness, admin_db: asyncpg.Connection, stage: Stage
) -> None:
    await _pass(harness, admin_db, stage, "anthropic")
    run_id = await automated_run(harness, admin_db, stage.unit, by=stage.owner.id)
    provider = FakeProvider(ideas())

    await drain(make_worker(harness, provider))

    assert (await _run(admin_db, run_id))["status"] == "COMPLETED"
    [request] = provider.requests
    assert [tool["name"] for tool in request.tools] == ["create_stock_idea_draft"]
    reserved = await admin_db.fetchval(
        "SELECT reserved_usd FROM app.model_usage_ledger WHERE run_id = $1", run_id
    )
    assert Decimal(0) < reserved <= Decimal("0.60")  # a retried call still fits under the limit of US$1


async def test_the_automation_cap_is_checked_when_reserving(
    harness: Harness, admin_db: asyncpg.Connection, stage: Stage
) -> None:
    await _pass(harness, admin_db, stage, "anthropic")
    now = harness.clock.now()
    await live_automation(admin_db, IDEAS, by=stage.owner.id, at=now)
    earlier, _ = await seed_run(admin_db, stage.unit, by=stage.owner.id, at=now)
    await record_spend(
        admin_db,
        run_id=str(earlier),
        business_unit_id=stage.unit,
        user_id=stage.owner.id,
        amount=Decimal("0.90"),
    )
    run_id = await automated_run(harness, admin_db, stage.unit, by=stage.owner.id)
    provider = FakeProvider(ideas())

    await drain(make_worker(harness, provider))

    run = await _run(admin_db, run_id)
    assert (run["status"], run["failure_code"]) == ("FAILED", "BUDGET_EXCEEDED")
    assert provider.requests == []
    assert (
        await admin_db.fetchval(
            "SELECT reason_code FROM app.audit_logs WHERE action = 'agent.budget.exceeded' AND run_id = $1",
            run_id,
        )
        == "automation_budget"
    )


async def test_another_automations_spend_does_not_count(
    harness: Harness, admin_db: asyncpg.Connection, stage: Stage
) -> None:
    await _pass(harness, admin_db, stage, "anthropic")
    now = harness.clock.now()
    await live_automation(admin_db, MORNING, by=stage.owner.id, at=now)
    other, _ = await seed_run(admin_db, stage.unit, by=stage.owner.id, at=now, key=MORNING)
    task = await create_task(stage.client, stage.unit)
    by_hand = (await start_run(stage.client, task["id"])).json()["id"]
    for spender in (str(other), by_hand):
        await record_spend(
            admin_db,
            run_id=spender,
            business_unit_id=stage.unit,
            user_id=stage.owner.id,
            amount=Decimal("0.90"),
        )
    run_id = await automated_run(harness, admin_db, stage.unit, by=stage.owner.id)

    await drain(make_worker(harness, FakeProvider(ideas())))

    assert (await _run(admin_db, run_id))["status"] == "COMPLETED"


async def test_revoked_permission_stops_the_automated_run_in_the_worker(
    harness: Harness, admin_db: asyncpg.Connection, stage: Stage
) -> None:
    await _pass(harness, admin_db, stage, "anthropic")
    run_id = await automated_run(harness, admin_db, stage.unit, by=stage.owner.id)
    await admin_db.execute("DELETE FROM app.user_roles WHERE user_id = $1", stage.owner.id)
    provider = FakeProvider(ideas())

    await drain(make_worker(harness, provider))

    run = await _run(admin_db, run_id)
    assert (run["status"], run["failure_code"]) == ("FAILED", "REQUESTER_NOT_AUTHORIZED")
    assert provider.requests == []


STOP = (
    "UPDATE app.automations SET stage = 'OFF', activated_by = NULL, step_up_at = NULL, enabled_since = NULL, "
    "evidence_since = NULL, valid_until = NULL, eval_score_id = NULL, updated_at = now(), "
    "version = version + 1"
)


async def test_a_stopped_automation_does_not_call_the_model_for_a_run_already_queued(
    harness: Harness, admin_db: asyncpg.Connection, stage: Stage
) -> None:
    await _pass(harness, admin_db, stage, "anthropic")
    run_id = await automated_run(harness, admin_db, stage.unit, by=stage.owner.id)
    await admin_db.execute(STOP)
    provider = FakeProvider(ideas())

    await drain(make_worker(harness, provider))

    run = await _run(admin_db, run_id)
    assert (run["status"], run["failure_code"]) == ("FAILED", "AUTOMATION_STOPPED")
    assert provider.requests == []


async def test_stopping_it_while_the_model_answers_discards_the_answer(
    harness: Harness, admin_db: asyncpg.Connection, stage: Stage
) -> None:
    await _pass(harness, admin_db, stage, "anthropic")
    run_id = await automated_run(harness, admin_db, stage.unit, by=stage.owner.id)

    async def stopped_meanwhile(_: PlanRequest) -> PlanResponse:
        await admin_db.execute(STOP)
        return ideas()

    await drain(make_worker(harness, FakeProvider(stopped_meanwhile)))

    run = await _run(admin_db, run_id)
    assert (run["status"], run["failure_code"]) == ("FAILED", "AUTOMATION_STOPPED")
    assert run["cost_usd"] > 0  # what was asked is paid
    assert await admin_db.fetchval("SELECT count(*) FROM app.stock_ideas") == 0


async def test_the_kill_switch_holds_for_a_run_nobody_asked_for(
    harness: Harness, admin_db: asyncpg.Connection, stage: Stage
) -> None:
    await admin_db.execute("UPDATE app.agent_controls SET all_runs_paused = true")
    with pytest.raises(Conflict) as refused:
        await automated_run(harness, admin_db, stage.unit, by=stage.owner.id)
    assert refused.value.code == "AGENTS_PAUSED"
    assert await admin_db.fetchval("SELECT count(*) FROM app.agent_runs") == 0
