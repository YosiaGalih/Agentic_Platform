"""Evaluations through the API: who starts one, with what limits, and what it says it will cost."""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
import pytest
from app.domains.agents.evals.cases import SUITES, planned_calls
from app.domains.agents.providers.scripted import ScriptedProvider

from tests.conftest import Harness, HarnessFactory, SeedUser, login
from tests.support.agents import FakeProvider, make_worker, signed_in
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


def _error(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


@pytest.fixture
async def simulated(harness: Harness) -> Harness:
    """A live worker that answers with the simulator."""
    await make_worker(harness).heartbeat()
    return harness


@pytest.fixture
async def real(make_harness: HarnessFactory) -> Harness:
    """A live worker with the real model, and two dollars a day for evaluations."""
    harness = await make_harness(agent_eval_daily_budget_usd=Decimal("2.00"))
    await make_worker(harness, FakeProvider(answering())).heartbeat()
    return harness


async def test_only_the_owner_with_a_fresh_step_up_starts_an_evaluation(
    simulated: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    admin_user, admin = await signed_in(simulated, seed_user, "admin", ("administrator", None))
    assert _error(await start_eval(admin)) == (403, "PERMISSION_DENIED")
    denied = await admin_db.fetchval(
        "SELECT count(*) FROM app.audit_logs WHERE actor_user_id = $1 AND action = 'authz.denied'",
        admin_user.id,
    )
    assert denied == 1

    owner = await seed_user("owner", ("owner", None))
    stale = simulated.client()
    await login(simulated, stale, owner, auth_age_seconds=20 * 60)
    assert _error(await start_eval(stale)) == (401, "STEP_UP_REQUIRED")
    assert await admin_db.fetchval("SELECT count(*) FROM app.agent_eval_runs") == 0

    fresh = simulated.client()
    await login(simulated, fresh, owner, step_up=True)
    response = await start_eval(fresh)
    assert response.status_code == 202, response.text
    body = response.json()
    assert (body["status"], body["provider"], body["simulated"]) == ("QUEUED", "scripted", True)
    assert (body["planned_calls"], body["finished_calls"], body["can_cancel"]) == (SMALL_SUITE_CALLS, 0, True)
    assert body["started_by"]["display_name"] == "Owner"
    entry = await admin_db.fetchrow(
        "SELECT * FROM app.audit_logs WHERE action = 'agent.eval.started' AND resource_id = $1", body["id"]
    )
    assert entry is not None
    assert (entry["actor_user_id"], entry["outcome"]) == (owner.id, "SUCCESS")
    assert entry["safe_metadata"]["suites"] == [SMALL_SUITE]


async def test_who_reads_evaluations(
    simulated: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    _, owner = await owner_client(simulated, seed_user)
    eval_id = await started(owner)
    paths = ("/api/v1/agent-evals", "/api/v1/agent-evals/suites", f"/api/v1/agent-evals/{eval_id}")
    for name, role in (("admin", "administrator"), ("auditor", "viewer_auditor")):
        _, reader = await signed_in(simulated, seed_user, name, (role, None))
        for path in paths:
            assert (await reader.get(path)).status_code == 200, (role, path)
        assert _error(await reader.post(f"/api/v1/agent-evals/{eval_id}/cancel")) == (
            403,
            "PERMISSION_DENIED",
        )
        assert (await eval_detail(reader, eval_id))["run"]["can_cancel"] is False
    for name, grant in (
        ("sales", ("sales_cs", "CLIENT_SERVICES")),
        ("unit-auditor", ("viewer_auditor", "STOCK_VIDEO")),
    ):
        _, outsider = await signed_in(simulated, seed_user, name, grant)
        for path in paths:
            assert _error(await outsider.get(path)) == (403, "PERMISSION_DENIED"), (name, path)
    assert _error(await owner.get(f"/api/v1/agent-evals/{uuid.uuid4()}")) == (404, "NOT_FOUND")


async def test_a_real_model_evaluation_needs_a_daily_budget(
    make_harness: HarnessFactory, seed_user: SeedUser
) -> None:
    harness = await make_harness()
    assert harness.settings.agent_eval_daily_budget_usd == 0  # off until the server's configuration says so
    await make_worker(harness, FakeProvider(answering())).heartbeat()
    _, owner = await owner_client(harness, seed_user)
    assert _error(await start_eval(owner, max_cost="1")) == (409, "EVAL_BUDGET_DISABLED")


async def test_the_cap_cannot_exceed_what_is_left_today(
    real: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    _, owner = await owner_client(real, seed_user)
    assert _error(await start_eval(owner, max_cost="2.01")) == (409, "EVAL_CAP_TOO_HIGH")
    zero = await start_eval(owner, max_cost="0")
    assert _error(zero) == (400, "VALIDATION_FAILED")  # a real model costs something

    eval_id = await started(owner, max_cost="2.00")
    await make_worker(real, FakeProvider(answering())).run_once()
    assert [row["cost_usd"] for row in await ledger(admin_db, eval_id)] == [Decimal("0.02")]
    assert (await owner.post(f"/api/v1/agent-evals/{eval_id}/cancel")).status_code == 200
    assert _error(await start_eval(owner, max_cost="1.99")) == (409, "EVAL_CAP_TOO_HIGH")
    suites = (await owner.get("/api/v1/agent-evals/suites")).json()
    assert Decimal(suites["remaining_today_usd"]) == Decimal("1.98")
    assert (await start_eval(owner, max_cost="1.98")).status_code == 202


async def test_a_cap_that_cannot_pay_for_one_call_is_refused(
    real: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    """Before each call the most it can cost must be free: a smaller cap would end the evaluation unasked."""
    _, owner = await owner_client(real, seed_user)
    suites = (await owner.get("/api/v1/agent-evals/suites")).json()
    small = next(item for item in suites["items"] if item["suite"] == SMALL_SUITE)
    needed = Decimal(small["largest_call_usd"])
    assert Decimal("0.20") < needed < Decimal("0.60")

    short = await start_eval(owner, max_cost=str(needed.quantize(Decimal("0.01")) - Decimal("0.01")))
    assert _error(short) == (400, "VALIDATION_FAILED")
    assert short.json()["field_errors"] == [{"field": "max_cost_usd", "code": "below_one_call"}]
    assert await admin_db.fetchval("SELECT count(*) FROM app.agent_eval_runs") == 0

    eval_id = await started(owner, max_cost="2")
    worker = make_worker(real, FakeProvider(answering()))
    while await worker.run_once():
        pass
    # What the worker reserves is what the page and the refusal go by.
    assert max(row["reserved_usd"] for row in await ledger(admin_db, eval_id)) == needed


async def test_a_second_evaluation_is_refused_while_one_is_open(
    simulated: Harness, seed_user: SeedUser
) -> None:
    _, owner = await owner_client(simulated, seed_user)
    first = await started(owner)
    assert _error(await start_eval(owner)) == (409, "EVAL_ALREADY_RUNNING")
    assert (await owner.post(f"/api/v1/agent-evals/{first}/cancel")).status_code == 200
    assert (await start_eval(owner)).status_code == 202


async def test_starting_without_a_live_worker_is_refused(harness: Harness, seed_user: SeedUser) -> None:
    _, owner = await owner_client(harness, seed_user)
    assert _error(await start_eval(owner)) == (409, "AGENT_WORKER_OFFLINE")
    suites = (await owner.get("/api/v1/agent-evals/suites")).json()
    assert (suites["engine"], len(suites["items"])) == (None, len(SUITES))


async def test_starting_while_agents_are_stopped_is_refused(simulated: Harness, seed_user: SeedUser) -> None:
    _, owner = await owner_client(simulated, seed_user)
    await owner.post("/api/v1/agent-controls/pause", json={"reason": "Audit"})
    assert _error(await start_eval(owner)) == (409, "AGENTS_PAUSED")
    await owner.post("/api/v1/agent-controls/resume", json={})
    await owner.post("/api/v1/agents/orchestrator/disable", json={"reason": "Audit"})
    assert _error(await start_eval(owner)) == (409, "AGENT_DISABLED")


async def test_the_same_key_replays_and_a_different_body_conflicts(
    simulated: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    _, owner = await owner_client(simulated, seed_user)
    first = await start_eval(owner, key="eval-key-0001")
    again = await start_eval(owner, key="eval-key-0001")
    assert (again.status_code, again.json()["id"]) == (202, first.json()["id"])
    assert again.headers["Idempotent-Replayed"] == "true"
    assert "Idempotent-Replayed" not in first.headers
    for suites, cost in ((["umum"], "0"), ([SMALL_SUITE], "1")):
        other = await start_eval(owner, suites, max_cost=cost, key="eval-key-0001")
        assert _error(other) == (409, "IDEMPOTENCY_KEY_REUSED")
    assert await admin_db.fetchval("SELECT count(*) FROM app.agent_eval_runs") == 1
    assert (
        await admin_db.fetchval(
            "SELECT count(*) FROM app.audit_logs WHERE resource_id = $1", first.json()["id"]
        )
        == 1
    )


@pytest.mark.parametrize(
    ("body", "key"),
    [
        ({"suites": [], "max_cost_usd": "0"}, "eval-key-0001"),
        ({"suites": ["tidak_ada"], "max_cost_usd": "0"}, "eval-key-0001"),
        ({"suites": ["subtask", "subtask"], "max_cost_usd": "0"}, "eval-key-0001"),
        ({"suites": ["subtask"], "max_cost_usd": "-1"}, "eval-key-0001"),
        ({"suites": ["subtask"], "max_cost_usd": "100.01"}, "eval-key-0001"),
        ({"suites": ["subtask"], "max_cost_usd": "0", "provider": "scripted"}, "eval-key-0001"),
        ({"suites": ["subtask"], "max_cost_usd": "0"}, "kunci ada spasi"),
    ],
)
async def test_an_invalid_request_is_refused(
    simulated: Harness, seed_user: SeedUser, body: dict[str, object], key: str
) -> None:
    _, owner = await owner_client(simulated, seed_user)
    response = await owner.post("/api/v1/agent-evals", json=body, headers={"Idempotency-Key": key})
    assert _error(response) == (400, "VALIDATION_FAILED")


async def test_an_open_evaluation_can_be_cancelled_without_a_worker(
    simulated: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    user, owner = await owner_client(simulated, seed_user)
    eval_id = await started(owner)
    simulated.clock.offset += timedelta(minutes=5)  # the worker has been silent since
    cancelled = await owner.post(f"/api/v1/agent-evals/{eval_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    body = cancelled.json()
    assert (body["status"], body["can_cancel"], body["finished_at"] is not None) == ("CANCELLED", False, True)
    assert body["cancelled_by"]["id"] == str(user.id)
    assert _error(await owner.post(f"/api/v1/agent-evals/{eval_id}/cancel")) == (409, "EVAL_FINISHED")
    assert _error(await owner.post(f"/api/v1/agent-evals/{uuid.uuid4()}/cancel")) == (404, "NOT_FOUND")
    audited = await admin_db.fetch(
        "SELECT action FROM app.audit_logs WHERE resource_id = $1 ORDER BY seq", eval_id
    )
    assert [row["action"] for row in audited] == ["agent.eval.started", "agent.eval.cancelled"]
    assert await make_worker(simulated).run_once() is False  # nothing is left to do
    assert {row["status"] for row in await results(admin_db, eval_id)} == {"PENDING"}


async def test_the_suites_say_what_they_contain_and_cost(real: Harness, seed_user: SeedUser) -> None:
    _, owner = await owner_client(real, seed_user)
    body = (await owner.get("/api/v1/agent-evals/suites")).json()
    assert body["engine"] == {
        "provider": "anthropic",
        "model_id": "claude-opus-5-5",
        "effort": real.settings.agent_effort,
        "simulated": False,
    }
    assert Decimal(body["daily_budget_usd"]) == Decimal(body["remaining_today_usd"]) == 2
    assert [item["suite"] for item in body["items"]] == list(SUITES)
    idea = next(item for item in body["items"] if item["suite"] == "stock_idea")
    assert idea["configs"] == ["AUTOMATION", "MANUAL"]
    assert (idea["cases"], idea["calls"]) == (len(SUITES["stock_idea"]), planned_calls(["stock_idea"]))
    assert Decimal(idea["estimated_cost_usd"]) == planned_calls(["stock_idea"]) * Decimal("0.05")

    # Once the model has answered, its own average is the estimate.
    await started(owner, max_cost="2")
    worker = make_worker(real, FakeProvider(answering()))
    while await worker.run_once():
        pass
    body = (await owner.get("/api/v1/agent-evals/suites")).json()
    small = next(item for item in body["items"] if item["suite"] == SMALL_SUITE)
    assert Decimal(small["estimated_cost_usd"]) == SMALL_SUITE_CALLS * Decimal("0.02")


async def test_a_simulated_suite_is_estimated_at_nothing(simulated: Harness, seed_user: SeedUser) -> None:
    _, owner = await owner_client(simulated, seed_user)
    body = (await owner.get("/api/v1/agent-evals/suites")).json()
    assert body["engine"]["simulated"] is True
    assert {Decimal(item["estimated_cost_usd"]) for item in body["items"]} == {Decimal(0)}
    assert {Decimal(item["largest_call_usd"]) for item in body["items"]} == {Decimal(0)}


async def test_the_estimate_follows_real_cost_after_five_cases(real: Harness, seed_user: SeedUser) -> None:
    _, owner = await owner_client(real, seed_user)
    eval_id = await started(owner, max_cost="2")
    worker = make_worker(real, FakeProvider(answering()))
    first_guess = SMALL_SUITE_CALLS * Decimal("0.05")
    for finished in range(1, SMALL_SUITE_CALLS):
        assert await worker.run_once()
        run = (await eval_detail(owner, eval_id))["run"]
        assert run["finished_calls"] == finished
        assert Decimal(run["cost_usd"]) == finished * Decimal("0.02")
        expected = first_guess if finished < 5 else SMALL_SUITE_CALLS * Decimal("0.02")
        assert Decimal(run["estimated_cost_usd"]) == expected, finished


async def test_the_list_is_newest_first_and_pages(simulated: Harness, seed_user: SeedUser) -> None:
    _, owner = await owner_client(simulated, seed_user)
    ids = []
    for _ in range(3):
        ids.append(await started(owner))
        assert (await owner.post(f"/api/v1/agent-evals/{ids[-1]}/cancel")).status_code == 200
        simulated.clock.offset += timedelta(seconds=1)
    first = (await owner.get("/api/v1/agent-evals", params={"limit": 2})).json()
    assert [item["id"] for item in first["items"]] == [ids[2], ids[1]]
    assert [score["suite"] for score in first["items"][0]["scores"]] == [SMALL_SUITE]
    rest = (
        await owner.get("/api/v1/agent-evals", params={"limit": 2, "cursor": first["next_cursor"]})
    ).json()
    assert ([item["id"] for item in rest["items"]], rest["next_cursor"]) == ([ids[0]], None)


async def test_a_score_of_another_engine_or_prompt_is_an_old_one(
    simulated: Harness, seed_user: SeedUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, owner = await owner_client(simulated, seed_user)
    eval_id = await started(owner)
    worker = make_worker(simulated, ScriptedProvider())
    while await worker.run_once():
        pass
    score = (await eval_detail(owner, eval_id))["run"]["scores"][0]
    assert (score["passed"], score["is_current"]) == (True, True)
    await make_worker(simulated, agent_effort="high").heartbeat()  # the same worker, configured anew
    assert (await eval_detail(owner, eval_id))["run"]["scores"][0]["is_current"] is False
    await make_worker(simulated).heartbeat()
    monkeypatch.setattr("app.domains.agents.evals.fingerprint.GRADERS_VERSION", 999)
    assert (await eval_detail(owner, eval_id))["run"]["scores"][0]["is_current"] is False


async def test_the_suites_show_the_latest_finished_score_of_each_configuration(
    simulated: Harness, seed_user: SeedUser
) -> None:
    _, owner = await owner_client(simulated, seed_user)

    async def latest() -> dict[str, Any]:
        body = (await owner.get("/api/v1/agent-evals/suites")).json()
        return {item["suite"]: item["latest"] for item in body["items"]}

    assert not any((await latest()).values())
    await started(owner)
    assert (await latest())[SMALL_SUITE] == []  # nothing is known until it ends
    worker = make_worker(simulated, ScriptedProvider())
    while await worker.run_once():
        pass
    second = await started(owner)
    while await worker.run_once():
        pass
    cancelled = await started(owner)
    assert (await owner.post(f"/api/v1/agent-evals/{cancelled}/cancel")).status_code == 200

    [score] = (await latest())[SMALL_SUITE]
    run = (await eval_detail(owner, second))["run"]
    assert (score["eval_id"], score["finished_at"], score["simulated"]) == (second, run["finished_at"], True)
    assert {key: score[key] for key in run["scores"][0]} == run["scores"][0]
    assert (score["config"], score["passed"], score["is_current"]) == ("MANUAL", True, True)
