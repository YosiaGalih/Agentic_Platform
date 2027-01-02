"""``/api/v1/agent-runs``: idempotent creation, its preconditions, authorization, scoping and cancel."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from typing import Any

import asyncpg
import httpx

from tests.conftest import Harness, HarnessFactory, SeedUser
from tests.support.agents import (
    create_task,
    drain,
    make_worker,
    record_spend,
    run_detail,
    signed_in,
    start_run,
)


async def _denial(admin_db: asyncpg.Connection, user_id: uuid.UUID) -> tuple[str, str]:
    row = await admin_db.fetchrow(
        "SELECT reason_code, safe_metadata->>'attempted_action' AS attempted FROM app.audit_logs "
        "WHERE action = 'authz.denied' AND actor_user_id = $1 ORDER BY seq DESC LIMIT 1",
        user_id,
    )
    assert row is not None, "the denial was not audited"
    return row["reason_code"], row["attempted"]


def _error(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


# ---------------------------------------------------------------------- idempotency
async def test_create_is_idempotent_per_user_and_key(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    _, stock2 = await signed_in(harness, seed_user, "stock2", ("stock_operator", "STOCK_VIDEO"))
    task = await create_task(stock, business_units["STOCK_VIDEO"])
    other_task = await create_task(stock2, business_units["STOCK_VIDEO"], "Tugas lain")

    first = await start_run(stock, task["id"], key="run-key-0001")
    assert first.status_code == 202, first.text
    assert "Idempotent-Replayed" not in first.headers
    replay = await start_run(stock, task["id"], key="run-key-0001")
    assert (replay.status_code, replay.headers.get("Idempotent-Replayed")) == (202, "true")
    assert replay.json()["id"] == first.json()["id"]

    reused = await start_run(stock, task["id"], mode="PLAN_ONLY", key="run-key-0001")
    assert _error(reused) == (409, "IDEMPOTENCY_KEY_REUSED")
    # Keys are scoped to the user: the same key from someone else is a new request.
    theirs = await start_run(stock2, other_task["id"], key="run-key-0001")
    assert theirs.status_code == 202
    assert "Idempotent-Replayed" not in theirs.headers
    assert theirs.json()["id"] != first.json()["id"]

    jobs = await admin_db.fetchval(
        "SELECT count(*) FROM app.agent_jobs WHERE run_id = $1", uuid.UUID(first.json()["id"])
    )
    assert jobs == 1  # the replay enqueued nothing
    created = await admin_db.fetchval(
        "SELECT count(*) FROM app.audit_logs WHERE action = 'agent_run.create' AND run_id = $1",
        uuid.UUID(first.json()["id"]),
    )
    assert created == 1


async def test_concurrent_retries_with_one_key_return_the_same_run(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    for attempt in range(3):
        task = await create_task(stock, business_units["STOCK_VIDEO"], f"Tugas {attempt}")
        key = f"race-key-{attempt:04d}"
        responses = await asyncio.gather(*(start_run(stock, task["id"], key=key) for _ in range(2)))
        assert [r.status_code for r in responses] == [202, 202], [r.text for r in responses]
        assert len({r.json()["id"] for r in responses}) == 1
        replayed = sorted(r.headers.get("Idempotent-Replayed", "false") for r in responses)
        assert replayed == ["false", "true"]


async def test_create_requires_a_well_formed_idempotency_key(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    task = await create_task(stock, business_units["STOCK_VIDEO"])
    body = {"task_id": task["id"], "mode": "PLAN_ONLY"}

    cases = {
        None: "missing",
        "short": "string_too_short",
        "x" * 101: "string_too_long",
        "has a space": "invalid",
        "key;DROP TABLE": "invalid",
    }
    for key, code in cases.items():
        headers = {} if key is None else {"Idempotency-Key": key}
        response = await stock.post("/api/v1/agent-runs", json=body, headers=headers)
        assert _error(response) == (400, "VALIDATION_FAILED"), key
        assert response.json()["field_errors"] == [{"field": "Idempotency-Key", "code": code}], key


async def test_create_rejects_unknown_agents_modes_and_fields(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    task = await create_task(stock, business_units["STOCK_VIDEO"])
    bodies: list[dict[str, Any]] = [
        {"task_id": task["id"], "agent_key": "admin"},
        {"task_id": task["id"], "mode": "EXECUTE_ANYTHING"},
        {"task_id": task["id"], "status": "COMPLETED"},
        {"task_id": "not-a-uuid"},
        {},
    ]
    for index, body in enumerate(bodies):
        response = await stock.post(
            "/api/v1/agent-runs", json=body, headers={"Idempotency-Key": f"bad-body-{index:04d}"}
        )
        assert _error(response) == (400, "VALIDATION_FAILED"), body


# ---------------------------------------------------------------------- authorization and scope
async def test_read_only_roles_cannot_start_runs(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    task = await create_task(stock, business_units["STOCK_VIDEO"])
    for role in ("viewer_auditor", "finance"):
        user, client = await signed_in(harness, seed_user, role, (role, "STOCK_VIDEO"))
        response = await start_run(client, task["id"])
        assert _error(response) == (403, "PERMISSION_DENIED"), role
        assert await _denial(admin_db, user.id) == ("permission_denied", "agent_run.create")
    assert await admin_db.fetchval("SELECT count(*) FROM app.agent_runs") == 0


async def test_tasks_and_runs_of_other_units_are_not_found(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    _, kopi = await signed_in(harness, seed_user, "kopi", ("marketing_operator", "KOPI_RETAIL"))
    kopi_task = await create_task(kopi, business_units["KOPI_RETAIL"])
    kopi_run = (await start_run(kopi, kopi_task["id"])).json()

    assert _error(await start_run(stock, kopi_task["id"])) == (404, "NOT_FOUND")
    assert _error(await start_run(stock, str(uuid.uuid4()))) == (404, "NOT_FOUND")
    assert _error(await stock.get(f"/api/v1/agent-runs/{kopi_run['id']}")) == (404, "NOT_FOUND")
    cancel = await stock.post(f"/api/v1/agent-runs/{kopi_run['id']}/cancel", json={})
    assert _error(cancel) == (404, "NOT_FOUND")
    assert (await run_detail(kopi, kopi_run["id"]))["run"]["status"] == "RECEIVED"


async def test_list_is_scoped_filtered_and_paginated(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    stock_user, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    _, kopi = await signed_in(harness, seed_user, "kopi", ("marketing_operator", "KOPI_RETAIL"))
    _, owner = await signed_in(harness, seed_user, "owner", ("owner", None))
    stock_runs = []
    for index in range(3):
        task = await create_task(stock, business_units["STOCK_VIDEO"], f"Tugas {index}")
        stock_runs.append((await start_run(stock, task["id"], mode="PLAN_ONLY")).json()["id"])
    kopi_task = await create_task(kopi, business_units["KOPI_RETAIL"])
    kopi_run = (await start_run(kopi, kopi_task["id"])).json()["id"]
    assert await make_worker(harness).run_once()  # one job: the oldest run plans and completes

    listed = (await stock.get("/api/v1/agent-runs")).json()
    assert [r["id"] for r in listed["items"]] == stock_runs[::-1]
    assert listed["next_cursor"] is None
    everything = (await owner.get("/api/v1/agent-runs")).json()["items"]
    assert {r["id"] for r in everything} == {*stock_runs, kopi_run}

    page = (await owner.get("/api/v1/agent-runs", params={"limit": 2})).json()
    rest = (await owner.get("/api/v1/agent-runs", params={"limit": 2, "cursor": page["next_cursor"]})).json()
    assert [r["id"] for r in page["items"] + rest["items"]] == [r["id"] for r in everything]
    assert rest["next_cursor"] is None

    completed = (await owner.get("/api/v1/agent-runs", params={"status": "COMPLETED"})).json()["items"]
    assert [r["id"] for r in completed] == [stock_runs[0]]
    kopi_only = await owner.get(
        "/api/v1/agent-runs", params={"business_unit_id": str(business_units["KOPI_RETAIL"])}
    )
    assert [r["id"] for r in kopi_only.json()["items"]] == [kopi_run]
    by_task = await owner.get("/api/v1/agent-runs", params={"task_id": kopi_task["id"]})
    assert [r["id"] for r in by_task.json()["items"]] == [kopi_run]

    foreign = await stock.get(
        "/api/v1/agent-runs", params={"business_unit_id": str(business_units["KOPI_RETAIL"])}
    )
    assert _error(foreign) == (403, "SCOPE_DENIED")
    assert await _denial(admin_db, stock_user.id) == ("scope_denied", "agent_run.list")
    for params in ({"cursor": "not-a-cursor"}, {"limit": 0}, {"limit": 101}, {"status": "HACKED"}):
        assert (await owner.get("/api/v1/agent-runs", params=params)).status_code == 400, params


# ---------------------------------------------------------------------- preconditions
async def test_nothing_is_asked_of_an_ai_that_is_not_installed(
    make_harness: HarnessFactory,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
) -> None:
    """A server without a key has no worker: the run would wait for ever (ADR-034)."""
    harness = await make_harness(ai_installed=False)
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    assert (await stock.get("/api/v1/me")).json()["ai_installed"] is False  # so no page offers it
    task = await create_task(stock, business_units["STOCK_VIDEO"])
    assert _error(await start_run(stock, task["id"])) == (409, "AI_NOT_INSTALLED")
    assert await admin_db.fetchval("SELECT count(*) FROM app.agent_runs") == 0


async def test_create_conflicts_with_the_current_state(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    assert (await stock.get("/api/v1/me")).json()["ai_installed"] is True
    task = await create_task(stock, business_units["STOCK_VIDEO"])

    await admin_db.execute("UPDATE app.agent_controls SET all_runs_paused = true, reason = 'Audit'")
    assert _error(await start_run(stock, task["id"])) == (409, "AGENTS_PAUSED")
    await admin_db.execute("UPDATE app.agent_controls SET all_runs_paused = false, reason = NULL")

    await admin_db.execute("UPDATE app.agent_definitions SET is_enabled = false WHERE key = 'orchestrator'")
    assert _error(await start_run(stock, task["id"])) == (409, "AGENT_DISABLED")
    await admin_db.execute("UPDATE app.agent_definitions SET is_enabled = true WHERE key = 'orchestrator'")

    first = await start_run(stock, task["id"])
    assert first.status_code == 202
    assert _error(await start_run(stock, task["id"])) == (409, "RUN_ALREADY_ACTIVE")

    closed = await create_task(stock, business_units["STOCK_VIDEO"], "Sudah selesai")
    await admin_db.execute("UPDATE app.tasks SET status = 'COMPLETED' WHERE id = $1", uuid.UUID(closed["id"]))
    assert _error(await start_run(stock, closed["id"])) == (409, "TASK_CLOSED")
    assert await admin_db.fetchval("SELECT count(*) FROM app.agent_runs") == 1


async def test_create_refuses_once_the_daily_budget_is_spent(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    stock_user, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    run = (await start_run(stock, (await create_task(stock, business_units["STOCK_VIDEO"]))["id"])).json()
    await record_spend(
        admin_db,
        run_id=run["id"],
        business_unit_id=business_units["STOCK_VIDEO"],
        user_id=stock_user.id,
        amount=harness.settings.agent_daily_budget_usd,
    )
    another = await create_task(stock, business_units["STOCK_VIDEO"], "Tugas berikutnya")
    assert _error(await start_run(stock, another["id"])) == (409, "BUDGET_EXHAUSTED")


async def test_run_creation_is_rate_limited_per_user(
    make_harness: HarnessFactory, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    harness = await make_harness(agent_runs_per_user_per_hour=2)
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    _, stock2 = await signed_in(harness, seed_user, "stock2", ("stock_operator", "STOCK_VIDEO"))
    tasks = [await create_task(stock, business_units["STOCK_VIDEO"], f"Tugas {i}") for i in range(3)]
    keys = [f"rate-key-{i:04d}" for i in range(3)]
    for task, key in zip(tasks[:2], keys[:2], strict=True):
        assert (await start_run(stock, task["id"], key=key)).status_code == 202

    limited = await start_run(stock, tasks[2]["id"], key=keys[2])
    assert _error(limited) == (429, "RATE_LIMITED")
    assert 0 < int(limited.headers["Retry-After"]) <= 3600
    # A replay is not a new run and is not limited; another user has their own allowance.
    assert (await start_run(stock, tasks[0]["id"], key=keys[0])).headers.get("Idempotent-Replayed") == "true"
    assert (await start_run(stock2, tasks[2]["id"])).status_code == 202


# ---------------------------------------------------------------------- cancel
async def test_cancel_is_for_the_requester_or_an_agent_manager(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    stock_user, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    colleague_user, colleague = await signed_in(
        harness, seed_user, "stock2", ("stock_operator", "STOCK_VIDEO")
    )
    viewer_user, viewer = await signed_in(harness, seed_user, "viewer", ("viewer_auditor", "STOCK_VIDEO"))
    _, admin = await signed_in(harness, seed_user, "admin", ("administrator", None))
    first = (await start_run(stock, (await create_task(stock, business_units["STOCK_VIDEO"]))["id"])).json()
    second = (
        await start_run(stock, (await create_task(stock, business_units["STOCK_VIDEO"], "B"))["id"])
    ).json()

    seen = (await viewer.get(f"/api/v1/agent-runs/{first['id']}")).json()["run"]
    assert (seen["status"], seen["can_cancel"]) == ("RECEIVED", False)
    for user, client in ((colleague_user, colleague), (viewer_user, viewer)):
        response = await client.post(f"/api/v1/agent-runs/{first['id']}/cancel", json={})
        assert _error(response) == (403, "PERMISSION_DENIED")
        assert await _denial(admin_db, user.id) == ("not_requester", "agent_run.cancel")

    mine = await stock.post(f"/api/v1/agent-runs/{first['id']}/cancel", json={"reason": "Tidak perlu"})
    assert mine.status_code == 200
    assert mine.json()["status"] == "CANCELLED"
    managed = await admin.post(f"/api/v1/agent-runs/{second['id']}/cancel", json={})
    assert managed.status_code == 200
    assert managed.json()["status"] == "CANCELLED"
    assert _error(await stock.post(f"/api/v1/agent-runs/{first['id']}/cancel", json={})) == (
        409,
        "RUN_FINISHED",
    )

    bad_reason = await stock.post(f"/api/v1/agent-runs/{first['id']}/cancel", json={"reason": "a\u202eb"})
    assert bad_reason.status_code == 400
    assert await drain(make_worker(harness)) == 0  # both PLAN jobs were retired with their runs
    events = (await run_detail(stock, first["id"]))["events"]
    cancelled = [
        (e["actor_type"], e["trust_level"], e["payload"])
        for e in events
        if e["event_type"] == "run.cancelled"
    ]
    assert cancelled == [("USER", "USER", {"failure_code": None, "result_summary": None})]
    row = await admin_db.fetchrow(
        "SELECT cancel_reason, cancelled_by FROM app.agent_runs WHERE id = $1", uuid.UUID(first["id"])
    )
    assert (row["cancel_reason"], row["cancelled_by"]) == ("Tidak perlu", stock_user.id)
    # Cancelling one's own run notifies nobody; a manager cancelling it tells the requester.
    notices = (await stock.get("/api/v1/notifications")).json()["items"]
    assert [n["link_path"] for n in notices] == [f"/agents/runs/{second['id']}"]


async def test_run_budget_and_cost_fields_are_exact_decimal_strings(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    run = (await start_run(stock, (await create_task(stock, business_units["STOCK_VIDEO"]))["id"])).json()
    assert run["cost_usd"] == "0.00000000"
    assert Decimal(run["cost_usd"]) == 0
