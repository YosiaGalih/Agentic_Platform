"""Agent registry, kill switch and usage endpoints: who may read, stop and restart agents."""

from __future__ import annotations

import uuid
from decimal import Decimal

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser, login
from tests.support.agents import (
    MESSAGE,
    FakeProvider,
    create_task,
    drain,
    make_worker,
    plan,
    record_spend,
    run_detail,
    signed_in,
    start_run,
)
from tests.support.video import insert_video_spend


def _error(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


async def _actions(admin_db: asyncpg.Connection, user_id: uuid.UUID) -> list[tuple[str, str | None]]:
    rows = await admin_db.fetch(
        "SELECT action, reason_code FROM app.audit_logs WHERE actor_user_id = $1 "
        "AND action NOT LIKE 'auth.%' ORDER BY seq",
        user_id,
    )
    return [(r["action"], r["reason_code"]) for r in rows]


async def test_every_role_can_read_the_registry_and_controls(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    _, viewer = await signed_in(harness, seed_user, "viewer", ("viewer_auditor", "KOPI_RETAIL"))
    agents = (await viewer.get("/api/v1/agents")).json()["items"]
    assert [a["key"] for a in agents] == ["orchestrator"]
    orchestrator = agents[0]
    assert orchestrator["is_enabled"] is True
    assert (orchestrator["max_turns"], orchestrator["max_tool_calls"]) == (3, 8)
    assert {t["name"]: t["risk_level"] for t in orchestrator["tools"]} == {
        "create_subtask_draft": "LOW",
        "draft_content_brief": "LOW",
        "send_client_message": "MEDIUM",
        "draft_creative_brief": "LOW",
        "draft_storyboard": "LOW",
        "create_stock_idea_draft": "LOW",
        "draft_stock_metadata": "LOW",
        "draft_client_intake": "LOW",
        "draft_client_message": "LOW",
        "request_hpp_preview": "LOW",
        "draft_kopi_daily_summary": "LOW",
        "draft_social_post": "LOW",
        "draft_content_ideas": "LOW",
    }
    permissions = {t["name"]: t["permission"] for t in orchestrator["tools"]}
    assert permissions["draft_storyboard"] == "creative.edit + assets.read"
    assert (permissions["request_hpp_preview"], permissions["draft_kopi_daily_summary"]) == (
        "kopi.costs.read",
        "kopi.reports.read",
    )
    assert permissions["draft_creative_brief"] == "creative.edit"
    assert permissions["draft_social_post"] == permissions["draft_content_ideas"] == "marketing.edit"
    assert permissions["create_stock_idea_draft"] == "stock.edit"
    assert permissions["draft_stock_metadata"] == "stock.edit + stock.read"
    assert permissions["draft_client_intake"] == permissions["draft_client_message"] == "clients.edit"
    assert orchestrator["prohibited_actions"]
    single = await viewer.get("/api/v1/agents/orchestrator")
    assert single.json() == orchestrator
    assert _error(await viewer.get("/api/v1/agents/run_sql")) == (404, "NOT_FOUND")
    controls = (await viewer.get("/api/v1/agent-controls")).json()
    assert (controls["all_runs_paused"], controls["reason"]) == (False, None)

    nobody_user = await seed_user("nobody")
    nobody = harness.client()
    await login(harness, nobody, nobody_user)
    assert _error(await nobody.get("/api/v1/agents")) == (403, "PERMISSION_DENIED")
    assert _error(await nobody.get("/api/v1/agent-controls")) == (403, "PERMISSION_DENIED")


async def test_only_agent_managers_can_flip_the_switches(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    operator_user, operator = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    unit_admin_user, unit_admin = await signed_in(
        harness, seed_user, "unitadmin", ("administrator", "STOCK_VIDEO")
    )
    for client in (operator, unit_admin):
        for path in (
            "/api/v1/agent-controls/pause",
            "/api/v1/agent-controls/resume",
            "/api/v1/agents/orchestrator/disable",
            "/api/v1/agents/orchestrator/enable",
        ):
            assert _error(await client.post(path, json={})) == (403, "PERMISSION_DENIED"), path
    assert ("authz.denied", "permission_denied") in await _actions(admin_db, operator_user.id)
    assert ("authz.denied", "permission_denied") in await _actions(admin_db, unit_admin_user.id)
    paused = await admin_db.fetchval("SELECT all_runs_paused FROM app.agent_controls")
    enabled = await admin_db.fetchval("SELECT is_enabled FROM app.agent_definitions")
    assert (paused, enabled) == (False, True)


async def test_stopping_is_immediate_and_restarting_needs_a_fresh_step_up(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    admin_user = await seed_user("admin", ("administrator", None))
    stale = harness.client()
    await login(harness, stale, admin_user, auth_age_seconds=20 * 60)

    paused = await stale.post("/api/v1/agent-controls/pause", json={"reason": "Audit keamanan"})
    assert paused.status_code == 200, paused.text
    assert (paused.json()["all_runs_paused"], paused.json()["reason"]) == (True, "Audit keamanan")
    assert paused.json()["updated_by_name"] == "Admin"
    disabled = await stale.post("/api/v1/agents/orchestrator/disable", json={"reason": "Investigasi"})
    assert (disabled.status_code, disabled.json()["is_enabled"]) == (200, False)

    assert _error(await stale.post("/api/v1/agent-controls/resume", json={})) == (401, "STEP_UP_REQUIRED")
    assert _error(await stale.post("/api/v1/agents/orchestrator/enable", json={})) == (
        401,
        "STEP_UP_REQUIRED",
    )

    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    task = await create_task(stock, business_units["STOCK_VIDEO"])
    assert _error(await start_run(stock, task["id"])) == (409, "AGENTS_PAUSED")

    fresh = harness.client()
    await login(harness, fresh, admin_user, step_up=True)
    resumed = await fresh.post("/api/v1/agent-controls/resume", json={"reason": "Selesai"})
    assert (resumed.json()["all_runs_paused"], resumed.json()["reason"]) == (False, None)
    assert _error(await start_run(stock, task["id"])) == (409, "AGENT_DISABLED")
    enabled = await fresh.post("/api/v1/agents/orchestrator/enable", json={})
    assert (enabled.status_code, enabled.json()["is_enabled"]) == (200, True)
    assert (await start_run(stock, task["id"])).status_code == 202

    rows = await admin_db.fetch(
        "SELECT action, safe_metadata FROM app.audit_logs WHERE actor_user_id = $1 "
        "AND action IN ('agent.kill_switch.set', 'agent.enabled.set') ORDER BY seq",
        admin_user.id,
    )
    assert [
        (r["action"], r["safe_metadata"].get("paused", r["safe_metadata"].get("enabled"))) for r in rows
    ] == [
        ("agent.kill_switch.set", True),
        ("agent.enabled.set", False),
        ("agent.kill_switch.set", False),
        ("agent.enabled.set", True),
    ]
    assert rows[0]["safe_metadata"]["reason"] == "Audit keamanan"


@pytest.mark.parametrize(
    ("stop", "restart", "failure", "audit_action"),
    [
        pytest.param(
            "/api/v1/agent-controls/pause",
            "/api/v1/agent-controls/resume",
            "AGENTS_PAUSED",
            "agent.kill_switch.set",
            id="kill-switch",
        ),
        pytest.param(
            "/api/v1/agents/orchestrator/disable",
            "/api/v1/agents/orchestrator/enable",
            "AGENT_DISABLED",
            "agent.enabled.set",
            id="agent-disabled",
        ),
    ],
)
async def test_stopping_agents_fails_runs_that_wait_for_approval(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
    stop: str,
    restart: str,
    failure: str,
    audit_action: str,
) -> None:
    """A run waiting for approval has no worker checkpoint, so stopping the agents must fail it at once:
    otherwise an action approved before the stop would run after a later restart and one more approval."""
    _, sales = await signed_in(harness, seed_user, "sales", ("sales_cs", "STOCK_VIDEO"))
    owner_user, owner = await signed_in(harness, seed_user, "owner", ("owner", None))
    task = await create_task(sales, business_units["STOCK_VIDEO"], "Kirim dua pesan ke klien")
    run_id = (await start_run(sales, task["id"])).json()["id"]
    worker = make_worker(harness, FakeProvider(plan(MESSAGE, MESSAGE)))
    await drain(worker)
    first, second = (await run_detail(sales, run_id))["approvals"]
    approved = await owner.post(
        f"/api/v1/approvals/{first['id']}/approve", json={"payload_hash": first["payload_hash"]}
    )
    assert approved.status_code == 200, approved.text

    stopped = await owner.post(stop, json={"reason": "Dugaan prompt injection"})
    assert stopped.status_code == 200, stopped.text
    detail = await run_detail(sales, run_id)
    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("FAILED", failure)
    assert [a["status"] for a in detail["approvals"]] == ["APPROVED", "CANCELLED"]
    assert {s["status"] for s in detail["steps"]} == {"CANCELLED"}

    assert (await owner.post(restart, json={})).status_code == 200
    late = await owner.post(
        f"/api/v1/approvals/{second['id']}/approve", json={"payload_hash": second["payload_hash"]}
    )
    assert _error(late) == (409, "APPROVAL_NOT_PENDING")
    assert await drain(worker) == 0
    executed = await admin_db.fetchval(
        "SELECT count(*) FROM app.audit_logs WHERE action = 'agent.tool.executed' AND run_id = $1",
        uuid.UUID(run_id),
    )
    assert executed == 0
    switched = await admin_db.fetchval(
        "SELECT safe_metadata FROM app.audit_logs WHERE action = $1 AND actor_user_id = $2 "
        "ORDER BY seq LIMIT 1",
        audit_action,
        owner_user.id,
    )
    assert switched["runs_stopped"] == 1
    failed = await admin_db.fetchrow(
        "SELECT actor_user_id, reason_code FROM app.audit_logs "
        "WHERE action = 'agent_run.failed' AND run_id = $1",
        uuid.UUID(run_id),
    )
    assert (failed["actor_user_id"], failed["reason_code"]) == (owner_user.id, failure)


async def test_switch_reasons_are_validated(harness: Harness, seed_user: SeedUser) -> None:
    _, admin = await signed_in(harness, seed_user, "admin", ("administrator", None))
    for reason in ("a\u202eb", "x" * 2001, "two\nlines"):
        response = await admin.post("/api/v1/agent-controls/pause", json={"reason": reason})
        assert _error(response) == (400, "VALIDATION_FAILED"), reason
    unknown = await admin.post("/api/v1/agent-controls/pause", json={"reason": "ok", "paused": False})
    assert unknown.status_code == 400


async def test_usage_is_reported_to_global_readers_only(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    kopi_user, kopi = await signed_in(harness, seed_user, "kopi", ("marketing_operator", "KOPI_RETAIL"))
    run = (await start_run(kopi, (await create_task(kopi, business_units["KOPI_RETAIL"]))["id"])).json()
    await record_spend(
        admin_db,
        run_id=run["id"],
        business_unit_id=business_units["KOPI_RETAIL"],
        user_id=kopi_user.id,
        amount=Decimal("0.25"),
    )
    await insert_video_spend(admin_db, business_units["STOCK_VIDEO"], kopi_user.id, Decimal("1.70"))

    for name, role in (("finance", ("finance", None)), ("owner", ("owner", None))):
        _, client = await signed_in(harness, seed_user, name, role)
        usage = (await client.get("/api/v1/agent-usage")).json()
        assert (usage["daily_budget_usd"], usage["run_budget_usd"]) == ("5.00000000", "1.00000000")
        assert (usage["spent_today_usd"], usage["remaining_today_usd"]) == ("0.25000000", "4.75000000")
        by_unit = {u["code"]: (u["spent_usd"], u["model_calls"]) for u in usage["by_business_unit"]}
        assert by_unit["KOPI_RETAIL"] == ("0.25000000", 1)
        assert by_unit["STOCK_VIDEO"] == ("0.00000000", 0)
        videos = (usage["videos_daily_budget_usd"], usage["videos_spent_today_usd"])
        assert videos == ("8.00000000", "1.70000000")

    for name, role in (
        ("unitfinance", ("finance", "KOPI_RETAIL")),
        ("operator", ("stock_operator", "STOCK_VIDEO")),
    ):
        _, client = await signed_in(harness, seed_user, name, role)
        assert _error(await client.get("/api/v1/agent-usage")) == (403, "PERMISSION_DENIED"), name
