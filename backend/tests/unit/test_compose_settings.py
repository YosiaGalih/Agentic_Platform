"""Settings of the local stack (docker-compose.yml) that a mistake would hide.

Settings that more than one process reads must be the same in all of them.
The scheduler counts the day's AI spending against the workspace budget before it starts a run, the API shows
that budget and the worker enforces it. A process left on its default would warn about the wrong amount or
hold automations back while there is money left."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from app.core.config import Settings

COMPOSE = Path(__file__).resolve().parents[3] / "docker-compose.yml"

SHARED = {
    "AGENT_DAILY_BUDGET_USD": ("${AGENT_DAILY_BUDGET_USD:-5.00}", ("api", "worker", "scheduler")),
    "AGENT_RUN_BUDGET_USD": ("${AGENT_RUN_BUDGET_USD:-1.00}", ("api", "worker", "scheduler")),
    "AGENT_EVAL_DAILY_BUDGET_USD": ("${AGENT_EVAL_DAILY_BUDGET_USD:-0}", ("api", "worker")),
    "VIDEO_DAILY_BUDGET_USD": ("${VIDEO_DAILY_BUDGET_USD:-8.00}", ("api", "worker")),
    "VIDEO_VERSION_BUDGET_USD": ("${VIDEO_VERSION_BUDGET_USD:-5.00}", ("api", "worker")),
    "VIDEO_MODEL": ("${VIDEO_MODEL:-}", ("api", "worker")),
    "VIDEO_REQUEST_TIMEOUT_SECONDS": ("${VIDEO_REQUEST_TIMEOUT_SECONDS:-1200}", ("worker",)),
}


@pytest.fixture(scope="module")
def services() -> dict[str, Any]:
    found: dict[str, Any] = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]
    return found


@pytest.mark.parametrize("name", SHARED)
def test_every_process_gets_the_same_value(services: dict[str, Any], name: str) -> None:
    value, readers = SHARED[name]
    assert {service: services[service]["environment"].get(name) for service in readers} == dict.fromkeys(
        readers, value
    )


def test_only_the_local_stack_has_the_wide_request_limit(services: dict[str, Any]) -> None:
    """The end-to-end suite comes from one address and passes 600 requests a minute on a fast machine: the
    pages then show "too many requests" and the suite fails. A server keeps the strict default."""
    assert Settings.model_fields["rate_limit_api_per_minute_per_ip"].default == 600
    api = services["api"]["environment"]
    assert api["RATE_LIMIT_API_PER_MINUTE_PER_IP"] == "${RATE_LIMIT_API_PER_MINUTE_PER_IP:-6000}"
