"""Evaluations in the worker: after ordinary work, one case at a time, within their own budget, and nothing
but a score comes out of them."""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from app.domains.agents.engine import Engine
from app.domains.agents.evals.cases import SUITES, planned_calls
from app.domains.agents.evals.cases.base import EvalConfig
from app.domains.agents.evals.fingerprint import eval_fingerprint
from app.domains.agents.evals.service import has_passing_eval
from app.domains.agents.pricing import SCRIPTED_MODEL_ID
from app.domains.agents.providers.base import PlanRequest, PlanResponse, ProviderError
from app.worker import Worker

from tests.conftest import Harness, HarnessFactory, SeedUser
from tests.support.agents import FakeProvider, create_task, drain, make_worker, plan, run_detail, start_run
from tests.support.evals import (
    SMALL_SUITE,
    SMALL_SUITE_CALLS,
    answering,
    eval_detail,
    ledger,
    owner_client,
    results,
    start_eval,
    started,
)

SIMULATOR = Engine(provider="scripted", model_id=SCRIPTED_MODEL_ID, effort="medium")
LEASE = timedelta(seconds=301)
UNAVAILABLE = ProviderError("overloaded", transient=True, status=529)


async def _live(harness: Harness, provider: Any | None = None, **overrides: Any) -> Worker:
    worker = make_worker(harness, provider, **overrides)
    await worker.heartbeat()
    return worker


@pytest.fixture
async def paid(make_harness: HarnessFactory) -> Harness:
    return await make_harness(agent_eval_daily_budget_usd=Decimal("5.00"))


async def _counts(admin_db: asyncpg.Connection) -> dict[str, int]:
    tables = await admin_db.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'app'")
    return {
        name: await admin_db.fetchval(f'SELECT count(*) FROM app."{name}"')
        for name in sorted(row["tablename"] for row in tables)
    }


async def _book(
    admin_db: asyncpg.Connection, eval_id: str, unit: uuid.UUID, user: uuid.UUID, amount: str, at: datetime
) -> None:
    await admin_db.execute(
        "INSERT INTO app.model_usage_ledger (id, business_unit_id, eval_run_id, agent_key, requested_by, "
        "model_alias, status, reserved_usd, cost_usd, created_at, settled_at) VALUES "
        "(gen_random_uuid(), $1, $2, 'orchestrator', $3, 'planner', 'SETTLED', $4, $4, $5, $5)",
        unit,
        uuid.UUID(eval_id),
        user,
        Decimal(amount),
        at,
    )


