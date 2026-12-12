"""``PATCH /api/v1/tasks/{id}``: optimistic locking, reviewed status transitions, validation, authorization,
and closing a task stops its agent run."""

from __future__ import annotations

import asyncio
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


async def test_closing_a_task_while_a_step_holds_its_run_does_not_deadlock(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    """The executor holds the run lock while a tool inserts a subtask, and that insert's foreign key takes a
    KEY SHARE lock on the parent task. Closing the task locks the task and then the run, so its task lock
    must not conflict with KEY SHARE, or the two transactions deadlock."""
    _, stock = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    task = await create_task(stock, business_units["STOCK_VIDEO"])
    run = (await start_run(stock, task["id"])).json()
    version = (await stock.get(f"/api/v1/tasks/{task['id']}")).json()["version"]
    async with admin_db.transaction():
        await admin_db.execute("SET LOCAL lock_timeout = '5s'")
        await admin_db.execute(
            "SELECT 1 FROM app.agent_runs WHERE id = $1 FOR UPDATE", uuid.UUID(run["id"])
        )  # the executor, mid-step
        closing = asyncio.create_task(
            stock.patch(
                f"/api/v1/tasks/{task['id']}", json={"expected_version": version, "status": "CANCELLED"}
            )
        )
        waiting = 0
        for _ in range(200):
            waiting = await admin_db.fetchval("SELECT count(*) FROM pg_locks WHERE NOT granted")
            if waiting:
                break
            await asyncio.sleep(0.025)
        assert waiting, "the task update never reached the run lock"
        # What the subtask insert's foreign key check does while the step still holds the run.
        await admin_db.execute("SELECT 1 FROM app.tasks WHERE id = $1 FOR KEY SHARE", uuid.UUID(task["id"]))
    response = await closing
    assert response.status_code == 200, response.text
    detail = await run_detail(stock, run["id"])
    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("CANCELLED", "TASK_CLOSED")


async def test_closing_a_task_cancels_a_run_someone_else_started(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    """Documented exception to the cancel rule (requester or agents.manage): a run must never act on a
    closed task, so whoever may close the task stops its run, and the audit names them."""
    requester_user, requester = await signed_in(
        harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO")
    )
    closer_user, closer = await signed_in(harness, seed_user, "stock2", ("stock_operator", "STOCK_VIDEO"))
    task = await create_task(requester, business_units["STOCK_VIDEO"])
    run = (await start_run(requester, task["id"])).json()
    cannot = await closer.post(f"/api/v1/agent-runs/{run['id']}/cancel", json={})
    assert _error(cannot) == (403, "PERMISSION_DENIED")

    await _move(closer, task, "CANCELLED")
    detail = await run_detail(requester, run["id"])
    assert (detail["run"]["status"], detail["run"]["failure_code"]) == ("CANCELLED", "TASK_CLOSED")
    cancel = await admin_db.fetchrow(
        "SELECT actor_user_id, safe_metadata FROM app.audit_logs WHERE action = 'agent_run.cancel' "
        "AND run_id = $1",
        uuid.UUID(run["id"]),
    )
    assert cancel["actor_user_id"] == closer_user.id
    notices = (await requester.get("/api/v1/notifications")).json()["items"]
    assert [n["kind"] for n in notices if n["run_id"] == run["id"]] == ["RUN_FAILED"]
    assert requester_user.id != closer_user.id
