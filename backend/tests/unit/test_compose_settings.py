"""Settings that more than one process reads must be the same in all of them (docker-compose.yml).

The scheduler counts the day's AI spending against the workspace budget before it starts a run, the API shows
that budget and the worker enforces it. A process left on its default would warn about the wrong amount or
hold automations back while there is money left."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

COMPOSE = Path(__file__).resolve().parents[3] / "docker-compose.yml"

SHARED = {
    "AGENT_DAILY_BUDGET_USD": ("${AGENT_DAILY_BUDGET_USD:-5.00}", ("api", "worker", "scheduler")),
    "AGENT_RUN_BUDGET_USD": ("${AGENT_RUN_BUDGET_USD:-1.00}", ("api", "worker", "scheduler")),
    "AGENT_EVAL_DAILY_BUDGET_USD": ("${AGENT_EVAL_DAILY_BUDGET_USD:-0}", ("api", "worker")),
}


@pytest.fixture(scope="module")
def services() -> dict[str, Any]:
    found: dict[str, Any] = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]
    return found


@pytest.mark.parametrize("name", SHARED)
def test_every_process_gets_the_same_budget(services: dict[str, Any], name: str) -> None:
    value, readers = SHARED[name]
    assert {service: services[service]["environment"].get(name) for service in readers} == dict.fromkeys(
        readers, value
    )