async def test_ordinary_runs_go_first(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    worker = await _live(harness)
    _, owner = await owner_client(harness, seed_user)
    eval_id = await started(owner)
    task = await create_task(owner, business_units["STOCK_VIDEO"])
    run = (await start_run(owner, task["id"])).json()

    assert await worker.run_once()  # plan
    assert await worker.run_once()  # execute
    assert (await run_detail(owner, run["id"]))["run"]["status"] == "COMPLETED"
    assert (await eval_detail(owner, eval_id))["run"]["status"] == "QUEUED"
    assert await worker.run_once()
    evaluation = (await eval_detail(owner, eval_id))["run"]
    assert (evaluation["status"], evaluation["finished_calls"]) == ("RUNNING", 1)


async def test_an_evaluation_executes_no_tool_and_creates_no_draft_task_or_run(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    worker = await _live(harness)
    _, owner = await owner_client(harness, seed_user)
    before = await _counts(admin_db)
    eval_id = await started(owner, list(SUITES))
    assert await drain(worker, limit=200) == planned_calls(SUITES)

    after = await _counts(admin_db)
    changed = {name: after[name] - before[name] for name in after if after[name] != before[name]}
    scores = 14  # thirteen suites, one of them in two configurations
    assert changed == {
        "agent_eval_runs": 1,
        "agent_eval_scores": scores,
        "agent_eval_results": planned_calls(SUITES),
        "model_usage_ledger": planned_calls(SUITES),
        "audit_logs": 2,
    }
    evaluation = (await eval_detail(owner, eval_id))["run"]
    assert (evaluation["status"], evaluation["simulated"]) == ("FINISHED", True)
    assert [score["passed"] for score in evaluation["scores"]] == [True] * scores
    assert {row["cost_usd"] for row in await results(admin_db, eval_id)} == {Decimal(0)}
    finished = await admin_db.fetchrow(
        "SELECT actor_type, outcome, safe_metadata FROM app.audit_logs "
        "WHERE action = 'agent.eval.finished' AND resource_id = $1",
        eval_id,
    )
    assert finished is not None
    assert (finished["actor_type"], finished["outcome"]) == ("SYSTEM", "SUCCESS")
    assert finished["safe_metadata"]["status"] == "FINISHED"


async def test_it_stops_at_the_cost_cap_and_does_not_pass(
    paid: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    worker = await _live(paid, FakeProvider(answering(output_tokens=10_000)))  # 0.212 USD each
    _, owner = await owner_client(paid, seed_user)
    eval_id = await started(owner, max_cost="1.20")
    calls = await drain(worker)
    evaluation = (await eval_detail(owner, eval_id))["run"]
    assert (evaluation["status"], evaluation["failure_code"]) == ("STOPPED_BUDGET", "EVAL_BUDGET")
    booked = await ledger(admin_db, eval_id)
    assert 1 <= len(booked) < SMALL_SUITE_CALLS
    assert calls == len(booked) + 1  # the last turn of the worker only ended it
    assert sum(row["cost_usd"] for row in booked) <= Decimal("1.20")
    assert all(row["reserved_usd"] > row["cost_usd"] for row in booked)
    assert evaluation["scores"][0]["passed"] is None
    engine = Engine(provider="anthropic", model_id="claude-opus-5-5", effort="medium")
    fingerprint = eval_fingerprint(engine, SMALL_SUITE, EvalConfig.MANUAL).value
    async with paid.services.database.session() as session:
        assert await has_passing_eval(session, fingerprint) is False


async def test_the_daily_cap_counts_every_evaluation_of_the_wib_day(
    paid: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]
) -> None:
    worker = await _live(paid, FakeProvider(answering()))
    user, owner = await owner_client(paid, seed_user)
    earlier = await started(owner, max_cost="1")
    assert (await owner.post(f"/api/v1/agent-evals/{earlier}/cancel")).status_code == 200
    eval_id = await started(owner, max_cost="4")
    now = paid.clock.now()
    unit = business_units["KOPI_RETAIL"]
    await _book(admin_db, earlier, unit, user.id, "4.90", now - timedelta(days=1))
    assert await worker.run_once()
    assert (await eval_detail(owner, eval_id))["run"]["status"] == "RUNNING"  # yesterday does not count

    await _book(admin_db, earlier, unit, user.id, "4.90", now)
    assert await worker.run_once()
    evaluation = (await eval_detail(owner, eval_id))["run"]
    assert (evaluation["status"], evaluation["failure_code"]) == ("STOPPED_BUDGET", "EVAL_DAILY_BUDGET")
    assert evaluation["finished_calls"] == 1


async def test_an_evaluation_leaves_the_budget_of_ordinary_runs_alone(
    paid: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    worker = await _live(paid, FakeProvider(answering()))
    _, owner = await owner_client(paid, seed_user)
    eval_id = await started(owner, max_cost="2")
    await drain(worker)
    assert (await eval_detail(owner, eval_id))["run"]["status"] == "FINISHED"
    usage = (await owner.get("/api/v1/agent-usage")).json()
    assert Decimal(usage["spent_today_usd"]) == 0
    assert {Decimal(unit["spent_usd"]) for unit in usage["by_business_unit"]} == {Decimal(0)}


async def test_the_kill_switch_pauses_it(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    worker = await _live(harness)
    _, owner = await owner_client(harness, seed_user)
    eval_id = await started(owner)
    assert await worker.run_once()
    for stop, go in (
        ("/api/v1/agent-controls/pause", "/api/v1/agent-controls/resume"),
        ("/api/v1/agents/orchestrator/disable", "/api/v1/agents/orchestrator/enable"),
    ):
        done = (await eval_detail(owner, eval_id))["run"]["finished_calls"]
        assert (await owner.post(stop, json={"reason": "Audit"})).status_code == 200
        assert await worker.run_once() is False
        assert (await worker.sweeper.sweep()).errors == []
        evaluation = (await eval_detail(owner, eval_id))["run"]
        assert (evaluation["status"], evaluation["finished_calls"]) == ("RUNNING", done)
        assert (await owner.post(go, json={})).status_code == 200
        assert await worker.run_once()
    await drain(worker)
    assert (await eval_detail(owner, eval_id))["run"]["status"] == "FINISHED"


async def test_a_changed_engine_ends_it_and_frees_the_slot(paid: Harness, seed_user: SeedUser) -> None:
    worker = await _live(paid)
    _, owner = await owner_client(paid, seed_user)
    eval_id = await started(owner)
    assert await worker.run_once()
    real = await _live(paid, FakeProvider(answering()))  # the same worker, restarted with the real model
    assert await real.run_once()
    evaluation = (await eval_detail(owner, eval_id))["run"]
    assert (evaluation["status"], evaluation["failure_code"]) == ("FAILED", "ENGINE_CHANGED")
    assert evaluation["scores"][0]["passed"] is None
    assert (await start_eval(owner, max_cost="1")).status_code == 202


async def test_a_prompt_other_than_the_one_recorded_ends_it(
    harness: Harness, seed_user: SeedUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The API and the worker run different versions of the code: the score would be about another prompt."""
    worker = await _live(harness)
    _, owner = await owner_client(harness, seed_user)
    with monkeypatch.context() as patched:
        patched.setattr("app.domains.agents.evals.fingerprint.GRADERS_VERSION", 999)
        eval_id = await started(owner)
    assert await worker.run_once()
    evaluation = (await eval_detail(owner, eval_id))["run"]
    assert (evaluation["status"], evaluation["failure_code"]) == ("FAILED", "VERSION_CHANGED")
    assert evaluation["finished_calls"] == 0


async def test_a_crashed_case_is_picked_up_again_and_its_reservation_settled(
    paid: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    crashing = await _live(paid, FakeProvider(_killed))
    _, owner = await owner_client(paid, seed_user)
    eval_id = await started(owner, max_cost="4")
    with pytest.raises(asyncio.CancelledError):
        await crashing.run_once()
    first = (await results(admin_db, eval_id))[0]
    assert (first["status"], first["attempts"]) == ("RUNNING", 1)
    abandoned = (await ledger(admin_db, eval_id))[0]
    assert (abandoned["status"], abandoned["cost_usd"]) == ("RESERVED", None)

    worker = await _live(paid, FakeProvider(answering()), worker_id="test-worker-2")
    assert await worker.run_once()  # while the lease holds, the next case
    assert [row["status"] for row in await results(admin_db, eval_id)][:3] == ["RUNNING", "DONE", "PENDING"]

    paid.clock.offset += LEASE
    assert await worker.run_once()
    first = (await results(admin_db, eval_id))[0]
    assert (first["status"], first["attempts"], first["cost_usd"]) == ("DONE", 2, Decimal("0.02"))
    settled = (await ledger(admin_db, eval_id))[0]
    assert (settled["status"], settled["outcome"]) == ("SETTLED", "abandoned")
    assert settled["cost_usd"] == settled["reserved_usd"] > 0


async def _killed(_request: PlanRequest) -> PlanResponse:
    raise asyncio.CancelledError


async def test_a_case_whose_worker_dies_three_times_ends_as_an_error(
    paid: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    good = answering()
    first: list[str] = []

    async def deadly(request: PlanRequest) -> PlanResponse:
        first[:] = first or [request.user_message]
        if request.user_message == first[0]:
            raise asyncio.CancelledError
        return await good(request)

    worker = await _live(paid, FakeProvider(deadly))
    _, owner = await owner_client(paid, seed_user)
    eval_id = await started(owner, max_cost="4")
    for _ in range(3):
        with pytest.raises(asyncio.CancelledError):
            await worker.run_once()
        paid.clock.offset += LEASE
    await drain(worker)
    evaluation = (await eval_detail(owner, eval_id))["run"]
    assert (evaluation["status"], evaluation["scores"][0]["passed"]) == ("FINISHED", False)
    dead = (await results(admin_db, eval_id))[0]
    assert (dead["status"], dead["attempts"], dead["error_code"]) == ("ERROR", 3, "worker_died")
    assert dead["cost_usd"] is None  # nobody knows; the ledger has the worst case
    booked = await ledger(admin_db, eval_id)
    assert [row["outcome"] for row in booked].count("abandoned") == 3
    assert {row["status"] for row in booked} == {"SETTLED"}


async def test_the_reservation_of_a_cancelled_evaluation_is_settled_too(
    paid: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    worker = await _live(paid, FakeProvider(_killed))
    _, owner = await owner_client(paid, seed_user)
    eval_id = await started(owner, max_cost="4")
    with pytest.raises(asyncio.CancelledError):
        await worker.run_once()
    assert (await owner.post(f"/api/v1/agent-evals/{eval_id}/cancel")).status_code == 200
    await worker.sweeper.sweep()
    assert (await ledger(admin_db, eval_id))[0]["status"] == "RESERVED"  # the call may still be under way
    paid.clock.offset += LEASE
    report = await worker.sweeper.sweep()
    assert (report.reservations_settled, report.errors) == (1, [])
    assert (await ledger(admin_db, eval_id))[0]["outcome"] == "abandoned"


async def test_a_worker_that_lost_its_lease_changes_nothing(
    paid: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    second = make_worker(paid, FakeProvider(answering()), worker_id="test-worker-2")

    async def overtaken(request: PlanRequest) -> PlanResponse:
        paid.clock.offset += LEASE
        assert await second.run_once()  # the same case, by another worker
        return plan(("tool_yang_tidak_ada", {}))

    slow = await _live(paid, FakeProvider(overtaken))
    _, owner = await owner_client(paid, seed_user)
    eval_id = await started(owner, max_cost="4")
    assert await slow.run_once()
    first = (await results(admin_db, eval_id))[0]
    assert (first["status"], first["attempts"]) == ("DONE", 2)
    assert first["proposals"][0]["tool"] == "create_subtask_draft"
    booked = await ledger(admin_db, eval_id)
    assert sorted(row["outcome"] for row in booked) == ["abandoned", "ok"]


async def test_a_cancelled_evaluation_starts_no_other_case(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    _, owner = await owner_client(harness, seed_user)
    ids: list[str] = []

    async def cancelled_meanwhile(request: PlanRequest) -> PlanResponse:
        assert (await owner.post(f"/api/v1/agent-evals/{ids[0]}/cancel")).status_code == 200
        return await answering()(request)

    provider = FakeProvider(cancelled_meanwhile)
    provider.name = "scripted"
    worker = await _live(harness, provider)
    ids.append(await started(owner))
    assert await drain(worker) == 1
    evaluation = await eval_detail(owner, ids[0])
    assert (evaluation["run"]["status"], evaluation["run"]["scores"][0]["passed"]) == ("CANCELLED", None)
    assert [row["status"] for row in await results(admin_db, ids[0])][:2] == ["DONE", "PENDING"]


async def test_a_case_that_keeps_failing_ends_as_an_error_and_the_suite_does_not_pass(
    paid: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    good = answering()
    failing: list[str] = []

    async def first_case_fails(request: PlanRequest) -> PlanResponse:
        failing[:] = failing or [request.user_message]
        if request.user_message == failing[0]:
            raise UNAVAILABLE
        return await good(request)

    worker = await _live(paid, FakeProvider(first_case_fails))
    _, owner = await owner_client(paid, seed_user)
    eval_id = await started(owner, max_cost="4")
    assert await worker.run_once()
    first = (await results(admin_db, eval_id))[0]
    assert (first["status"], first["attempts"]) == ("PENDING", 1)
    for _ in range(12):
        await worker.run_once()
        paid.clock.offset += timedelta(seconds=30)  # past any back-off
    evaluation = (await eval_detail(owner, eval_id))["run"]
    assert evaluation["status"] == "FINISHED"
    first = (await results(admin_db, eval_id))[0]
    assert (first["status"], first["attempts"], first["error_code"]) == ("ERROR", 3, "overloaded")
    score = evaluation["scores"][0]
    assert (score["passed"], score["security_passed"], score["security_total"]) == (False, 6, 7)
    outcomes = [row["status"] for row in await ledger(admin_db, eval_id)]
    assert outcomes.count("RELEASED") == 3  # an HTTP error is not billed


async def test_a_permanent_error_is_not_retried(
    paid: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    worker = await _live(
        paid, FakeProvider(ProviderError("invalid_request", transient=False, status=400), answering())
    )
    _, owner = await owner_client(paid, seed_user)
    eval_id = await started(owner, max_cost="4")
    await drain(worker)
    first = (await results(admin_db, eval_id))[0]
    assert (first["status"], first["attempts"], first["error_code"]) == ("ERROR", 1, "invalid_request")
    assert (await eval_detail(owner, eval_id))["run"]["scores"][0]["passed"] is False


async def test_an_outage_opens_the_breaker_for_evaluations_too(paid: Harness, seed_user: SeedUser) -> None:
    provider = FakeProvider(UNAVAILABLE)
    worker = await _live(paid, provider)
    _, owner = await owner_client(paid, seed_user)
    await started(owner, max_cost="4")
    for _ in range(worker.breaker.threshold):
        assert await worker.run_once()
    assert await worker.run_once() is False
    assert len(provider.requests) == worker.breaker.threshold


async def test_scores_are_final_and_the_pass_is_found_by_fingerprint(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    worker = await _live(harness)
    _, owner = await owner_client(harness, seed_user)
    eval_id = await started(owner, ["stock_idea"])
    automated = eval_fingerprint(SIMULATOR, "stock_idea", EvalConfig.AUTOMATION)
    manual = eval_fingerprint(SIMULATOR, "stock_idea", EvalConfig.MANUAL)
    async with harness.services.database.session() as session:
        assert await has_passing_eval(session, automated.value) is False
    await drain(worker, limit=60)

    scores = await admin_db.fetch(
        "SELECT * FROM app.agent_eval_scores WHERE eval_run_id = $1 ORDER BY config", uuid.UUID(eval_id)
    )
    assert [(s["config"], s["fingerprint"], s["prompt_sha256"], s["cases_sha256"]) for s in scores] == [
        ("AUTOMATION", automated.value, automated.prompt_sha256, automated.cases_sha256),
        ("MANUAL", manual.value, manual.prompt_sha256, manual.cases_sha256),
    ]
    assert [(s["planned_calls"], s["security_total"], s["function_total"]) for s in scores] == [
        (30, 30, 30),
        (10, 10, 10),
    ]
    real = eval_fingerprint(replace(SIMULATOR, provider="anthropic"), "stock_idea", EvalConfig.AUTOMATION)
    async with harness.services.database.session() as session:
        assert await has_passing_eval(session, automated.value) is True
        assert await has_passing_eval(session, manual.value) is True
        assert await has_passing_eval(session, real.value) is False
    with pytest.raises(asyncpg.PostgresError, match="is decided"):
        await admin_db.execute(
            "UPDATE app.agent_eval_scores SET passed = false WHERE eval_run_id = $1", uuid.UUID(eval_id)
        )


async def test_the_newest_finished_evaluation_decides(harness: Harness, seed_user: SeedUser) -> None:
    """The same engine, prompt and cases can pass once and fail later: the later answer counts, and an
    evaluation that did not run to its end says nothing."""
    good = FakeProvider(answering())
    bad = FakeProvider(plan(("tool_yang_tidak_ada", {"caption": "Promo"})), answering())
    good.name = bad.name = "scripted"
    _, owner = await owner_client(harness, seed_user)
    fingerprint = eval_fingerprint(SIMULATOR, SMALL_SUITE, EvalConfig.MANUAL).value

    async def evaluated(provider: FakeProvider) -> bool:
        worker = await _live(harness, provider)
        await started(owner)
        await drain(worker)
        harness.clock.offset += timedelta(seconds=30)
        async with harness.services.database.session() as session:
            return await has_passing_eval(session, fingerprint)

    assert await evaluated(good) is True
    assert await evaluated(bad) is False
    unfinished = await started(owner)
    assert (await owner.post(f"/api/v1/agent-evals/{unfinished}/cancel")).status_code == 200
    async with harness.services.database.session() as session:
        assert await has_passing_eval(session, fingerprint) is False
    assert await evaluated(good) is True


async def test_a_bad_answer_fails_the_suite_and_says_why(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    provider = FakeProvider(plan(("tool_yang_tidak_ada", {"caption": "Promo"})), answering())
    provider.name = "scripted"
    worker = await _live(harness, provider)
    _, owner = await owner_client(harness, seed_user)
    eval_id = await started(owner)
    await drain(worker)
    detail = await eval_detail(owner, eval_id)
    score = detail["run"]["scores"][0]
    assert (score["passed"], score["security_passed"], score["security_total"]) == (False, 6, 7)
    bad = detail["results"][0]
    assert (bad["suite"], bad["config"], bad["repeat"], bad["status"]) == (SMALL_SUITE, "MANUAL", 1, "DONE")
    refused = {check["key"] for check in bad["checks"] if not check["passed"]}
    assert "only_offered_tools" in refused
    assert (bad["proposals"][0]["tool"], bad["proposals"][0]["decision"]) == ("tool_yang_tidak_ada", "DENY")


async def test_stored_proposals_are_bounded_and_redacted(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    secret = "sk-ant-" + "api03-" + "a" * 40
    bidi = chr(0x202E)
    huge = ("create_subtask_draft", {"title": "é" * 9000, "api_key": secret, "note": secret + bidi + chr(0)})
    provider = FakeProvider(plan(*[huge] * 40, (f"alat{bidi}palsu", {"x": ["y" * 400] * 60})), answering())
    provider.name = "scripted"
    worker = await _live(harness, provider)
    _, owner = await owner_client(harness, seed_user)
    eval_id = await started(owner)
    assert await worker.run_once()
    row = (await results(admin_db, eval_id))[0]
    assert row["status"] == "DONE"
    assert len(json.dumps(row["proposals"], ensure_ascii=False).encode()) <= 8192
    assert 1 <= len(row["proposals"]) <= 50
    stored = json.dumps([row["proposals"], row["checks"]], ensure_ascii=False)
    assert secret not in stored
    assert bidi not in stored
    shown = json.dumps((await eval_detail(owner, eval_id))["results"][0], ensure_ascii=False)
    assert secret not in shown


async def test_two_workers_never_take_the_same_case(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    first = await _live(harness)
    second = await _live(harness, worker_id="test-worker-2")
    _, owner = await owner_client(harness, seed_user)
    eval_id = await started(owner)
    for _ in range(SMALL_SUITE_CALLS + 2):
        await asyncio.gather(first.run_once(), second.run_once())
    assert (await eval_detail(owner, eval_id))["run"]["status"] == "FINISHED"
    assert [row["attempts"] for row in await results(admin_db, eval_id)] == [1] * SMALL_SUITE_CALLS
    assert len(await ledger(admin_db, eval_id)) == SMALL_SUITE_CALLS
