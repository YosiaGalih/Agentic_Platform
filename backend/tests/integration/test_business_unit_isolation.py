"""Business-unit isolation through the API: list, read, create, overview (and their denials)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser, login


async def _client_for(
    harness: Harness, seed_user: SeedUser, name: str, *roles: tuple[str, str | None]
) -> httpx.AsyncClient:
    user = await seed_user(name, *roles)
    client = harness.client()
    await login(harness, client, user, mfa=True)
    return client


async def _create(
    client: httpx.AsyncClient, unit: uuid.UUID, title: str = "Brief", **extra: Any
) -> httpx.Response:
    return await client.post("/api/v1/tasks", json={"business_unit_id": str(unit), "title": title, **extra})


async def _denials(admin_db: asyncpg.Connection, reason: str) -> list[asyncpg.Record]:
    return await admin_db.fetch(
        "SELECT business_unit_id, safe_metadata FROM app.audit_logs "
        "WHERE action = 'authz.denied' AND reason_code = $1 ORDER BY seq",
        reason,
    )


async def test_operators_only_see_their_own_unit(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    stock = await _client_for(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    kopi = await _client_for(harness, seed_user, "kopi", ("marketing_operator", "KOPI_RETAIL"))
    stock_task = (await _create(stock, business_units["STOCK_VIDEO"], "Stock clip")).json()
    kopi_task = (await _create(kopi, business_units["KOPI_RETAIL"], "Kopi promo")).json()

    stock_list = (await stock.get("/api/v1/tasks")).json()["items"]
    assert [t["id"] for t in stock_list] == [stock_task["id"]]
    assert stock_list[0]["requested_by"]["display_name"] == "Stock"

    # Direct object reference to another unit's task: indistinguishable from a missing one.
    response = await stock.get(f"/api/v1/tasks/{kopi_task['id']}")
    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"
    assert (await stock.get(f"/api/v1/tasks/{uuid.uuid4()}")).status_code == 404
    assert (await kopi.get(f"/api/v1/tasks/{kopi_task['id']}")).status_code == 200


async def test_explicit_requests_for_foreign_units_are_denied_and_audited(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    stock = await _client_for(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    before = len(await _denials(admin_db, "scope_denied"))
    foreign = business_units["CLIENT_SERVICES"]
    unknown = uuid.uuid4()
    responses = [
        await stock.get("/api/v1/tasks", params={"business_unit_id": str(foreign)}),
        await stock.get("/api/v1/office/overview", params={"business_unit_id": str(foreign)}),
        await _create(stock, foreign),
        await _create(stock, unknown),
    ]
    assert [r.status_code for r in responses] == [403, 403, 403, 403]
    assert {r.json()["code"] for r in responses} == {"SCOPE_DENIED"}
    denials = (await _denials(admin_db, "scope_denied"))[before:]
    assert [d["business_unit_id"] for d in denials] == [foreign, foreign, foreign, unknown]


async def test_roles_without_create_permission_cannot_create(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    finance = await _client_for(harness, seed_user, "finance", ("finance", None))
    response = await _create(finance, business_units["STOCK_VIDEO"])
    assert response.status_code == 403
    assert response.json()["code"] == "PERMISSION_DENIED"
    assert (await finance.get("/api/v1/tasks")).status_code == 200


async def test_users_without_unit_roles_have_no_task_access(harness: Harness, seed_user: SeedUser) -> None:
    nobody = await _client_for(harness, seed_user, "nobody")
    response = await nobody.get("/api/v1/tasks")
    assert response.status_code == 403
    assert response.json()["code"] == "PERMISSION_DENIED"
    assert (await nobody.get("/api/v1/business-units")).json() == {"items": []}


async def test_global_roles_see_every_unit(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    stock = await _client_for(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    kopi = await _client_for(harness, seed_user, "kopi", ("marketing_operator", "KOPI_RETAIL"))
    await _create(stock, business_units["STOCK_VIDEO"])
    await _create(kopi, business_units["KOPI_RETAIL"])
    auditor = await _client_for(harness, seed_user, "auditor", ("viewer_auditor", None))
    assert len((await auditor.get("/api/v1/tasks")).json()["items"]) == 2
    units = (await auditor.get("/api/v1/business-units")).json()["items"]
    assert sorted(u["code"] for u in units) == ["CLIENT_SERVICES", "KOPI_RETAIL", "STOCK_VIDEO"]


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"status": "COMPLETED"}, "status"),
        ({"requested_by": str(uuid.uuid4())}, "requested_by"),
        ({"id": str(uuid.uuid4())}, "id"),
        ({"assigned_agent_key": "admin-agent"}, "assigned_agent_key"),
        ({"title": "a\x00b"}, "title"),
        ({"title": "line\nbreak"}, "title"),
        ({"title": "x" * 241}, "title"),
        ({"title": "   "}, "title"),
        ({"title": "spoof \u202e txt"}, "title"),
        ({"description": "a\x00b"}, "description"),
        ({"description": "x" * 10_001}, "description"),
        ({"priority": 0}, "priority"),
        ({"priority": 6}, "priority"),
        ({"priority": "3"}, "priority"),
        ({"priority": True}, "priority"),
        ({"task_type": "SHELL_COMMAND"}, "task_type"),
        ({"due_at": "2026-12-31T10:00:00"}, "due_at"),
        ({"business_unit_id": "not-a-uuid"}, "business_unit_id"),
    ],
)
async def test_task_input_is_strictly_validated(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    body: dict[str, Any],
    field: str,
) -> None:
    stock = await _client_for(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    payload = {"business_unit_id": str(business_units["STOCK_VIDEO"]), "title": "Brief"} | body
    response = await stock.post("/api/v1/tasks", json=payload)
    assert response.status_code == 400, response.text
    error = response.json()
    assert error["code"] == "VALIDATION_FAILED"
    assert field in [e["field"] for e in error["field_errors"]]
    assert "x" * 50 not in response.text  # rejected input is never echoed back


async def test_created_task_is_a_draft_owned_by_the_caller(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    stock = await _client_for(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    response = await _create(
        stock,
        business_units["STOCK_VIDEO"],
        "  Rekaman kopi  ",
        description="Brief\r\nbaris dua",
        priority=2,
        due_at="2026-12-31T10:00:00+07:00",
    )
    assert response.status_code == 201, response.text
    task = response.json()
    assert task["status"] == "DRAFT"
    assert task["title"] == "Rekaman kopi"
    assert task["description"] == "Brief\nbaris dua"
    assert task["due_at"] == "2026-12-31T03:00:00Z"
    audit = await admin_db.fetchrow(
        "SELECT outcome, business_unit_id, actor_user_id FROM app.audit_logs "
        "WHERE action = 'task.create' AND resource_id = $1",
        task["id"],
    )
    assert audit["outcome"] == "SUCCESS"
    assert audit["business_unit_id"] == business_units["STOCK_VIDEO"]


async def test_cursor_pagination(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    stock = await _client_for(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    created = []
    for i in range(5):
        harness.clock.advance(timedelta(seconds=1))
        created.append((await _create(stock, business_units["STOCK_VIDEO"], f"Task {i}")).json()["id"])
    first = (await stock.get("/api/v1/tasks", params={"limit": 2})).json()
    second = (await stock.get("/api/v1/tasks", params={"limit": 2, "cursor": first["next_cursor"]})).json()
    third = (await stock.get("/api/v1/tasks", params={"limit": 2, "cursor": second["next_cursor"]})).json()
    seen = [t["id"] for page in (first, second, third) for t in page["items"]]
    assert seen == list(reversed(created))
    assert third["next_cursor"] is None
    for cursor in ("garbage", "eyJ0IjoiMjAyNiJ9", "A" * 201):
        response = await stock.get("/api/v1/tasks", params={"cursor": cursor})
        assert response.status_code == 400
        assert response.json()["code"] == "VALIDATION_FAILED"


async def test_office_overview_counts_only_visible_units(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    stock = await _client_for(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    kopi = await _client_for(harness, seed_user, "kopi", ("marketing_operator", "KOPI_RETAIL"))
    for _ in range(2):
        await _create(stock, business_units["STOCK_VIDEO"])
    await _create(kopi, business_units["KOPI_RETAIL"])

    overview = (await stock.get("/api/v1/office/overview")).json()
    assert [u["code"] for u in overview["business_units"]] == ["STOCK_VIDEO"]
    assert overview["business_units"][0]["task_counts"]["DRAFT"] == 2
    assert overview["totals"]["open_task_count"] == 2
    agents = overview["agents"]
    assert (agents["enabled"], agents["phase"], agents["paused_reason"]) == (True, 1, None)
    assert agents["worker"] == {"alive": False, "last_seen_at": None, "provider": None}
    assert [(r["key"], r["state"], r["active_runs"]) for r in agents["roster"]] == [
        ("orchestrator", "IDLE", 0)
    ]
    assert (agents["pending_approvals"], agents["runs_by_status"]) == (0, {})

    owner = await _client_for(harness, seed_user, "owner", ("owner", None))
    totals = (await owner.get("/api/v1/office/overview")).json()["totals"]
    assert totals["task_counts"]["DRAFT"] == 3
