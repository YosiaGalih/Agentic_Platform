"""AI settings: limits and budgets are validated, the scripted simulator is refused in production, and
only the worker can hold the Anthropic API key (never echoed back)."""

from __future__ import annotations

import base64
from decimal import Decimal
from typing import Any

import pytest
from app.core.config import ConfigurationError, Settings, WorkerSettings

STRONG_KEY = base64.b64encode(b"x" * 32).decode()
DB_PASSWORD = "Db-Password-7f3c9a1e55"
ANTHROPIC_KEY = "sk-ant-api03-" + "Q7v" * 20


def _common(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "app_env": "production",
        "database_url": f"postgresql://kbt_app:{DB_PASSWORD}@db.internal:5432/kbt?sslmode=verify-full",
        "audit_hmac_keys": f"k2026:{STRONG_KEY}",
    }
    values.update(overrides)
    return values


def _api(**overrides: Any) -> Settings:
    return Settings(
        **_common(
            app_base_url="https://office.kopibukatutup.id",
            allowed_hosts=["office.kopibukatutup.id"],
            redis_url="rediss://:Redis-Password-12345678@cache.internal:6380/0",
            oidc_issuer="https://login.kopibukatutup.id",
            oidc_client_id="kbt-office",
            oidc_client_secret="oidc-client-secret-9a8b7c6d5e",
            **overrides,
        )
    )


def _worker(**overrides: Any) -> WorkerSettings:
    values = {"agent_provider": "anthropic", "anthropic_api_key": ANTHROPIC_KEY} | overrides
    return WorkerSettings(**_common(**values))


def test_defaults_match_the_approved_budget_and_model() -> None:
    settings = _api()
    assert settings.problems() == []
    assert settings.agent_daily_budget_usd == Decimal("5.00")
    assert settings.agent_run_budget_usd == Decimal("1.00")
    assert settings.agent_eval_daily_budget_usd == Decimal("0")  # real-model evaluations are off by default
    assert settings.video_version_budget_usd == Decimal("5.00")
    assert settings.video_daily_budget_usd == Decimal("8.00")
    assert (settings.video_versions_per_user_per_hour, settings.video_request_timeout_seconds) == (10, 1200)
    assert (settings.video_model_id, settings.video_effort) == (settings.agent_model_planner, "medium")
    assert _api(video_model="claude-sonnet-5-5").video_model_id == "claude-sonnet-5-5"
    assert settings.agent_budget_utc_offset_minutes == 420
    assert (settings.agent_model_planner, settings.agent_effort) == ("claude-opus-5-5", "medium")
    assert settings.agent_refusal_fallback is True
    assert isinstance(settings.agent_daily_budget_usd, Decimal)


