"""Audit log read API: ``audit.read`` only, filters, keyset pagination, no internal fields."""

from __future__ import annotations

import base64
import json
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeededUser, SeedUser, login


async def _logged_in(harness: Harness, user: SeededUser) -> httpx.AsyncClient:
    client = harness.client()
    await login(harness, client, user)
    return client


@pytest.mark.parametrize(
    "roles",
    [
        (("stock_operator", "STOCK_VIDEO"),),
        (("finance", None),),
        (("creative_operator", "CLIENT_SERVICES"), ("sales_cs", "KOPI_RETAIL")),
    ],
)
async def test_reading_requires_audit_read(
    harness: Harness,
    seed_user: SeedUser,
    admin_db: asyncpg.Connection,
    roles: tuple[tuple[str, str | None], ...],
) -> None:
    user = await seed_user("reader", *roles)
    client = await _logged_in(harness, user)
    response = await client.get("/api/v1/audit-logs")
    assert response.status_code == 403
    assert response.json()["code"] == "PERMISSION_DENIED"
    denial = await admin_db.fetchrow(
        "SELECT safe_metadata FROM app.audit_logs WHERE action = 'authz.denied' AND actor_user_id = $1",
        user.id,
    )
    assert denial["safe_metadata"] == {
        "attempted_action": "GET /api/v1/audit-logs",
        "permission": "audit.read",
    }


@pytest.mark.parametrize("role", ["viewer_auditor", "administrator", "owner"])
async def test_auditors_and_administrators_can_read(harness: Harness, seed_user: SeedUser, role: str) -> None:
    user = await seed_user("reader", (role, None))
    client = await _logged_in(harness, user)
    response = await client.get("/api/v1/audit-logs", params={"actor_user_id": str(user.id)})
    assert response.status_code == 200, response.text
    [entry] = response.json()["items"]  # this user's own login
    assert entry["action"] == "auth.login"
    assert entry["outcome"] == "SUCCESS"
    # Chain internals and client IPs are not exposed through the API.
    for internal in ("prev_hash", "entry_hash", "hmac_key_id", "client_ip", "actor_session_id"):
        assert internal not in entry


async def test_filters_order_and_pagination(harness: Harness, seed_user: SeedUser) -> None:
    auditor = await seed_user("auditor", ("viewer_auditor", None))
    stock = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    stock_client = await _logged_in(harness, stock)
    for _ in range(3):
        assert (await stock_client.get("/api/v1/users")).status_code == 403
    client = await _logged_in(harness, auditor)

    async def page(**params: Any) -> dict[str, Any]:
        response = await client.get("/api/v1/audit-logs", params=params)
        assert response.status_code == 200, response.text
        return dict(response.json())

    denied = await page(action="authz.denied", outcome="DENIED", actor_user_id=str(stock.id))
    assert len(denied["items"]) == 3
    seqs = [e["seq"] for e in denied["items"]]
    assert seqs == sorted(seqs, reverse=True)  # newest first

    first = await page(actor_user_id=str(stock.id), limit=2)
    second = await page(actor_user_id=str(stock.id), limit=2, cursor=first["next_cursor"])
    seen = [e["seq"] for e in first["items"] + second["items"]]
    assert len(seen) == len(set(seen)) == 4  # 3 denials + 1 login, no overlap
    assert second["next_cursor"] is None
    assert (await page(action="no.such_action"))["items"] == []


def _cursor(payload: object) -> str:
    return base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"cursor": "%%%"}, "cursor"),
        ({"cursor": _cursor({"s": -1})}, "cursor"),
        ({"cursor": _cursor({"s": True})}, "cursor"),
        ({"cursor": _cursor({"x": 1})}, "cursor"),
        ({"cursor": "A" * 101}, "cursor"),
        ({"limit": 201}, "limit"),
        ({"limit": 0}, "limit"),
        ({"action": "auth.login' OR '1'='1"}, "action"),
        ({"action": "AUTH.LOGIN"}, "action"),
        ({"outcome": "MAYBE"}, "outcome"),
        ({"actor_user_id": "not-a-uuid"}, "actor_user_id"),
    ],
)
async def test_invalid_queries_are_rejected(
    harness: Harness, seed_user: SeedUser, params: dict[str, Any], field: str
) -> None:
    auditor = await seed_user("auditor", ("viewer_auditor", None))
    client = await _logged_in(harness, auditor)
    response = await client.get("/api/v1/audit-logs", params=params)
    assert response.status_code == 400, response.text
    assert field in [e["field"] for e in response.json()["field_errors"]]
