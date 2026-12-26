"""Configuration validation fails closed in staging/production and never echoes secret values."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest
from app.core.config import ConfigurationError, SchedulerSettings, Settings, load_scheduler_settings

STRONG_KEY = base64.b64encode(b"x" * 32).decode()
SECRET_DB_PASSWORD = "Db-Password-7f3c9a1e55"
SECRET_CLIENT = "oidc-client-secret-9a8b7c6d5e"


def _production(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "app_env": "production",
        "app_base_url": "https://office.kopibukatutup.id",
        "allowed_hosts": ["office.kopibukatutup.id"],
        "database_url": f"postgresql://kbt_app:{SECRET_DB_PASSWORD}@db.internal:5432/kbt?sslmode=verify-full",
        "redis_url": "rediss://:Redis-Password-12345678@cache.internal:6380/0",
        "oidc_issuer": "https://login.kopibukatutup.id",
        "oidc_client_id": "kbt-office",
        "oidc_client_secret": SECRET_CLIENT,
        "audit_hmac_keys": f"k2026:{STRONG_KEY}",
    }
    values.update(overrides)
    return Settings(**values)


def test_valid_production_configuration_passes() -> None:
    assert _production().problems() == []


@pytest.mark.parametrize(
    ("override", "expected"),
    [
        ({"app_base_url": "http://office.kopibukatutup.id"}, "APP_BASE_URL must use https"),
        ({"oidc_issuer": "http://localhost:9000"}, "OIDC_ISSUER"),
        ({"oidc_issuer": "https://dev-idp"}, "OIDC_ISSUER"),
        ({"database_url": f"postgresql://kbt_app:{SECRET_DB_PASSWORD}@db.internal/kbt"}, "TLS"),
        ({"redis_url": "redis://:Redis-Password-12345678@cache.internal:6379/0"}, "rediss://"),
        ({"oidc_client_secret": "changeme-please-123"}, "placeholder"),
        ({"oidc_client_secret": "short"}, "at least 16"),
        ({"database_url": "postgresql://kbt_app:short@db.internal/kbt?sslmode=require"}, "at least 16"),
        ({"audit_hmac_keys": "k1:" + base64.b64encode(b"short").decode()}, "AUDIT_HMAC_KEYS"),
        ({"allowed_hosts": ["*"]}, "ALLOWED_HOSTS"),
        ({"enable_api_docs": True}, "ENABLE_API_DOCS"),
        ({"oidc_allowed_algorithms": ["RS256", "HS256"]}, "OIDC_ALLOWED_ALGORITHMS"),
        ({"oidc_allowed_algorithms": ["none"]}, "OIDC_ALLOWED_ALGORITHMS"),
        ({"oidc_scopes": "email profile"}, "openid"),
        ({"oidc_discovery_url": "https://evil.example.net/.well-known/openid-configuration"}, "DISCOVERY"),
        ({"session_idle_timeout_seconds": 999_999}, "SESSION_IDLE_TIMEOUT"),
    ],
)
def test_hardened_environment_rejects_unsafe_values(override: dict[str, Any], expected: str) -> None:
    problems = _production(**override).problems()
    assert any(expected in p for p in problems), problems


def test_problems_never_contain_secret_values() -> None:
    settings = _production(
        app_base_url="http://insecure",
        database_url=f"postgresql://kbt_app:{SECRET_DB_PASSWORD}@db.internal/kbt",
        oidc_client_secret="changeme-" + SECRET_CLIENT,
    )
    with pytest.raises(ConfigurationError) as excinfo:
        settings.ensure_valid()
    rendered = str(excinfo.value) + repr(excinfo.value.problems)
    assert SECRET_DB_PASSWORD not in rendered
    assert SECRET_CLIENT not in rendered
    assert SECRET_DB_PASSWORD not in repr(settings)
    assert SECRET_CLIENT not in repr(settings)


def test_local_environment_allows_dev_identity_provider() -> None:
    settings = _production(
        app_env="local",
        app_base_url="http://localhost:3000",
        oidc_issuer="http://localhost:9000",
        database_url="postgresql://kbt_app:local@postgres:5432/kbt",
        redis_url="redis://:local@redis:6379/0",
        oidc_client_secret="local-dev-secret",
    )
    assert settings.problems() == []
    assert settings.docs_enabled is True


def test_dev_identity_provider_rejected_outside_local_and_test() -> None:
    problems = _production(app_env="development", oidc_issuer="http://localhost:9000").problems()
    assert any("local/dev identity provider" in p for p in problems)


def test_docs_disabled_by_default_in_production() -> None:
    assert _production().docs_enabled is False


def test_issuer_is_not_normalised() -> None:
    settings = _production(oidc_issuer="https://tenant.eu.auth0.com/")
    assert settings.oidc_issuer == "https://tenant.eu.auth0.com/"
    assert settings.effective_discovery_url == "https://tenant.eu.auth0.com/.well-known/openid-configuration"


def test_secrets_are_loaded_from_secret_files(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import load_settings

    (tmp_path / "database_url").write_text("postgresql://kbt_app:from-file-password@db/kbt\n")
    (tmp_path / "redis_url").write_text("redis://redis:6379/0")
    (tmp_path / "oidc_client_secret").write_text("file-secret")
    (tmp_path / "audit_hmac_keys").write_text(f"k1:{STRONG_KEY}")
    monkeypatch.setenv("KBT_SECRETS_DIR", str(tmp_path))
    monkeypatch.setenv("OIDC_ISSUER", "http://localhost:9000")
    monkeypatch.setenv("OIDC_CLIENT_ID", "kbt-office")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    settings = load_settings()
    assert settings.database_url.get_secret_value() == "postgresql://kbt_app:from-file-password@db/kbt"
    assert settings.oidc_client_secret.get_secret_value() == "file-secret"


# ---------------------------------------------------------------------- the scheduler
def _scheduler(**overrides: Any) -> SchedulerSettings:
    values: dict[str, Any] = {
        "app_env": "production",
        "database_url": f"postgresql://kbt_scheduler:{SECRET_DB_PASSWORD}@db.internal/kbt?sslmode=verify-full",
        "audit_hmac_keys": f"k2026:{STRONG_KEY}",
    }
    return SchedulerSettings(**(values | overrides))


def test_the_scheduler_needs_a_database_and_an_audit_key_only() -> None:
    assert _scheduler().problems() == []


@pytest.mark.parametrize(
    ("override", "expected"),
    [
        ({"anthropic_api_key": "sk-ant-" + "x" * 40}, "ANTHROPIC_API_KEY"),
        ({"agent_provider": "anthropic"}, "AGENT_PROVIDER"),
        ({"agent_provider": "scripted"}, "AGENT_PROVIDER"),
    ],
)
def test_the_scheduler_refuses_an_ai_key_or_a_provider_setting(
    override: dict[str, Any], expected: str
) -> None:
    with pytest.raises(ConfigurationError) as refused:
        _scheduler(**override).ensure_valid()
    [problem] = refused.value.problems
    assert expected in problem
    assert "xxxx" not in problem


def test_a_key_file_among_the_secrets_is_refused_as_well(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "database_url").write_text("postgresql://kbt_scheduler:local-only@postgres/kbt")
    (tmp_path / "audit_hmac_keys").write_text(f"k2026:{STRONG_KEY}")
    monkeypatch.setenv("KBT_SECRETS_DIR", str(tmp_path))
    assert load_scheduler_settings().problems() == []
    (tmp_path / "anthropic_api_key").write_text("sk-ant-" + "x" * 40)
    assert any("ANTHROPIC_API_KEY" in problem for problem in load_scheduler_settings().problems())
