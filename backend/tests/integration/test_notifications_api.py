"""``/api/v1/notifications``: each user sees and marks only their own, with paging and counts."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from tests.conftest import Harness, SeedUser
from tests.support.agents import (
    MESSAGE,
    FakeProvider,
    create_task,
    drain,
    make_worker,
    plan,
    signed_in,
    start_run,
)


def _error(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


async def _items(client: httpx.AsyncClient, **params: Any) -> dict[str, Any]:
    response = await client.get("/api/v1/notifications", params=params)
    assert response.status_code == 200, response.text
    return dict(response.json())


# Stock Video: in Client Services and KOPI BUKA TUTUP the agent only drafts and a person sends
# (docs/phase-4/DESIGN.md and docs/phase-5/DESIGN.md section 10).
async def _request_approvals(
    harness: Harness, client: httpx.AsyncClient, business_units: dict[str, uuid.UUID], count: int
) -> None:
    worker = make_worker(harness, FakeProvider(plan(MESSAGE)))
    for index in range(count):
        task = await create_task(client, business_units["STOCK_VIDEO"], f"Pesan klien {index}")
        assert (await start_run(client, task["id"])).status_code == 202
    assert await drain(worker) == count


async def test_notifications_reach_eligible_deciders_only(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    _, sales = await signed_in(harness, seed_user, "sales", ("sales_cs", "STOCK_VIDEO"))
    _, owner = await signed_in(harness, seed_user, "owner", ("owner", None))
    _, creative = await signed_in(harness, seed_user, "creative", ("creative_operator", "STOCK_VIDEO"))
    _, viewer = await signed_in(harness, seed_user, "viewer", ("viewer_auditor", "STOCK_VIDEO"))
    await _request_approvals(harness, sales, business_units, 1)

    for client in (sales, owner):
        page = await _items(client)
        assert [(n["kind"], n["read_at"]) for n in page["items"]] == [("APPROVAL_REQUESTED", None)]
        assert page["unread_count"] == 1
        summary = (await client.get("/api/v1/notifications/summary")).json()
        assert summary == {"unread_count": 1, "pending_approvals": 1}
    for client in (creative, viewer):  # no client_messages.send / no approvals.decide
        assert (await _items(client))["items"] == []
        assert (await client.get("/api/v1/notifications/summary")).json() == {
            "unread_count": 0,
            "pending_approvals": 0,
        }


async def test_users_can_only_mark_their_own_notifications(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    _, sales = await signed_in(harness, seed_user, "sales", ("sales_cs", "STOCK_VIDEO"))
    _, owner = await signed_in(harness, seed_user, "owner", ("owner", None))
    await _request_approvals(harness, sales, business_units, 1)
    [mine] = (await _items(sales))["items"]
    [theirs] = (await _items(owner))["items"]
    assert mine["id"] != theirs["id"]

    assert _error(await sales.post(f"/api/v1/notifications/{theirs['id']}/read")) == (404, "NOT_FOUND")
    assert _error(await sales.post(f"/api/v1/notifications/{uuid.uuid4()}/read")) == (404, "NOT_FOUND")
    assert (await _items(owner))["items"][0]["read_at"] is None

    first = await sales.post(f"/api/v1/notifications/{mine['id']}/read")
    assert first.status_code == 200
    assert first.json()["read_at"] is not None
    again = await sales.post(f"/api/v1/notifications/{mine['id']}/read")
    assert again.json()["read_at"] == first.json()["read_at"]  # idempotent
    assert (await _items(sales))["unread_count"] == 0
    assert (await _items(owner))["unread_count"] == 1


async def test_paging_unread_filter_and_read_all(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    _, sales = await signed_in(harness, seed_user, "sales", ("sales_cs", "STOCK_VIDEO"))
    _, owner = await signed_in(harness, seed_user, "owner", ("owner", None))
    await _request_approvals(harness, sales, business_units, 5)

    first = await _items(sales, limit=2)
    second = await _items(sales, limit=2, cursor=first["next_cursor"])
    third = await _items(sales, limit=2, cursor=second["next_cursor"])
    ids = [n["id"] for page in (first, second, third) for n in page["items"]]
    assert len(ids) == len(set(ids)) == 5
    assert third["next_cursor"] is None
    created = [n["created_at"] for page in (first, second, third) for n in page["items"]]
    assert created == sorted(created, reverse=True)

    await sales.post(f"/api/v1/notifications/{ids[0]}/read")
    unread = await _items(sales, unread_only=True)
    assert [n["id"] for n in unread["items"]] == ids[1:]
    marked = await sales.post("/api/v1/notifications/read-all")
    assert marked.json() == {"marked": 4}
    assert (await sales.post("/api/v1/notifications/read-all")).json() == {"marked": 0}
    assert (await _items(owner))["unread_count"] == 5  # someone else's are untouched

    for params in ({"cursor": "not-a-cursor"}, {"limit": 0}, {"limit": 101}, {"unread_only": "maybe"}):
        assert (await sales.get("/api/v1/notifications", params=params)).status_code == 400, params


async def test_notifications_need_a_session_and_csrf(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    anonymous = harness.client()
    assert (await anonymous.get("/api/v1/notifications")).status_code == 401
    _, sales = await signed_in(harness, seed_user, "sales", ("sales_cs", "STOCK_VIDEO"))
    await _request_approvals(harness, sales, business_units, 1)
    token = sales.headers.pop("X-CSRF-Token")
    assert _error(await sales.post("/api/v1/notifications/read-all")) == (403, "CSRF_FAILED")
    sales.headers["X-CSRF-Token"] = token
    assert (await sales.post("/api/v1/notifications/read-all")).json() == {"marked": 1}
