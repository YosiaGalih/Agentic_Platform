"""Open-redirect defence for the post-login destination."""

from __future__ import annotations

import pytest
from app.domains.identity.login import sanitize_return_to


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "https://evil.example.com/",
        "//evil.example.com",
        "/\\evil.example.com",
        "\\\\evil.example.com",
        "/\t/evil.example.com",
        "/%0d%0aSet-Cookie:x=y".replace("%0d%0a", "\r\n"),
        "javascript:alert(1)",
        "evil.example.com",
        "/" + "a" * 600,
        "/caf\u00e9",
        "/api/v1/auth/logout",
        "/login",
        "/login?error=x",
    ],
)
def test_unsafe_return_to_falls_back_to_root(value: str | None) -> None:
    assert sanitize_return_to(value) == "/"


@pytest.mark.parametrize(
    "value", ["/", "/tasks", "/tasks?business_unit_id=abc&status=DRAFT", "/settings/users#x"]
)
def test_same_origin_paths_are_kept(value: str) -> None:
    assert sanitize_return_to(value) == value
