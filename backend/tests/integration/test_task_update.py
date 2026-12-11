"""``PATCH /api/v1/tasks/{id}``: optimistic locking, reviewed status transitions, validation, authorization,
and closing a task stops its agent run."""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.agents import create_task, run_detail, signed_in, start_run


def _error(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


async def _patch(client: httpx.AsyncClient, task: dict[str, Any], **changes: Any) -> httpx.Response:
    current = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
    return await client.patch(
        f"/api/v1/tasks/{task['id']}", json={"expected_version": current["version"], **changes}
    )


async def _move(client: httpx.AsyncClient, task: dict[str, Any], *statuses: str) -> None:
    for status in statuses:
        response = await _patch(client, task, status=status)
        assert response.status_code == 200, (status, response.text)


async def test_edits_bump_the_version_and_are_audited(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    user, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    task = await create_task(stock, business_units["STOCK_VIDEO"], "Judul awal")
    assert (task["version"], task["status"]) == (1, "DRAFT")
    response = await stock.patch(
        f"/api/v1/tasks/{task['id']}",
        json={
            "expected_version": 1,
            "title": "Judul baru",
            "priority": 1,
            "description": "Catatan\nbaris kedua",
            "due_at": "2026-12-20T10:00:00+07:00",
        },
    )
    assert response.status_code == 200, response.text
    updated = response.json()
    assert (updated["title"], updated["priority"], updated["version"]) == ("Judul baru", 1, 2)
    assert updated["description"] == "Catatan\nbaris kedua"
    assert updated["due_at"].startswith("2026-12-20T03:00:00")  # stored in UTC
    cleared = await stock.patch(f"/api/v1/tasks/{task['id']}", json={"expected_version": 2, "due_at": None})
    assert (cleared.json()["due_at"], cleared.json()["version"]) == (None, 3)
    unchanged = await stock.patch(f"/api/v1/tasks/{task['id']}", json={"expected_version": 3, "priority": 1})
    assert unchanged.json()["version"] == 3  # nothing changed, nothing recorded

    rows = await admin_db.fetch(
        "SELECT safe_metadata FROM app.audit_logs "
        "WHERE action = 'task.update' AND actor_user_id = $1 ORDER BY seq",
        user.id,
    )
    assert [r["safe_metadata"]["fields"] for r in rows] == [
        ["description", "due_at", "priority", "title"],
        ["due_at"],
    ]


async def test_a_stale_version_is_a_conflict(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    _, first = await signed_in(harness, seed_user, "first", ("stock_operator", "STOCK_VIDEO"))
    _, second = await signed_in(harness, seed_user, "second", ("stock_operator", "STOCK_VIDEO"))
    task = await create_task(first, business_units["STOCK_VIDEO"])
    ok = await first.patch(f"/api/v1/tasks/{task['id']}", json={"expected_version": 1, "title": "Versi A"})
    assert ok.status_code == 200
    late = await second.patch(f"/api/v1/tasks/{task['id']}", json={"expected_version": 1, "title": "Versi B"})
    assert _error(late) == (409, "VERSION_CONFLICT")
    assert (await second.get(f"/api/v1/tasks/{task['id']}")).json()["title"] == "Versi A"


async def test_status_moves_follow_the_reviewed_transitions(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    task = await create_task(stock, business_units["STOCK_VIDEO"])
    assert _error(await _patch(stock, task, status="COMPLETED")) == (409, "INVALID_STATUS_TRANSITION")
    await _move(
        stock, task, "QUEUED", "IN_PROGRESS", "BLOCKED", "IN_PROGRESS", "FAILED", "QUEUED", "IN_PROGRESS"
    )
    assert _error(await _patch(stock, task, status="DRAFT")) == (409, "INVALID_STATUS_TRANSITION")
    await _move(stock, task, "COMPLETED")
    for change in ({"status": "QUEUED"}, {"title": "Ubah setelah selesai"}):
        assert _error(await _patch(stock, task, **change)) == (409, "TASK_CLOSED"), change


@pytest.mark.parametrize(
    ("body", "field", "code"),
    [
        ({"assigned_agent_key": "orchestrator"}, "assigned_agent_key", "extra_forbidden"),
        ({"business_unit_id": str(uuid.uuid4())}, "business_unit_id", "extra_forbidden"),
        ({}, "body", "no_changes"),
        ({"title": None}, "title", "null_not_allowed"),
        ({"status": None}, "status", "null_not_allowed"),
        ({"priority": True}, "priority", "int_type"),
        ({"priority": 9}, "priority", "less_than_equal"),
        ({"due_at": "2026-12-20T10:00:00"}, "due_at", "timezone_required"),
        ({"status": "HACKED"}, "status", "literal_error"),
        ({"title": "a\u202eb"}, "title", "bidi_control_characters"),
    ],
)
async def test_invalid_bodies_are_rejected(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    body: dict[str, Any],
    field: str,
    code: str,
) -> None:
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    task = await create_task(stock, business_units["STOCK_VIDEO"])
    response = await stock.patch(f"/api/v1/tasks/{task['id']}", json={"expected_version": 1, **body})
    assert _error(response) == (400, "VALIDATION_FAILED")
    assert {"field": field, "code": code} in response.json()["field_errors"]
    assert (await stock.get(f"/api/v1/tasks/{task['id']}")).json()["version"] == 1


async def test_version_must_be_a_strict_positive_integer(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    task = await create_task(stock, business_units["STOCK_VIDEO"])
    for version in ("1", 0, None, 1.0):
        response = await stock.patch(
            f"/api/v1/tasks/{task['id']}", json={"expected_version": version, "title": "X"}
        )
        assert response.status_code == 400, version


async def test_only_unit_editors_may_edit(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    task = await create_task(stock, business_units["STOCK_VIDEO"])
    for role in ("viewer_auditor", "finance"):
        user, client = await signed_in(harness, seed_user, role, (role, "STOCK_VIDEO"))
        assert _error(await _patch(client, task, title="Bukan hak saya")) == (403, "PERMISSION_DENIED"), role
        reason = await admin_db.fetchval(
            "SELECT reason_code FROM app.audit_logs WHERE action = 'authz.denied' AND actor_user_id = $1",
            user.id,
        )
        assert reason == "permission_denied"
    _, kopi = await signed_in(harness, seed_user, "kopi", ("marketing_operator", "KOPI_RETAIL"))
    foreign = await kopi.patch(
        f"/api/v1/tasks/{task['id']}", json={"expected_version": 1, "title": "Diambil alih"}
    )
    assert _error(foreign) == (404, "NOT_FOUND")
    assert (await stock.get(f"/api/v1/tasks/{task['id']}")).json()["title"] == "Rapikan arsip"


@pytest.mark.parametrize("closing", ["CANCELLED", "FAILED", "COMPLETED"])
async def test_closing_a_task_cancels_its_active_run(
    harness: Harness,
    seed_user: SeedUser,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
    closing: str,
) -> None:
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    task = await create_task(stock, business_units["STOCK_VIDEO"])
    run = (await start_run(stock, task["id"])).json()
    assigned = (await stock.get(f"/api/v1/tasks/{task['id']}")).json()
    assert (assigned["status"], assigned["assigned_agent_key"]) == ("ASSIGNED", "orchestrator")
    path = {"CANCELLED": [], "FAILED": ["IN_PROGRESS"], "COMPLETED": ["IN_PROGRESS"]}[closing]
    await _move(stock, task, *path)
    assert (await run_detail(stock, run["id"]))["run"]["status"] == "RECEIVED"  # still active

    await _move(stock, task, closing)
    detail = await run_detail(stock, run["id"])
    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("CANCELLED", "TASK_CLOSED")
    metadata = await admin_db.fetchval(
        "SELECT safe_metadata FROM app.audit_logs WHERE action = 'task.update' "
        "AND resource_id = $1 ORDER BY seq DESC LIMIT 1",
        task["id"],
    )
    assert (metadata["status_to"], metadata["cancelled_run_id"]) == (closing, run["id"])
