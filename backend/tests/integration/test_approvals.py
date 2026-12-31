"""``/api/v1/approvals``: visibility, who may decide, several approvals per run, and races with cancel."""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from datetime import datetime, timedelta
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser, login
from tests.support.agents import (
    MESSAGE,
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


def _error(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


async def _waiting_run(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    *proposals: tuple[str, object],
    # Stock Video: in Client Services and KOPI BUKA TUTUP the agent only drafts and a person sends
    # (docs/phase-4/DESIGN.md and docs/phase-5/DESIGN.md section 10).
    requester: tuple[str, str | None] = ("sales_cs", "STOCK_VIDEO"),
    unit: str = "STOCK_VIDEO",
    name: str = "requester",
) -> tuple[httpx.AsyncClient, str, list[dict[str, Any]]]:
    _, client = await signed_in(harness, seed_user, name, requester)
    task = await create_task(client, business_units[unit], "Kirim pesan ke klien")
    run_id = (await start_run(client, task["id"])).json()["id"]
    await drain(make_worker(harness, FakeProvider(plan(*proposals))))
    detail = await run_detail(client, run_id)
    assert detail["run"]["status"] == "WAITING_APPROVAL", detail["run"]
    return client, run_id, detail["approvals"]


async def test_approvals_are_visible_only_within_scope(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    _, run_id, [approval] = await _waiting_run(harness, seed_user, business_units, MESSAGE)
    _, stock = await signed_in(
        harness, seed_user, "kopi", ("marketing_operator", "KOPI_RETAIL")
    )  # another unit
    _, viewer = await signed_in(harness, seed_user, "viewer", ("viewer_auditor", "STOCK_VIDEO"))
    _, owner = await signed_in(harness, seed_user, "owner", ("owner", None))

    assert (await stock.get("/api/v1/approvals")).json()["items"] == []
    assert _error(await stock.get(f"/api/v1/approvals/{approval['id']}")) == (404, "NOT_FOUND")
    stock_attempt = await stock.post(
        f"/api/v1/approvals/{approval['id']}/approve", json={"payload_hash": approval["payload_hash"]}
    )
    assert _error(stock_attempt) == (404, "NOT_FOUND")

    seen = (await viewer.get(f"/api/v1/approvals/{approval['id']}")).json()
    assert (seen["can_decide"], seen["status"], seen["run_id"]) == (False, "PENDING", run_id)
    denied = await viewer.post(
        f"/api/v1/approvals/{approval['id']}/approve", json={"payload_hash": approval["payload_hash"]}
    )
    assert _error(denied) == (403, "PERMISSION_DENIED")

    pending = (await owner.get("/api/v1/approvals", params={"status": "PENDING"})).json()["items"]
    assert [a["id"] for a in pending] == [approval["id"]]
    other_unit = await owner.get(
        "/api/v1/approvals", params={"business_unit_id": str(business_units["CLIENT_SERVICES"])}
    )
    assert other_unit.json()["items"] == []
    foreign = await stock.get(
        "/api/v1/approvals", params={"business_unit_id": str(business_units["STOCK_VIDEO"])}
    )
    assert _error(foreign) == (403, "SCOPE_DENIED")
    for params in ({"status": "MAYBE"}, {"cursor": "garbage"}, {"limit": 1000}):
        assert (await owner.get("/api/v1/approvals", params=params)).status_code == 400, params


async def test_the_approval_shows_exactly_what_will_run(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    client, run_id, [approval] = await _waiting_run(harness, seed_user, business_units, MESSAGE)
    step = (await run_detail(client, run_id))["steps"][0]
    assert approval["payload"] == step["input"] == MESSAGE[1]
    canonical = json.dumps(MESSAGE[1], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert approval["payload_hash"] == hashlib.sha256(canonical.encode()).hexdigest()
    assert (approval["tool_name"], approval["risk_level"], approval["step_id"]) == (
        "send_client_message",
        "MEDIUM",
        step["id"],
    )
    assert "Pak Budi" in approval["summary"]
    requested = datetime.fromisoformat(approval["requested_at"])
    expires = datetime.fromisoformat(approval["expires_at"])
    assert expires - requested == timedelta(seconds=harness.settings.agent_approval_ttl_seconds)


async def test_deciders_also_need_the_tool_permission(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    _, _, [approval] = await _waiting_run(harness, seed_user, business_units, MESSAGE)
    creative_user, creative = await signed_in(
        harness, seed_user, "creative", ("creative_operator", "STOCK_VIDEO")
    )
    seen = (await creative.get(f"/api/v1/approvals/{approval['id']}")).json()
    assert seen["can_decide"] is False
    for path, body in (
        ("approve", {"payload_hash": approval["payload_hash"]}),
        ("reject", {"reason": "Tidak setuju"}),
    ):
        response = await creative.post(f"/api/v1/approvals/{approval['id']}/{path}", json=body)
        assert _error(response) == (403, "PERMISSION_DENIED"), path
    reasons = await admin_db.fetch(
        "SELECT reason_code FROM app.audit_logs WHERE action = 'authz.denied' AND actor_user_id = $1",
        creative_user.id,
    )
    assert [r["reason_code"] for r in reasons] == ["tool_permission_denied"] * 2


SECOND_MESSAGE = (MESSAGE[0], {**MESSAGE[1], "subject": "Jadwal pengiriman klip"})


async def test_a_run_waits_for_every_approval(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    client, run_id, approvals = await _waiting_run(
        harness,
        seed_user,
        business_units,
        SUBTASK,
        MESSAGE,
        SECOND_MESSAGE,
        requester=("owner", None),
        unit="STOCK_VIDEO",
    )
    assert [(a["tool_name"], a["risk_level"]) for a in approvals] == [
        ("send_client_message", "MEDIUM"),
        ("send_client_message", "MEDIUM"),
    ]
    worker = make_worker(harness)
    first = await client.post(
        f"/api/v1/approvals/{approvals[0]['id']}/approve", json={"payload_hash": approvals[0]["payload_hash"]}
    )
    assert first.status_code == 200, first.text
    assert (await run_detail(client, run_id))["run"]["status"] == "WAITING_APPROVAL"
    assert await drain(worker) == 0
    second = await client.post(
        f"/api/v1/approvals/{approvals[1]['id']}/approve", json={"payload_hash": approvals[1]["payload_hash"]}
    )
    assert second.status_code == 200, second.text
    assert await drain(worker) == 1
    detail = await run_detail(client, run_id)
    assert detail["run"]["status"] == "COMPLETED"
    assert [s["status"] for s in detail["steps"]] == ["SUCCEEDED"] * 3
    assert [a["status"] for a in detail["approvals"]] == ["CONSUMED", "CONSUMED"]


async def test_rejecting_one_approval_cancels_the_others(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    client, run_id, approvals = await _waiting_run(
        harness, seed_user, business_units, MESSAGE, SECOND_MESSAGE, requester=("owner", None)
    )
    approved = await client.post(
        f"/api/v1/approvals/{approvals[1]['id']}/approve", json={"payload_hash": approvals[1]["payload_hash"]}
    )
    assert approved.status_code == 200
    rejected = await client.post(f"/api/v1/approvals/{approvals[0]['id']}/reject", json={"reason": "Belum"})
    assert rejected.status_code == 200
    detail = await run_detail(client, run_id)
    assert detail["run"]["status"] == "REJECTED"
    assert [a["status"] for a in detail["approvals"]] == ["REJECTED", "APPROVED"]
    assert {s["status"] for s in detail["steps"]} == {"CANCELLED"}
    assert await drain(make_worker(harness)) == 0


async def test_rejecting_a_high_risk_action_needs_a_fresh_step_up(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    high_risk_tool(monkeypatch)
    client, run_id, [approval] = await _waiting_run(
        harness,
        seed_user,
        business_units,
        RISKY,
        requester=("marketing_operator", "KOPI_RETAIL"),
        unit="KOPI_RETAIL",
    )
    owner = await seed_user("owner", ("owner", None))
    url = f"/api/v1/approvals/{approval['id']}/reject"
    stale = harness.client()
    await login(harness, stale, owner, auth_age_seconds=20 * 60)
    assert _error(await stale.post(url, json={"reason": "Belum sesuai"})) == (401, "STEP_UP_REQUIRED")
    assert (await run_detail(client, run_id))["run"]["status"] == "WAITING_APPROVAL"

    fresh = harness.client()
    await login(harness, fresh, owner, step_up=True)
    assert (await fresh.post(url, json={"reason": "Belum sesuai"})).status_code == 200
    assert (await run_detail(client, run_id))["run"]["status"] == "REJECTED"


async def test_approving_while_agents_are_paused_is_refused(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    client, run_id, [approval] = await _waiting_run(harness, seed_user, business_units, MESSAGE)
    await admin_db.execute("UPDATE app.agent_controls SET all_runs_paused = true")
    url = f"/api/v1/approvals/{approval['id']}/approve"
    assert _error(await client.post(url, json={"payload_hash": approval["payload_hash"]})) == (
        409,
        "AGENTS_PAUSED",
    )
    assert (await run_detail(client, run_id))["approvals"][0]["status"] == "PENDING"
    await admin_db.execute("UPDATE app.agent_controls SET all_runs_paused = false")
    assert (await client.post(url, json={"payload_hash": approval["payload_hash"]})).status_code == 200


async def test_approve_and_cancel_racing_never_execute_anything(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    for attempt in range(3):
        client, run_id, [approval] = await _waiting_run(
            harness, seed_user, business_units, MESSAGE, name=f"requester{attempt}"
        )
        _, owner = await signed_in(harness, seed_user, f"owner{attempt}", ("owner", None))
        approve, cancel = await asyncio.gather(
            owner.post(
                f"/api/v1/approvals/{approval['id']}/approve", json={"payload_hash": approval["payload_hash"]}
            ),
            client.post(f"/api/v1/agent-runs/{run_id}/cancel", json={}),
        )
        assert cancel.status_code == 200, cancel.text
        assert approve.status_code in (200, 409), approve.text
        assert await drain(make_worker(harness)) == 0
        detail = await run_detail(client, run_id)
        assert detail["run"]["status"] == "CANCELLED"
        assert {s["status"] for s in detail["steps"]} == {"CANCELLED"}
        expected = "APPROVED" if approve.status_code == 200 else "CANCELLED"
        assert detail["approvals"][0]["status"] == expected
