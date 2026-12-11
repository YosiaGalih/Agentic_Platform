"""CSRF middleware: origin binding, fetch metadata and the session-bound token."""

from __future__ import annotations

import httpx
import pytest
from app.core.csrf import CsrfMiddleware, csrf_token_for
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route

ORIGIN = "https://office.kbt.test"
SESSION = "A" * 43


async def _ok(_: Request) -> PlainTextResponse:
    return PlainTextResponse("ok")


def _client() -> httpx.AsyncClient:
    app = Starlette(routes=[Route("/api/v1/thing", _ok, methods=["GET", "POST", "DELETE"])])
    wrapped = CsrfMiddleware(app, allowed_origin=ORIGIN, session_cookie_name="__Host-session")
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=wrapped), base_url="https://testserver")


@pytest.mark.parametrize(
    ("headers", "cookie"),
    [
        ({}, None),
        ({"Origin": "https://evil.example.com"}, None),
        ({"Origin": "null"}, None),
        ({"Referer": "https://evil.example.com/page"}, None),
        ({"Origin": ORIGIN, "Sec-Fetch-Site": "cross-site"}, None),
        ({"Origin": ORIGIN, "Sec-Fetch-Site": "same-site"}, None),
        ({"Origin": ORIGIN}, SESSION),
        ({"Origin": ORIGIN, "X-CSRF-Token": "wrong"}, SESSION),
        ({"Origin": ORIGIN, "X-CSRF-Token": csrf_token_for("B" * 43)}, SESSION),
    ],
)
async def test_state_changing_requests_are_rejected(headers: dict[str, str], cookie: str | None) -> None:
    async with _client() as client:
        if cookie:
            client.cookies.set("__Host-session", cookie)
        response = await client.post("/api/v1/thing", headers=headers)
    assert response.status_code == 403
    assert response.json()["code"] == "CSRF_FAILED"


async def test_valid_requests_pass() -> None:
    async with _client() as client:
        anonymous = await client.post("/api/v1/thing", headers={"Origin": ORIGIN})
        client.cookies.set("__Host-session", SESSION)
        authenticated = await client.delete(
            "/api/v1/thing",
            headers={
                "Origin": ORIGIN,
                "Sec-Fetch-Site": "same-origin",
                "X-CSRF-Token": csrf_token_for(SESSION),
            },
        )
        via_referer = await client.post(
            "/api/v1/thing", headers={"Referer": f"{ORIGIN}/tasks", "X-CSRF-Token": csrf_token_for(SESSION)}
        )
        safe = await client.get("/api/v1/thing")
    assert [r.status_code for r in (anonymous, authenticated, via_referer, safe)] == [200, 200, 200, 200]


def test_token_is_bound_to_the_session() -> None:
    assert csrf_token_for("A" * 43) != csrf_token_for("B" * 43)
    assert csrf_token_for("A" * 43) == csrf_token_for("A" * 43)
    assert "A" * 10 not in csrf_token_for("A" * 43)
