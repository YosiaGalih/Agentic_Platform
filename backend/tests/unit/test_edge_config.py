"""The edge writes the whole request line into its error messages: what somebody typed must not be in it."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / "infra/edge/kbt-routes.conf"
OPENAPI = ROOT / "api/openapi.v1.json"


def test_a_watcher_outside_reaches_readiness_and_nothing_else_of_the_probes() -> None:
    assert re.search(r"location = /readyz \{[^{}]*proxy_pass http://kbt_api;", CONFIG.read_text())
    assert "healthz" not in CONFIG.read_text()


def _typed_routes() -> list[str]:
    paths = json.loads(OPENAPI.read_text())["paths"]
    return [
        path
        for path, methods in paths.items()
        for one in methods.get("get", {}).get("parameters", [])
        if (one["in"], one["name"]) == ("query", "q")
    ]


def _quiet_locations() -> list[re.Pattern[str]]:
    """The locations whose errors are not logged, as patterns over the whole path."""
    found = re.findall(r"location (=|~) (\S+) \{([^{}]*)\}", CONFIG.read_text())
    return [
        re.compile(path if how == "~" else f"^{re.escape(path)}$")
        for how, path, body in found
        if "error_log /dev/stderr crit;" in body
    ]


def test_no_route_that_takes_typed_words_is_in_the_error_log_of_the_edge() -> None:
    quiet = _quiet_locations()
    routes = _typed_routes()
    assert "/api/v1/search" in routes
    for path in [*routes, "/search", "/api/v1/auth/callback"]:
        assert any(pattern.search(path) for pattern in quiet), path
    assert not any(pattern.search("/api/v1/tasks") for pattern in quiet)