@pytest.mark.parametrize(
    ("override", "expected"),
    [
        ({"agent_model_planner": "gpt-4o"}, "AGENT_MODEL_PLANNER"),
        ({"agent_model_planner": "claude-opus-5-5; rm -rf /"}, "AGENT_MODEL_PLANNER"),
        ({"agent_max_output_tokens": 100}, "AGENT_MAX_OUTPUT_TOKENS"),
        ({"agent_request_timeout_seconds": 1}, "AGENT_REQUEST_TIMEOUT_SECONDS"),
        ({"agent_daily_budget_usd": "0"}, "must be positive"),
        ({"agent_run_budget_usd": "-1"}, "must be positive"),
        ({"agent_run_budget_usd": "6"}, "must not exceed AGENT_DAILY_BUDGET_USD"),
        ({"agent_eval_daily_budget_usd": "-0.01"}, "AGENT_EVAL_DAILY_BUDGET_USD must be between 0 and 100"),
        ({"agent_eval_daily_budget_usd": "100.01"}, "AGENT_EVAL_DAILY_BUDGET_USD must be between 0 and 100"),
        ({"video_model": "gpt-4o"}, "VIDEO_MODEL"),
        ({"video_version_budget_usd": "0"}, "VIDEO_VERSION_BUDGET_USD must be positive"),
        ({"video_version_budget_usd": "8.01"}, "at most VIDEO_DAILY_BUDGET_USD"),
        ({"video_daily_budget_usd": "100.01"}, "which is at most 100"),
        ({"video_versions_per_user_per_hour": 0}, "VIDEO_VERSIONS_PER_USER_PER_HOUR"),
        ({"video_versions_per_user_per_hour": 101}, "VIDEO_VERSIONS_PER_USER_PER_HOUR"),
        ({"video_request_timeout_seconds": 59}, "VIDEO_REQUEST_TIMEOUT_SECONDS"),
        ({"video_request_timeout_seconds": 1801}, "VIDEO_REQUEST_TIMEOUT_SECONDS"),
        ({"agent_budget_utc_offset_minutes": 900}, "AGENT_BUDGET_UTC_OFFSET_MINUTES"),
        ({"agent_runs_per_user_per_hour": 0}, "AGENT_RUNS_PER_USER_PER_HOUR"),
        ({"agent_job_max_attempts": 0}, "AGENT_JOB_MAX_ATTEMPTS must be between 1 and 10"),
        ({"agent_job_max_attempts": 11}, "AGENT_JOB_MAX_ATTEMPTS must be between 1 and 10"),
        ({"agent_approval_ttl_seconds": 60}, "AGENT_APPROVAL_TTL_SECONDS"),
    ],
)
def test_agent_limits_are_validated(override: dict[str, Any], expected: str) -> None:
    problems = _api(**override).problems()
    assert any(expected in p for p in problems), problems


def test_the_api_process_never_loads_the_anthropic_key() -> None:
    settings = _api(anthropic_api_key=ANTHROPIC_KEY, agent_provider="anthropic")
    assert not hasattr(settings, "anthropic_api_key")
    assert ANTHROPIC_KEY not in repr(settings)


def test_valid_production_worker() -> None:
    assert _worker().problems() == []


@pytest.mark.parametrize(
    ("override", "expected"),
    [
        ({"agent_provider": "scripted", "anthropic_api_key": None}, "AGENT_PROVIDER=scripted"),
        ({"anthropic_api_key": None}, "ANTHROPIC_API_KEY (secret file anthropic_api_key) is required"),
        ({"anthropic_api_key": "short"}, "ANTHROPIC_API_KEY must be at least"),
        ({"anthropic_api_key": "changeme-changeme-changeme"}, "ANTHROPIC_API_KEY looks like a placeholder"),
        ({"worker_job_lease_seconds": 100}, "WORKER_JOB_LEASE_SECONDS"),
        ({"worker_job_lease_seconds": 7200}, "WORKER_JOB_LEASE_SECONDS"),
        ({"worker_poll_interval_seconds": 0}, "WORKER_POLL_INTERVAL_SECONDS"),
    ],
)
def test_worker_configuration_fails_closed(override: dict[str, Any], expected: str) -> None:
    problems = _worker(**override).problems()
    assert any(expected in p for p in problems), problems


def test_scripted_worker_is_allowed_locally_without_a_key() -> None:
    local = WorkerSettings(
        app_env="local",
        database_url="postgresql://kbt_app:pw@127.0.0.1:5432/kbt",
        audit_hmac_keys=f"k2026:{STRONG_KEY}",
    )
    assert local.agent_provider == "scripted"
    assert local.problems() == []


def test_worker_problems_never_echo_the_key() -> None:
    settings = _worker(worker_job_lease_seconds=10, anthropic_api_key=ANTHROPIC_KEY + " changeme")
    with pytest.raises(ConfigurationError) as excinfo:
        settings.ensure_valid()
    rendered = str(excinfo.value) + repr(excinfo.value.problems) + repr(settings)
    assert ANTHROPIC_KEY not in rendered
