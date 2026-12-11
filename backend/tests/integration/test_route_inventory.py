"""Every route is authenticated except the explicit allowlist ``PUBLIC_ROUTES`` (deny by default).

The inventory comes from the OpenAPI document, so a new route is covered without editing this test.
"""

from __future__ import annotations

import re
import uuid

import pytest
from app.api.deps import PUBLIC_ROUTES

from tests.conftest import Harness

_PARAM = re.compile(r"\{[^}]+\}")
_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}


def _operations(harness: Harness) -> list[tuple[str, str]]:
    paths = harness.app.openapi()["paths"]
    return sorted(
        (method.upper(), path)
        for path, item in paths.items()
        for method in item
        if method.upper() in _METHODS
    )


async def test_public_routes_exist(harness: Harness) -> None:
    assert set(_operations(harness)) >= PUBLIC_ROUTES


async def test_inventory_is_not_trivially_small(harness: Harness) -> None:
    protected = [op for op in _operations(harness) if op not in PUBLIC_ROUTES]
    assert len(protected) >= 15, protected


@pytest.mark.parametrize("with_unknown_cookie", [False, True])
async def test_every_other_route_requires_a_session(harness: Harness, with_unknown_cookie: bool) -> None:
    client = harness.client()
    if with_unknown_cookie:
        client.cookies.set("__Host-session", "A" * 43)
    failures = []
    for method, path in _operations(harness):
        if (method, path) in PUBLIC_ROUTES:
            continue
        url = _PARAM.sub(lambda _: str(uuid.uuid4()), path)
        kwargs = {"json": {}} if method in {"POST", "PUT", "PATCH"} else {}
        response = await client.request(method, url, **kwargs)
        # A cookie without the matching CSRF token is refused before authentication.
        unsafe_with_cookie = with_unknown_cookie and method != "GET"
        expected = (403, "CSRF_FAILED") if unsafe_with_cookie else (401, "AUTH_REQUIRED")
        if (response.status_code, response.json().get("code")) != expected:
            failures.append((method, path, response.status_code, response.text[:120]))
    assert failures == []


async def test_public_routes_answer_without_a_session(harness: Harness) -> None:
    client = harness.client()
    for method, path in sorted(PUBLIC_ROUTES):
        response = await client.request(method, path)
        assert response.status_code != 401, (method, path)
