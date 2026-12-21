"""Phase 2 settings: media limits may only be lowered, storage settings fail closed, media worker defaults."""

from __future__ import annotations

import base64
from typing import Any

import pytest
from app.container import object_storage
from app.core.config import ConfigurationError, MediaWorkerSettings, Settings, storage_credentials_pair
from app.domains.media.limits import GIB, MIB, MediaLimits
from app.main import create_app

STRONG_KEY = base64.b64encode(b"x" * 32).decode()
STORAGE_SECRET = "Storage-Secret-4b7d9e2f1a"


def _api(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "app_env": "production",
        "app_base_url": "https://office.kopibukatutup.id",
        "allowed_hosts": ["office.kopibukatutup.id"],
        "database_url": "postgresql://kbt_app:Db-Password-7f3c9a1e55@db.internal:5432/kbt?sslmode=verify-full",
        "redis_url": "rediss://:Redis-Password-12345678@cache.internal:6380/0",
        "oidc_issuer": "https://login.kopibukatutup.id",
        "oidc_client_id": "kbt-office",
        "oidc_client_secret": "oidc-client-secret-9a8b7c6d5e",
        "audit_hmac_keys": f"k2026:{STRONG_KEY}",
        "storage_endpoint_url": "https://storage.internal",
        "storage_credentials": f"kbt-api:{STORAGE_SECRET}",
    }
    values.update(overrides)
    return Settings(**values)


def _media_worker(**overrides: Any) -> MediaWorkerSettings:
    values: dict[str, Any] = {
        "app_env": "local",
        "database_url": "postgresql://kbt_media:local@postgres:5432/kbt",
        "audit_hmac_keys": f"k1:{STRONG_KEY}",
        "storage_endpoint_url": "http://storage:7070",
        "storage_credentials": "kbt-media:local-storage-secret",
    }
    values.update(overrides)
    return MediaWorkerSettings(**values)


def test_production_api_with_storage_is_valid() -> None:
    settings = _api()
    assert settings.problems() == []
    assert settings.storage_problems() == []


def test_media_limits_default_to_the_design_ceilings() -> None:
    limits = _api().media_limits
    assert limits == MediaLimits()
    assert (limits.video_max_bytes, limits.image_max_bytes, limits.audio_max_bytes) == (
        2 * GIB - 3,  # the largest file ClamAV 1.5 scans
        50 * MIB,
        200 * MIB,
    )
    assert (limits.video_max_seconds, limits.audio_max_seconds) == (600, 900)
    assert limits.render_max_input_bytes == 8 * GIB


def test_media_limits_may_be_lowered() -> None:
    settings = _api(media_max_video_bytes=512 * MIB, media_max_video_seconds=120)
    assert settings.problems() == []
    assert settings.media_limits.video_max_bytes == 512 * MIB
    assert settings.media_limits.video_max_seconds == 120


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("media_max_video_bytes", 2 * GIB),
        ("media_max_video_bytes", 2 * GIB + 1),
        ("media_max_image_bytes", 50 * MIB + 1),
        ("media_max_audio_bytes", 200 * MIB + 1),
        ("media_max_video_seconds", 601),
        ("media_max_audio_seconds", 901),
        ("media_render_max_input_bytes", 8 * GIB + 1),
        ("media_max_video_bytes", 0),
    ],
)
def test_media_limits_may_not_be_raised_or_disabled(field: str, value: int) -> None:
    problems = _api(**{field: value}).problems()
    assert any(field.upper() in p for p in problems), problems


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"storage_credentials": ""}, "STORAGE_CREDENTIALS"),
        ({"storage_credentials": "no-separator-at-all"}, "STORAGE_CREDENTIALS"),
        ({"storage_credentials": ":secret-without-key-1234"}, "STORAGE_CREDENTIALS"),
        ({"storage_credentials": "kbt-api:changeme-please-123"}, "placeholder"),
        ({"storage_credentials": "kbt-api:short"}, "at least 16"),
        ({"storage_endpoint_url": "http://storage.internal"}, "https"),
        ({"storage_endpoint_url": "storage.internal"}, "STORAGE_ENDPOINT_URL"),
        ({"storage_endpoint_url": "https://storage.internal/bucket"}, "STORAGE_ENDPOINT_URL"),
        ({"storage_credentials": None}, "STORAGE_CREDENTIALS"),
        ({"storage_endpoint_url": None}, "STORAGE_ENDPOINT_URL"),
        ({"signed_url_ttl_seconds": 301}, "SIGNED_URL_TTL_SECONDS"),
        ({"upload_url_ttl_seconds": 3600}, "UPLOAD_URL_TTL_SECONDS"),
        ({"upload_intent_ttl_seconds": 7 * 86_400}, "UPLOAD_INTENT_TTL_SECONDS"),
        ({"media_url_rate_limit_per_hour": 0}, "MEDIA_URL_RATE_LIMIT_PER_HOUR"),
        ({"upload_intents_per_user_per_hour": 0}, "UPLOAD_INTENTS_PER_USER_PER_HOUR"),
        ({"upload_intents_per_user_per_hour": 1001}, "UPLOAD_INTENTS_PER_USER_PER_HOUR"),
        ({"client_proof_uploads_per_user_per_hour": 0}, "CLIENT_PROOF_UPLOADS_PER_USER_PER_HOUR"),
        ({"client_proof_uploads_per_user_per_hour": 1001}, "CLIENT_PROOF_UPLOADS_PER_USER_PER_HOUR"),
        ({"delivery_redeem_rate_limit_per_ip": 0}, "DELIVERY_REDEEM_RATE_LIMIT_PER_IP"),
        ({"delivery_redeem_rate_limit_per_ip": 301}, "DELIVERY_REDEEM_RATE_LIMIT_PER_IP"),
        ({"delivery_redeem_rate_limit_per_link": 0}, "DELIVERY_REDEEM_RATE_LIMIT_PER_LINK"),
        ({"delivery_redeem_rate_limit_per_link": 301}, "DELIVERY_REDEEM_RATE_LIMIT_PER_LINK"),
    ],
)
def test_unsafe_storage_and_url_settings_are_rejected(overrides: dict[str, Any], expected: str) -> None:
    problems = _api(**overrides).problems()
    assert any(expected in p for p in problems), problems


