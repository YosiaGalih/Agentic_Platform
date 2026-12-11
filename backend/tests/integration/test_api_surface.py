"""The HTTP surface: error contract, security headers, size limits, host/CORS policy, API contract."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from app.cli import build_openapi_document
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from tests.conftest import APP_ORIGIN, BACKEND_DIR, Harness, HarnessFactory, SeedUser, login

ANTHROPIC_KEY = "sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"
CONTRACT = BACKEND_DIR.parent / "api" / "openapi.v1.json"


# ---------------------------------------------------------------------- error contract
async def test_unhandled_errors_are_generic_and_logged_redacted(
    harness: Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    async def boom() -> None:
        raise RuntimeError(f"upstream refused key {ANTHROPIC_KEY} for postgresql://u:hunter2@db/x")

    harness.app.add_api_route("/api/v1/test-boom", boom, methods=["GET"])
    configure_logging("INFO", json=True)
    response = await harness.client().get("/api/v1/test-boom")
    assert response.status_code == 500
    body = response.json()
    assert body == {"code": "INTERNAL_ERROR", "message": body["message"], "request_id": body["request_id"]}
    assert body["request_id"] == response.headers["x-request-id"]
    for leak in (ANTHROPIC_KEY, "hunter2", "Traceback", "RuntimeError", "upstream refused"):
        assert leak not in response.text
    logs = capsys.readouterr().out
    assert '"unhandled_exception"' in logs  # the failure is logged for operators ...
    assert ANTHROPIC_KEY not in logs  # ... without the secrets in its message
    assert "hunter2" not in logs


async def test_unknown_routes_and_methods_use_the_error_contract(harness: Harness) -> None:
    client = harness.client()
    missing = await client.get("/api/v1/does-not-exist")
    assert missing.status_code == 404
    assert missing.json()["code"] == "NOT_FOUND"
    wrong_method = await client.put("/api/v1/me", json={})
    assert wrong_method.status_code == 405
    assert wrong_method.json()["code"] == "METHOD_NOT_ALLOWED"


async def test_malformed_json_is_a_validation_error(harness: Harness, seed_user: SeedUser) -> None:
    user = await seed_user("stock", ("stock_operator", "STOCK_VIDEO"))
    client = harness.client()
    await login(harness, client, user)
    response = await client.post(
        "/api/v1/tasks", content=b'{"title": "x", ', headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_FAILED"
    assert '"title"' not in response.text


# ---------------------------------------------------------------------- headers
async def test_security_headers_on_every_response(harness: Harness) -> None:
    client = harness.client(**{"X-Request-ID": "attacker-chosen\r\nSet-Cookie: x=1"})
    for path in ("/healthz", "/api/v1/me", "/api/v1/does-not-exist"):
        response = await client.get(path)
        headers = response.headers
        assert headers["x-content-type-options"] == "nosniff", path
        assert headers["x-frame-options"] == "DENY"
        assert headers["cache-control"] == "no-store"
        assert headers["referrer-policy"] == "no-referrer"
        assert "default-src 'none'" in headers["content-security-policy"]
        assert "frame-ancestors 'none'" in headers["content-security-policy"]
        assert re.fullmatch(r"[0-9a-f]{32}", headers["x-request-id"])  # server-generated, never echoed
        assert "server" not in headers or "uvicorn" not in headers["server"].lower()
        assert "access-control-allow-origin" not in headers


async def test_hsts_only_in_hardened_environments() -> None:
    async def ok(_: object) -> PlainTextResponse:
        return PlainTextResponse("ok")

    for hsts in (True, False):
        app = RequestContextMiddleware(Starlette(routes=[Route("/", ok)]), hsts=hsts)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://t") as client:
            response = await client.get("/")
        assert ("strict-transport-security" in response.headers) is hsts


# ---------------------------------------------------------------------- request limits
async def test_body_size_limits(harness: Harness) -> None:
    client = harness.client()
    too_large = await client.post(
        "/api/v1/tasks", content=b"x" * (harness.settings.max_request_body_bytes + 1)
    )
    assert too_large.status_code == 413
    assert too_large.json()["code"] == "PAYLOAD_TOO_LARGE"

    async def chunks() -> AsyncIterator[bytes]:
        yield b'{"title": '
        yield b'"x"}'

    chunked = await client.post("/api/v1/tasks", content=chunks())
    assert chunked.status_code == 411
    assert chunked.json()["code"] == "LENGTH_REQUIRED"

    invalid = await client.post("/api/v1/tasks", content=b"{}", headers={"Content-Length": "-1"})
    assert invalid.status_code == 400


async def test_untrusted_host_header_is_rejected(harness: Harness) -> None:
    response = await harness.client().get("/healthz", headers={"Host": "evil.example"})
    assert response.status_code == 400


async def test_no_cors_for_foreign_origins(harness: Harness) -> None:
    client = harness.client(Origin="https://evil.example")
    preflight = await client.options(
        "/api/v1/tasks",
        headers={"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"},
    )
    assert "access-control-allow-origin" not in preflight.headers
    assert "access-control-allow-credentials" not in preflight.headers
    simple = await client.get("/api/v1/me")
    assert "access-control-allow-origin" not in simple.headers


# ---------------------------------------------------------------------- API documentation
async def test_api_docs_can_be_disabled(make_harness: HarnessFactory) -> None:
    harness = await make_harness(enable_api_docs=False)
    client = harness.client()
    for path in ("/api/docs", "/api/openapi.json", "/docs", "/redoc", "/openapi.json"):
        assert (await client.get(path)).status_code == 404, path


async def test_openapi_contract_is_committed_and_current() -> None:
    committed = json.loads(CONTRACT.read_text(encoding="utf-8"))
    assert committed == build_openapi_document(), (
        "api/openapi.v1.json is stale: run `python -m app.cli export-openapi --output ../api/openapi.v1.json`"
    )


def test_openapi_contract_has_no_secret_defaults() -> None:
    text = Path(CONTRACT).read_text(encoding="utf-8").lower()
    for needle in ("client_secret", "password", "hmac", "sk-ant-", "bearer "):
        assert needle not in text, needle
    assert APP_ORIGIN not in text  # environment-specific values are not baked into the contract
