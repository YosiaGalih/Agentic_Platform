"""Server-side sessions: authentication, expiry, revocation."""

from __future__ import annotations

from datetime import timedelta

import asyncpg
import pytest

from tests.conftest import Harness, SeedUser, login


def _clears_session_cookie(set_cookie: str) -> bool:
    lowered = set_cookie.lower()
    return lowered.startswith("__host-session=") and "max-age=0" in lowered and "secure" in lowered


async def test_requests_without_a_session_are_rejected(harness: Harness) -> None:
    response = await harness.client().get("/api/v1/me")
    assert response.status_code == 401
    assert response.json()["code"] == "AUTH_REQUIRED"
    assert set(response.json()) == {"code", "message", "request_id"}


@pytest.mark.parametrize("cookie", ["short", "A" * 43 + "!", "../../etc/passwd", "A" * 200])
async def test_malformed_session_cookies_are_rejected_and_cleared(harness: Harness, cookie: str) -> None:
    client = harness.client()
    client.cookies.set("__Host-session", cookie)
    response = await client.get("/api/v1/me")
    assert response.status_code == 401
    assert response.json()["code"] == "AUTH_REQUIRED"
    assert _clears_session_cookie(response.headers.get("set-cookie", ""))


async def test_unknown_well_formed_token_is_rejected(harness: Harness) -> None:
    client = harness.client()
    client.cookies.set("__Host-session", "A" * 43)
    assert (await client.get("/api/v1/me")).json()["code"] == "AUTH_REQUIRED"


async def test_idle_timeout_and_sliding_renewal(harness: Harness, seed_user: SeedUser) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = harness.client()
    await login(harness, client, user)
    harness.clock.advance(timedelta(minutes=20))
    assert (await client.get("/api/v1/me")).status_code == 200  # activity renews the idle window
    harness.clock.advance(timedelta(minutes=20))
    assert (await client.get("/api/v1/me")).status_code == 200
    harness.clock.advance(timedelta(minutes=31))
    response = await client.get("/api/v1/me")
    assert response.status_code == 401
    assert response.json()["code"] == "SESSION_EXPIRED"


async def test_absolute_timeout_cannot_be_extended_by_activity(harness: Harness, seed_user: SeedUser) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = harness.client()
    await login(harness, client, user)
    for _ in range(25):  # 25 x 29 min > 12 h, always within the idle window
        harness.clock.advance(timedelta(minutes=29))
        if (await client.get("/api/v1/me")).status_code == 401:
            break
    else:
        pytest.fail("session outlived its absolute lifetime")
    assert harness.clock.offset <= timedelta(hours=12, minutes=29)


async def test_logout_revokes_the_session(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = harness.client()
    await login(harness, client, user)
    token = client.cookies["__Host-session"]
    response = await client.post("/api/v1/auth/logout")
    assert response.status_code == 204
    assert _clears_session_cookie(response.headers["set-cookie"])
    replay = harness.client()
    replay.cookies.set("__Host-session", token)
    assert (await replay.get("/api/v1/me")).json()["code"] == "SESSION_EXPIRED"
    row = await admin_db.fetchrow(
        "SELECT outcome FROM app.audit_logs WHERE action = 'auth.logout' ORDER BY seq DESC"
    )
    assert row["outcome"] == "SUCCESS"


async def test_list_and_revoke_own_sessions(harness: Harness, seed_user: SeedUser) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    laptop, phone = harness.client(), harness.client(**{"User-Agent": "phone/1.0"})
    await login(harness, laptop, user)
    await login(harness, phone, user)
    sessions = (await laptop.get("/api/v1/sessions")).json()["items"]
    assert len(sessions) == 2
    assert [s["current"] for s in sessions].count(True) == 1
    phone_session = next(s for s in sessions if s["user_agent"] == "phone/1.0")

    assert (await laptop.post(f"/api/v1/sessions/{phone_session['id']}/revoke")).status_code == 204
    assert (await phone.get("/api/v1/me")).status_code == 401
    assert (await laptop.get("/api/v1/me")).status_code == 200


async def test_revoke_others_keeps_the_current_session(harness: Harness, seed_user: SeedUser) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    clients = [harness.client() for _ in range(3)]
    for client in clients:
        await login(harness, client, user)
    response = await clients[0].post("/api/v1/sessions/revoke-others")
    assert response.json() == {"revoked": 2}
    assert [(await c.get("/api/v1/me")).status_code for c in clients] == [200, 401, 401]


async def test_cannot_revoke_another_users_session(harness: Harness, seed_user: SeedUser) -> None:
    alice = await seed_user("alice", ("stock_operator", "STOCK_VIDEO"))
    bob = await seed_user("bob", ("stock_operator", "STOCK_VIDEO"))
    alice_client, bob_client = harness.client(), harness.client()
    await login(harness, alice_client, alice)
    await login(harness, bob_client, bob)
    bob_session = (await bob_client.get("/api/v1/sessions")).json()["items"][0]["id"]
    response = await alice_client.post(f"/api/v1/sessions/{bob_session}/revoke")
    assert response.status_code == 404
    assert (await bob_client.get("/api/v1/me")).status_code == 200


async def test_suspension_takes_effect_on_existing_sessions(
    harness: Harness, seed_user: SeedUser, admin_db: asyncpg.Connection
) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = harness.client()
    await login(harness, client, user)
    await admin_db.execute("UPDATE app.users SET status = 'SUSPENDED' WHERE id = $1", user.id)
    assert (await client.get("/api/v1/me")).json()["code"] == "SESSION_EXPIRED"
