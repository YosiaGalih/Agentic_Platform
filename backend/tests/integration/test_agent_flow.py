"""End to end through the real API and an in-process worker (scripted provider): create a task, start a
run, see the plan, approve or reject, execute, and audit the result (Phase 1 exit criteria)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import httpx
import pytest
from app.domains.audit.verify import verify_chain

from tests.conftest import Harness, SeedUser, login
from tests.support.agents import (
    HIGH_RISK,
    RISKY,
    SUBTASK,
    FakeProvider,
    create_task,
    drain,
    high_risk_tool,
    make_worker,
    plan,
    run_detail,
    signed_in,
    start_run,
)


async def _audit_actions(admin_db: asyncpg.Connection, run_id: str) -> list[str]:
    rows = await admin_db.fetch(
        "SELECT action FROM app.audit_logs WHERE run_id = $1 ORDER BY seq", uuid.UUID(run_id)
    )
    return [row["action"] for row in rows]


async def _notifications(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    response = await client.get("/api/v1/notifications")
    assert response.status_code == 200, response.text
    return list(response.json()["items"])


async def _approval(client: httpx.AsyncClient, run_id: str) -> dict[str, Any]:
    detail = await run_detail(client, run_id)
    assert len(detail["approvals"]) == 1, detail["approvals"]
    return dict(detail["approvals"][0])


# ---------------------------------------------------------------------- plan only
async def test_plan_only_run_records_the_plan_and_executes_nothing(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    task = await create_task(stock, business_units["STOCK_VIDEO"], "Rapikan arsip footage")
    response = await start_run(stock, task["id"], mode="PLAN_ONLY")
    assert response.status_code == 202, response.text
    run = response.json()
    assert (run["status"], run["mode"], run["agent_key"], run["can_cancel"]) == (
        "RECEIVED",
        "PLAN_ONLY",
        "orchestrator",
        True,
    )

    assert await drain(make_worker(harness)) == 1
    detail = await run_detail(stock, run["id"])
    assert detail["run"]["status"] == "COMPLETED"
    assert detail["run"]["model_id"] == "scripted-planner-v1"
    assert "bukan Claude" in detail["run"]["plan_summary"]
    assert [(s["tool_name"], s["status"], s["policy_decision"]) for s in detail["steps"]] == [
        ("create_subtask_draft", "PROPOSED", "ALLOW"),
        ("create_subtask_draft", "PROPOSED", "ALLOW"),
    ]
    assert [e["event_type"] for e in detail["events"]] == [
        "run.created",
        "model.call.started",
        "plan.recorded",
        "run.completed",
    ]
    assert {e["trust_level"] for e in detail["events"] if e["event_type"] == "plan.recorded"} == {"UNTRUSTED"}
    assert [(u["status"], u["cost_usd"]) for u in detail["usage"]] == [("SETTLED", "0.00000000")]
    # Nothing ran: no subtask exists.
    tasks = (await stock.get("/api/v1/tasks")).json()["items"]
    assert [t["id"] for t in tasks] == [task["id"]]
    assert await _audit_actions(admin_db, run["id"]) == [
        "agent_run.create",
        "agent.model.call",
        "agent.plan.recorded",
        "agent_run.completed",
    ]


# ---------------------------------------------------------------------- low risk
async def test_low_risk_plan_executes_without_approval(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    task = await create_task(stock, business_units["STOCK_VIDEO"], "Rapikan arsip footage")
    run = (await start_run(stock, task["id"])).json()
    assert await drain(make_worker(harness)) == 2  # PLAN, then EXECUTE

    detail = await run_detail(stock, run["id"])
    assert detail["run"]["status"] == "COMPLETED"
    assert detail["run"]["result_summary"] == (
        "Selesai: 2 langkah berhasil dieksekusi (create_subtask_draft x2)."
    )
    assert detail["approvals"] == []
    assert [s["status"] for s in detail["steps"]] == ["SUCCEEDED", "SUCCEEDED"]
    created = [s["output"]["task_id"] for s in detail["steps"]]
    for task_id in created:
        subtask = (await stock.get(f"/api/v1/tasks/{task_id}")).json()
        assert (subtask["status"], subtask["parent_task_id"]) == ("DRAFT", task["id"])
        assert subtask["business_unit_id"] == task["business_unit_id"]
    parent = (await stock.get(f"/api/v1/tasks/{task['id']}")).json()
    assert (parent["status"], parent["assigned_agent_key"], parent["version"]) == (
        "ASSIGNED",
        "orchestrator",
        2,
    )
    assert {e["trust_level"] for e in detail["events"] if e["event_type"] == "step.succeeded"} == {
        "VERIFIED_TOOL_RESULT"
    }
    actions = await _audit_actions(admin_db, run["id"])
    assert actions.count("agent.tool.executed") == 2
    assert actions[-1] == "agent_run.completed"
    finished = [n for n in await _notifications(stock) if n["kind"] == "RUN_COMPLETED"]
    assert [n["link_path"] for n in finished] == [f"/agents/runs/{run['id']}"]


# ---------------------------------------------------------------------- medium risk
async def test_medium_risk_step_waits_for_approval_then_executes(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    # Stock Video: Client Services and KOPI BUKA TUTUP refuse send_client_message (docs/phase-5/DESIGN.md 10).
    sales_user, sales = await signed_in(harness, seed_user, "sales", ("sales_cs", "STOCK_VIDEO"))
    _, kopi = await signed_in(harness, seed_user, "kopi", ("marketing_operator", "KOPI_RETAIL"))
    task = await create_task(sales, business_units["STOCK_VIDEO"], "Kirim pesan update ke klien")
    run = (await start_run(sales, task["id"])).json()
    worker = make_worker(harness)
    assert await drain(worker) == 1

    detail = await run_detail(sales, run["id"])
    assert detail["run"]["status"] == "WAITING_APPROVAL"
    assert [(s["tool_name"], s["status"]) for s in detail["steps"]] == [
        ("create_subtask_draft", "PENDING"),
        ("create_subtask_draft", "PENDING"),
        ("send_client_message", "PENDING"),
    ]
    approval = await _approval(sales, run["id"])
    assert approval["risk_level"] == "MEDIUM"
    assert (approval["can_decide"], approval["requires_step_up"], approval["self_approval"]) == (
        True,
        False,
        True,
    )
    assert approval["payload"] == detail["steps"][2]["input"]
    assert approval["payload_hash"] == detail["steps"][2]["input_hash"]
    assert await drain(worker) == 0  # nothing executes before the decision

    requested = [n for n in await _notifications(sales) if n["kind"] == "APPROVAL_REQUESTED"]
    assert [n["link_path"] for n in requested] == [f"/approvals/{approval['id']}"]
    assert await _notifications(kopi) == []  # another unit's operator is not an eligible decider
    summary = (await sales.get("/api/v1/notifications/summary")).json()
    assert summary["pending_approvals"] == 1

    url = f"/api/v1/approvals/{approval['id']}/approve"
    mismatch = await sales.post(url, json={"payload_hash": "0" * 64})
    assert (mismatch.status_code, mismatch.json()["code"]) == (409, "PAYLOAD_MISMATCH")
    approved = await sales.post(url, json={"payload_hash": approval["payload_hash"], "reason": "OK"})
    assert approved.status_code == 200, approved.text
    assert (approved.json()["status"], approved.json()["decided_by"]["id"]) == (
        "APPROVED",
        str(sales_user.id),
    )
    again = await sales.post(url, json={"payload_hash": approval["payload_hash"]})
    assert (again.status_code, again.json()["code"]) == (409, "APPROVAL_NOT_PENDING")

    assert (await run_detail(sales, run["id"]))["run"]["status"] == "RUNNING"
    assert await drain(worker) == 1
    detail = await run_detail(sales, run["id"])
    assert detail["run"]["status"] == "COMPLETED"
    message = detail["steps"][2]
    assert message["status"] == "SUCCEEDED"
    assert message["output"]["simulated"] is True
    assert message["output"]["external_reference"].startswith("SIM-MSG-")
    assert detail["approvals"][0]["status"] == "CONSUMED"
    assert "Aksi eksternal hanya disimulasikan" in detail["run"]["result_summary"]

    actions = await _audit_actions(admin_db, run["id"])
    assert actions.index("approval.requested") < actions.index("approval.approve")
    assert actions.count("agent.tool.executed") == 3
    approve_entry = await admin_db.fetchrow(
        "SELECT safe_metadata FROM app.audit_logs WHERE action = 'approval.approve' AND run_id = $1",
        uuid.UUID(run["id"]),
    )
    assert approve_entry["safe_metadata"]["self_approval"] is True
    assert approve_entry["safe_metadata"]["payload_hash"] == approval["payload_hash"]


# ---------------------------------------------------------------------- high risk
async def test_high_risk_step_needs_a_global_approver_with_fresh_mfa(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    high_risk_tool(monkeypatch)
    kopi_user, kopi = await signed_in(harness, seed_user, "kopi", ("marketing_operator", "KOPI_RETAIL"))
    owner = await seed_user("owner", ("owner", None))
    task = await create_task(kopi, business_units["KOPI_RETAIL"], "Posting Instagram promo Natal")
    run = (await start_run(kopi, task["id"])).json()
    worker = make_worker(harness, FakeProvider(plan(SUBTASK, RISKY)))
    await drain(worker)

    approval = await _approval(kopi, run["id"])
    assert (approval["tool_name"], approval["risk_level"]) == (HIGH_RISK, "HIGH")
    assert (approval["can_decide"], approval["requires_step_up"]) == (False, True)
    url = f"/api/v1/approvals/{approval['id']}/approve"
    body = {"payload_hash": approval["payload_hash"]}

    denied = await kopi.post(url, json=body)  # the requester holds no approvals.decide_high
    assert (denied.status_code, denied.json()["code"]) == (403, "PERMISSION_DENIED")
    denial = await admin_db.fetchrow(
        "SELECT reason_code FROM app.audit_logs WHERE action = 'authz.denied' AND actor_user_id = $1",
        kopi_user.id,
    )
    assert denial["reason_code"] == "permission_denied"

    stale = harness.client()
    await login(harness, stale, owner, auth_age_seconds=20 * 60)
    step_up = await stale.post(url, json=body)
    assert (step_up.status_code, step_up.json()["code"]) == (401, "STEP_UP_REQUIRED")

    fresh = harness.client()
    await login(harness, fresh, owner, step_up=True)
    owner_view = (await fresh.get(f"/api/v1/approvals/{approval['id']}")).json()
    assert (owner_view["can_decide"], owner_view["self_approval"]) == (True, False)
    assert (await fresh.post(url, json=body)).status_code == 200
    await drain(worker)
    detail = await run_detail(kopi, run["id"])
    assert detail["run"]["status"] == "COMPLETED"
    assert detail["steps"][-1]["output"]["simulated"] is True
    decided = [n for n in await _notifications(kopi) if n["kind"] == "APPROVAL_DECIDED"]
    assert len(decided) == 1


async def test_self_approval_of_high_risk_is_reserved_to_the_owner(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    high_risk_tool(monkeypatch)
    admin_user, admin = await signed_in(harness, seed_user, "admin", ("administrator", None))
    owner_user, owner = await signed_in(harness, seed_user, "owner", ("owner", None))
    worker = make_worker(harness, FakeProvider(plan(RISKY), plan(RISKY)))

    task = await create_task(admin, business_units["KOPI_RETAIL"], "Posting TikTok peluncuran")
    run = (await start_run(admin, task["id"])).json()
    await drain(worker)
    approval = await _approval(admin, run["id"])
    assert (approval["can_decide"], approval["self_approval"]) == (False, True)
    response = await admin.post(
        f"/api/v1/approvals/{approval['id']}/approve", json={"payload_hash": approval["payload_hash"]}
    )
    assert (response.status_code, response.json()["code"]) == (403, "PERMISSION_DENIED")
    reason = await admin_db.fetchval(
        "SELECT reason_code FROM app.audit_logs WHERE action = 'authz.denied' AND actor_user_id = $1",
        admin_user.id,
    )
    assert reason == "self_approval_forbidden"
    # Rejecting one's own proposal is always allowed.
    rejected = await admin.post(f"/api/v1/approvals/{approval['id']}/reject", json={"reason": "Batal"})
    assert rejected.status_code == 200, rejected.text

    task = await create_task(owner, business_units["KOPI_RETAIL"], "Posting Instagram owner")
    run = (await start_run(owner, task["id"])).json()
    await drain(worker)
    approval = await _approval(owner, run["id"])
    assert approval["can_decide"] is True
    response = await owner.post(
        f"/api/v1/approvals/{approval['id']}/approve", json={"payload_hash": approval["payload_hash"]}
    )
    assert response.status_code == 200, response.text
    metadata = await admin_db.fetchval(
        "SELECT safe_metadata FROM app.audit_logs WHERE action = 'approval.approve' AND actor_user_id = $1",
        owner_user.id,
    )
    assert metadata["self_approval"] is True
    assert metadata["step_up"] is True


# ---------------------------------------------------------------------- reject, expire, cancel
async def test_rejecting_an_approval_rejects_the_run_and_runs_nothing(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    _, sales = await signed_in(harness, seed_user, "sales", ("sales_cs", "STOCK_VIDEO"))
    _, owner = await signed_in(harness, seed_user, "owner", ("owner", None))
    task = await create_task(sales, business_units["STOCK_VIDEO"], "Kirim pesan ke klien")
    run = (await start_run(sales, task["id"])).json()
    worker = make_worker(harness)
    await drain(worker)
    approval = await _approval(sales, run["id"])

    missing_reason = await owner.post(f"/api/v1/approvals/{approval['id']}/reject", json={})
    assert missing_reason.status_code == 400
    response = await owner.post(
        f"/api/v1/approvals/{approval['id']}/reject", json={"reason": "Jangan kirim dulu"}
    )
    assert response.status_code == 200, response.text
    assert await drain(worker) == 0
    detail = await run_detail(sales, run["id"])
    assert detail["run"]["status"] == "REJECTED"
    assert detail["run"]["result_summary"] == "Ditolak oleh Owner: Jangan kirim dulu"
    assert {s["status"] for s in detail["steps"]} == {"CANCELLED"}
    assert [t["id"] for t in (await sales.get("/api/v1/tasks")).json()["items"]] == [task["id"]]
    titles = [n["title"] for n in await _notifications(sales)]
    assert "Rencana agent ditolak: Kirim pesan ke klien" in titles


async def test_an_undecided_approval_expires(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    sales_user, sales = await signed_in(harness, seed_user, "sales", ("sales_cs", "STOCK_VIDEO"))
    task = await create_task(sales, business_units["STOCK_VIDEO"], "Kirim pesan ke klien")
    run = (await start_run(sales, task["id"])).json()
    worker = make_worker(harness)
    await drain(worker)
    approval = await _approval(sales, run["id"])

    harness.clock.advance(timedelta(seconds=harness.settings.agent_approval_ttl_seconds + 1))
    report = await worker.sweeper.sweep()
    assert (report.approvals_expired, report.errors) == (1, [])
    # A day later the old browser session has expired too; sign in again.
    sales = harness.client()
    await login(harness, sales, sales_user, mfa=True)
    detail = await run_detail(sales, run["id"])
    assert (detail["run"]["status"], detail["approvals"][0]["status"]) == ("EXPIRED", "EXPIRED")
    assert {s["status"] for s in detail["steps"]} == {"CANCELLED"}
    late = await sales.post(
        f"/api/v1/approvals/{approval['id']}/approve", json={"payload_hash": approval["payload_hash"]}
    )
    assert (late.status_code, late.json()["code"]) == (409, "APPROVAL_NOT_PENDING")


async def test_cancelling_a_waiting_run_cancels_its_approvals(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    _, sales = await signed_in(harness, seed_user, "sales", ("sales_cs", "STOCK_VIDEO"))
    _, other = await signed_in(harness, seed_user, "sales2", ("sales_cs", "STOCK_VIDEO"))
    task = await create_task(sales, business_units["STOCK_VIDEO"], "Kirim pesan ke klien")
    run = (await start_run(sales, task["id"])).json()
    await drain(make_worker(harness))
    approval = await _approval(sales, run["id"])

    # Only the requester or an agents.manage holder may cancel.
    foreign = await other.post(f"/api/v1/agent-runs/{run['id']}/cancel", json={})
    assert (foreign.status_code, foreign.json()["code"]) == (403, "PERMISSION_DENIED")
    response = await sales.post(f"/api/v1/agent-runs/{run['id']}/cancel", json={"reason": "Salah task"})
    assert response.status_code == 200, response.text
    assert (response.json()["status"], response.json()["can_cancel"]) == ("CANCELLED", False)
    again = await sales.post(f"/api/v1/agent-runs/{run['id']}/cancel", json={})
    assert (again.status_code, again.json()["code"]) == (409, "RUN_FINISHED")
    late = await other.post(
        f"/api/v1/approvals/{approval['id']}/approve", json={"payload_hash": approval["payload_hash"]}
    )
    assert (late.status_code, late.json()["code"]) == (409, "APPROVAL_NOT_PENDING")
    status = await admin_db.fetchval(
        "SELECT status FROM app.approvals WHERE id = $1", uuid.UUID(approval["id"])
    )
    assert status == "CANCELLED"
    jobs = await admin_db.fetch("SELECT status FROM app.agent_jobs WHERE run_id = $1", uuid.UUID(run["id"]))
    assert {j["status"] for j in jobs} == {"DONE"}


async def test_closing_the_task_cancels_its_active_run(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    task = await create_task(stock, business_units["STOCK_VIDEO"], "Rapikan arsip footage")
    run = (await start_run(stock, task["id"])).json()
    current = (await stock.get(f"/api/v1/tasks/{task['id']}")).json()
    response = await stock.patch(
        f"/api/v1/tasks/{task['id']}", json={"expected_version": current["version"], "status": "CANCELLED"}
    )
    assert response.status_code == 200, response.text
    detail = await run_detail(stock, run["id"])
    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("CANCELLED", "TASK_CLOSED")
    assert await drain(make_worker(harness)) == 0  # the PLAN job was retired with the run


# ---------------------------------------------------------------------- feeds and integrity
async def test_activity_feed_and_roster_follow_unit_scope(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    _, kopi = await signed_in(harness, seed_user, "kopi", ("marketing_operator", "KOPI_RETAIL"))
    _, owner = await signed_in(harness, seed_user, "owner", ("owner", None))
    stock_run = (
        await start_run(stock, (await create_task(stock, business_units["STOCK_VIDEO"]))["id"])
    ).json()
    kopi_run = (await start_run(kopi, (await create_task(kopi, business_units["KOPI_RETAIL"]))["id"])).json()

    overview = (await owner.get("/api/v1/office/overview")).json()["agents"]
    roster = overview["roster"][0]
    assert (roster["state"], roster["active_runs"]) == ("BLOCKED", 2)  # work queued, no worker alive
    assert overview["runs_by_status"] == {"RECEIVED": 2}

    worker = make_worker(harness)
    await worker.heartbeat()
    await drain(worker)
    overview = (await owner.get("/api/v1/office/overview")).json()["agents"]
    assert overview["worker"]["alive"] is True
    assert overview["worker"]["provider"] == "scripted"
    assert overview["roster"][0]["state"] == "IDLE"

    stock_feed = (await stock.get("/api/v1/office/activity")).json()["items"]
    assert {i["run_id"] for i in stock_feed} == {stock_run["id"]}
    owner_feed = (await owner.get("/api/v1/office/activity", params={"limit": 3})).json()
    assert len(owner_feed["items"]) == 3
    assert owner_feed["next_cursor"]
    rest = (await owner.get("/api/v1/office/activity", params={"cursor": owner_feed["next_cursor"]})).json()
    seqs = [i["seq"] for i in owner_feed["items"] + rest["items"]]
    assert seqs == sorted(seqs, reverse=True)
    assert len(seqs) == len(set(seqs))
    assert {i["run_id"] for i in owner_feed["items"] + rest["items"]} == {stock_run["id"], kopi_run["id"]}
    bad = await owner.get("/api/v1/office/activity", params={"cursor": "1; DROP TABLE"})
    assert bad.status_code == 400
    foreign = await stock.get(
        "/api/v1/office/activity", params={"business_unit_id": str(business_units["KOPI_RETAIL"])}
    )
    assert foreign.status_code == 403


async def test_audit_chain_verifies_after_agent_activity(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    _, sales = await signed_in(harness, seed_user, "sales", ("sales_cs", "STOCK_VIDEO"))
    task = await create_task(sales, business_units["STOCK_VIDEO"], "Kirim pesan ke klien")
    run = (await start_run(sales, task["id"])).json()
    worker = make_worker(harness)
    await drain(worker)
    approval = await _approval(sales, run["id"])
    await sales.post(
        f"/api/v1/approvals/{approval['id']}/approve", json={"payload_hash": approval["payload_hash"]}
    )
    await drain(worker)
    async with harness.services.database.session() as session:
        result = await verify_chain(session, harness.settings.audit_keyring)
    assert result.ok, result.reason
