"""Pure worker logic: backoff with jitter, the circuit breaker, roster state and provider selection."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

import pytest
from app.core.backoff import backoff_seconds
from app.core.breaker import CircuitBreaker
from app.core.config import ConfigurationError, WorkerSettings
from app.domains.agents.activity import derive_state
from app.domains.agents.executor import completion_summary
from app.domains.agents.providers.claude import ClaudeProvider
from app.domains.agents.providers.scripted import ScriptedProvider
from app.infrastructure.models import ToolExecution
from app.worker import build_provider

NOW = datetime(2026, 12, 11, 3, 0, tzinfo=UTC)


@pytest.mark.parametrize(("attempt", "base"), [(0, 1), (1, 2), (3, 8), (5, 32), (6, 60), (20, 60)])
def test_backoff_is_exponential_capped_and_jittered(attempt: int, base: float) -> None:
    rng = random.Random(7)
    samples = [backoff_seconds(attempt, rng=rng) for _ in range(200)]
    assert all(0.5 * base <= s <= 1.5 * base for s in samples)
    assert len({round(s, 6) for s in samples}) > 100  # jitter spreads retries


def test_circuit_breaker_opens_after_consecutive_failures_and_recovers() -> None:
    breaker = CircuitBreaker(threshold=3, cooldown_seconds=60)
    breaker.failure(0)
    breaker.failure(1)
    breaker.success()  # a success resets the streak
    breaker.failure(2)
    breaker.failure(3)
    assert breaker.allow(3)
    breaker.failure(4)
    assert not breaker.allow(5)
    assert not breaker.allow(63.9)
    assert breaker.allow(64)


@pytest.mark.parametrize(
    ("kwargs", "state"),
    [
        ({"enabled": False, "paused": True, "counts": {"RUNNING": 1}}, "DISABLED"),
        ({"paused": True, "counts": {"RUNNING": 1}}, "PAUSED"),
        ({"worker_alive": False, "counts": {"RECEIVED": 1}}, "BLOCKED"),
        ({"worker_alive": False, "counts": {"WAITING_APPROVAL": 1}}, "WAITING_APPROVAL"),
        ({"counts": {"RUNNING": 1, "PLANNING": 1}}, "WORKING"),
        ({"counts": {"PLANNING": 1, "WAITING_APPROVAL": 2}}, "PLANNING"),
        ({"counts": {"WAITING_APPROVAL": 2}}, "WAITING_APPROVAL"),
        ({"last_status": "FAILED", "last_at": NOW - timedelta(minutes=59)}, "FAILED"),
        ({"last_status": "FAILED", "last_at": NOW - timedelta(minutes=61)}, "IDLE"),
        ({"worker_alive": False}, "IDLE"),
        ({}, "IDLE"),
    ],
)
def test_roster_state_reflects_real_work(kwargs: dict[str, object], state: str) -> None:
    values: dict[str, object] = {
        "enabled": True,
        "paused": False,
        "worker_alive": True,
        "counts": {},
        "last_status": None,
        "last_at": None,
        "now": NOW,
    }
    values.update(kwargs)
    assert derive_state(**values) == state  # type: ignore[arg-type]


def test_completion_summary_counts_succeeded_steps_and_flags_simulation() -> None:
    def step(name: str, status: str, output: dict[str, object] | None) -> ToolExecution:
        return ToolExecution(tool_name=name, status=status, output=output)

    summary = completion_summary(
        [
            step("create_subtask_draft", "SUCCEEDED", {"task_id": "x"}),
            step("create_subtask_draft", "SUCCEEDED", {"task_id": "y"}),
            step("send_client_message", "SUCCEEDED", {"simulated": True}),
            step("publish_social_post", "CANCELLED", None),
        ]
    )
    assert summary == (
        "Selesai: 3 langkah berhasil dieksekusi (create_subtask_draft x2, send_client_message x1). "
        "Aksi eksternal hanya disimulasikan (Phase 1)."
    )


def test_worker_builds_the_configured_provider() -> None:
    base = {
        "app_env": "test",
        "database_url": "postgresql://u:p@127.0.0.1:1/db",
        "audit_hmac_keys": "k:" + "A" * 43 + "=",
    }
    assert isinstance(build_provider(WorkerSettings(**base)), ScriptedProvider)
    claude = build_provider(
        WorkerSettings(**base, agent_provider="anthropic", anthropic_api_key="sk-ant-" + "x" * 40)
    )
    assert isinstance(claude, ClaudeProvider)
    with pytest.raises(ConfigurationError):
        build_provider(WorkerSettings(**base, agent_provider="anthropic"))
