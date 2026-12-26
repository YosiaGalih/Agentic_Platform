"""CSRF protection on the real application and the rate-limit fail policies (ADR-002)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from app.core import clock as app_clock

from tests.conftest import APP_ORIGIN, Harness, HarnessFactory, SeedUser, login, start_login


@pytest.fixture
async def stock_client(harness: Harness, seed_user: SeedUser):  # type: ignore[no-untyped-def]
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = harness.client()
    await login(harness, client, user)
    return client


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example.com"},
        {"Origin": APP_ORIGIN, "Sec-Fetch-Site": "cross-site"},
        {"Origin": APP_ORIGIN, "X-CSRF-Token": ""},
        {"Origin": APP_ORIGIN, "X-CSRF-Token": "forged-token"},
    ],
)
async def test_state_changing_requests_need_origin_and_token(stock_client, headers: dict[str, str]) -> None:  # type: ignore[no-untyped-def]
    stock_client.headers.pop("X-CSRF-Token", None)
    stock_client.headers.update(headers)
    response = await stock_client.post("/api/v1/sessions/revoke-others")
    assert response.status_code == 403
    assert response.json()["code"] == "CSRF_FAILED"


async def test_missing_origin_and_referer_is_rejected(stock_client) -> None:  # type: ignore[no-untyped-def]
    del stock_client.headers["Origin"]
    response = await stock_client.post("/api/v1/auth/logout")
    assert response.json()["code"] == "CSRF_FAILED"


async def test_csrf_token_from_me_is_accepted(stock_client) -> None:  # type: ignore[no-untyped-def]
    assert (await stock_client.post("/api/v1/sessions/revoke-others")).status_code == 200


async def test_login_rate_limit_fails_closed(make_harness: HarnessFactory) -> None:
    harness = await make_harness(rate_limit_login_per_minute=3)
    client = harness.client()
    for _ in range(3):
        await start_login(client)
    response = await client.get("/api/v1/auth/login")
    assert response.status_code == 303
    assert response.headers["location"].endswith("/login?error=rate_limited")


async def test_api_rate_limit(make_harness: HarnessFactory) -> None:
    harness = await make_harness(rate_limit_api_per_minute_per_ip=5)
    client = harness.client()
    statuses = [(await client.get("/api/v1/me")).status_code for _ in range(6)]
    assert statuses == [401] * 5 + [429]
    limited = await client.get("/api/v1/me")
    assert limited.json()["code"] == "RATE_LIMITED"
    assert int(limited.headers["retry-after"]) > 0


async def test_a_window_ends_with_the_clock_of_the_test_and_not_with_real_time(
    make_harness: HarnessFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A minute that ended while a test ran started a new count, and the limit was not reached."""
    harness = await make_harness(rate_limit_api_per_minute_per_ip=1)
    client = harness.client()
    assert (await client.get("/api/v1/me")).status_code == 401

    class AMinuteLater(datetime):
        @classmethod
        def now(cls, tz: object = None) -> datetime:  # type: ignore[override]
            return datetime.now(UTC) + timedelta(minutes=1)

    monkeypatch.setattr(app_clock, "datetime", AMinuteLater)
    assert (await client.get("/api/v1/me")).status_code == 429

    harness.clock.advance(timedelta(minutes=1))
    assert (await client.get("/api/v1/me")).status_code == 401


async def test_api_rate_limit_fails_open_without_redis(
    make_harness: HarnessFactory, seed_user: SeedUser
) -> None:
    healthy = await make_harness()
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = healthy.client()
    await login(healthy, client, user)
    # Same database, Redis unreachable: authenticated API traffic continues (fail open + error log).
    degraded = await make_harness(redis_url="redis://127.0.0.1:1/0")
    other = degraded.client()
    other.cookies.set("__Host-session", client.cookies["__Host-session"])
    assert (await other.get("/api/v1/me")).status_code == 200