def test_storage_is_optional_for_the_cli_but_reported_for_the_api() -> None:
    settings = _api(storage_endpoint_url=None, storage_credentials=None)
    assert settings.problems() == []  # the CLI and the migration job need no storage
    assert settings.storage_problems()  # the API refuses to serve without it


@pytest.mark.parametrize(
    "overrides",
    [
        {"storage_endpoint_url": None, "storage_credentials": None},
        {"storage_credentials": None},
        {"storage_credentials": "kbt-api:short"},
    ],
)
def test_the_api_refuses_to_start_without_usable_storage(overrides: dict[str, Any]) -> None:
    settings = _api(**overrides)
    with pytest.raises(ConfigurationError, match="STORAGE_"):
        create_app(settings)
    with pytest.raises(ConfigurationError, match="STORAGE_"):
        object_storage(settings)


def test_the_api_signs_urls_for_the_public_origin() -> None:
    storage = object_storage(_api())
    url = storage.presign_put("kbt-incoming", "intent-1", size=1, content_type="video/mp4", expires_in=60)
    assert url.startswith("https://office.kopibukatutup.id/kbt-incoming/intent-1?")
    assert STORAGE_SECRET not in url


def test_storage_secret_never_appears_in_problems_or_repr() -> None:
    settings = _api(storage_endpoint_url="ftp://x", storage_credentials=f"kbt-api:{STORAGE_SECRET}")
    with pytest.raises(ConfigurationError) as excinfo:
        settings.ensure_valid()
    rendered = str(excinfo.value) + repr(settings) + repr(excinfo.value.problems)
    assert STORAGE_SECRET not in rendered


def test_storage_credentials_pair_splits_on_the_first_colon() -> None:
    settings = _api(storage_credentials="kbt-api:se:cret-with-colon-123")
    assert settings.storage_credentials is not None
    assert storage_credentials_pair(settings.storage_credentials) == ("kbt-api", "se:cret-with-colon-123")


def test_media_worker_is_valid_with_defaults() -> None:
    settings = _media_worker().ensure_valid()
    assert (settings.clamd_host, settings.clamd_port) == ("clamav", 3310)
    assert settings.clamav_max_signature_age_days == 7
    assert settings.media_spool_dir == "/spool"
    assert settings.media_job_lease_seconds == 600
    assert settings.media_sandbox_timeout_seconds == 3600
    assert settings.clamd_timeout_seconds == 900  # longer than clamd's MaxScanTime (600 s)
    # Section 15: incoming 24 hours, quarantine 30 days, delivery downloads one year; purge every hour.
    assert settings.media_incoming_retention_hours == 24
    assert settings.media_quarantine_retention_days == 30
    assert settings.delivery_download_retention_days == 365
    assert settings.media_purge_interval_seconds == 3600


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"storage_credentials": "missing-separator"}, "STORAGE_CREDENTIALS"),
        ({"clamd_port": 0}, "CLAMD_PORT"),
        ({"clamav_max_signature_age_days": 365}, "CLAMAV_MAX_SIGNATURE_AGE_DAYS"),
        ({"media_spool_dir": "spool"}, "MEDIA_SPOOL_DIR"),
        ({"media_job_lease_seconds": 30}, "MEDIA_JOB_LEASE_SECONDS"),
        ({"media_sandbox_timeout_seconds": 10}, "MEDIA_SANDBOX_TIMEOUT_SECONDS"),
        ({"media_poll_interval_seconds": 0}, "MEDIA_POLL_INTERVAL_SECONDS"),
        ({"media_max_audio_seconds": 1000}, "MEDIA_MAX_AUDIO_SECONDS"),
        ({"media_purge_interval_seconds": 10}, "MEDIA_PURGE_INTERVAL_SECONDS"),
        ({"media_incoming_retention_hours": 0}, "MEDIA_INCOMING_RETENTION_HOURS"),
        ({"media_quarantine_retention_days": 0}, "MEDIA_QUARANTINE_RETENTION_DAYS"),
        ({"delivery_download_retention_days": 7}, "DELIVERY_DOWNLOAD_RETENTION_DAYS"),
    ],
)
def test_media_worker_rejects_unsafe_values(overrides: dict[str, Any], expected: str) -> None:
    problems = _media_worker(**overrides).problems()
    assert any(expected in p for p in problems), problems


def test_media_worker_in_production_requires_tls_storage_and_strong_secrets() -> None:
    problems = _media_worker(
        app_env="production",
        database_url="postgresql://kbt_media:Db-Password-7f3c9a1e55@db.internal/kbt?sslmode=verify-full",
        storage_credentials="kbt-media:short",
    ).problems()
    assert any("https" in p for p in problems), problems
    assert any("at least 16" in p for p in problems), problems
