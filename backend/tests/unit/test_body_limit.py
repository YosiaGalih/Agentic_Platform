"""``BodySizeLimitMiddleware``: one limit for every request, and exact (method, path) exceptions for the
routes that take a file (docs/phase-4/IMPLEMENTATION_PLAN.md Task 12: proofs of payment up to 5 MiB)."""

from __future__ import annotations

import httpx
import pytest
from app.core.middleware import BodySizeLimitMiddleware
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route

UPLOAD = "/api/v1/client-document-files"


async def _echo(request: Request) -> PlainTextResponse:
    return PlainTextResponse(str(len(await request.body())))


def _client(**overrides: int) -> httpx.AsyncClient:
    routes = [Route(UPLOAD, _echo, methods=["POST", "PUT"]), Route("/api/v1/tasks", _echo, methods=["POST"])]
    app = BodySizeLimitMiddleware(
        Starlette(routes=routes), max_bytes=10, overrides={("POST", UPLOAD): overrides.get("upload", 20)}
    )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_the_named_route_takes_its_own_larger_limit() -> None:
    async with _client() as client:
        at_limit = await client.post(UPLOAD, content=b"x" * 20)
        over = await client.post(UPLOAD, content=b"x" * 21)

    assert (at_limit.status_code, at_limit.text) == (200, "20")
    assert over.status_code == 413
    assert over.json()["code"] == "PAYLOAD_TOO_LARGE"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/v1/tasks"),  # another route
        ("PUT", UPLOAD),  # the same path with another method
        ("POST", UPLOAD + "/"),  # not the exact path
    ],
)
async def test_every_other_request_keeps_the_general_limit(method: str, path: str) -> None:
    async with _client() as client:
        response = await client.request(method, path, content=b"x" * 11)

    assert response.status_code == 413
    assert response.json()["code"] == "PAYLOAD_TOO_LARGE"


async def test_an_exception_still_refuses_chunked_and_invalid_lengths() -> None:
    async def chunks() -> object:
        yield b"x"

    async with _client() as client:
        chunked = await client.post(UPLOAD, content=chunks())  # type: ignore[arg-type]
        invalid = await client.post(UPLOAD, content=b"x", headers={"Content-Length": "-1"})

    assert (chunked.status_code, chunked.json()["code"]) == (411, "LENGTH_REQUIRED")
    assert invalid.status_code == 400


def test_an_exception_is_a_positive_size() -> None:
    with pytest.raises(ValueError, match="positive"):
        BodySizeLimitMiddleware(Starlette(), max_bytes=10, overrides={("POST", UPLOAD): 0})
