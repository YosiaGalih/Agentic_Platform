"""Application settings with fail-closed validation.

Non-secret settings come from environment variables. Secrets come from files in
``KBT_SECRETS_DIR`` (Docker/Kubernetes secrets, one file per field name, e.g.
``/run/secrets/database_url``) or from environment variables injected by a secret manager.
The application never reads ``.env`` files.
"""

from __future__ import annotations

import os
import re
from decimal import Decimal
from enum import StrEnum
from functools import cached_property
from typing import Annotated, Any, Literal
from urllib.parse import parse_qs, urlsplit

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.core.secrets import Keyring, SecretFormatError, dsn_password, looks_like_placeholder
from app.domains.media import limits as media

SAFE_JWS_ALGORITHMS = frozenset(
    {"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"}
)
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0", "dev-idp"})  # noqa: S104  # nosec B104
_RESERVED_TEST_SUFFIXES = (".localhost", ".local", ".test", ".invalid", ".example")
_TLS_SSL_VALUES = frozenset({"require", "verify-ca", "verify-full", "true"})
MIN_SECRET_LENGTH = 16
_REALM_ISSUER = re.compile(r"^https?://[^/]+/realms/([a-z0-9][a-z0-9-]{0,39})$")
_MODEL_ID = re.compile(r"^claude-[a-z0-9][a-z0-9.-]{1,60}$")


class AppEnv(StrEnum):
    LOCAL = "local"
    TEST = "test"
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"

    @property
    def is_hardened(self) -> bool:
        return self in (AppEnv.STAGING, AppEnv.PRODUCTION)

    @property
    def allows_dev_tooling(self) -> bool:
        return self in (AppEnv.LOCAL, AppEnv.TEST)


class ConfigurationError(RuntimeError):
    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("Invalid configuration:\n- " + "\n- ".join(problems))


def _split_csv(value: Any) -> Any:
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return value


class BaseAppSettings(BaseSettings):
    """Settings shared by the API and the agent worker (database, audit, AI limits)."""

    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore", frozen=True)

    # --- application
    app_env: AppEnv = AppEnv.LOCAL
    log_level: str = "INFO"
    log_json: bool = True

    # --- database (secret)
    database_url: SecretStr
    db_runtime_role: str = "kbt_app"
    db_pool_size: int = 10
    db_max_overflow: int = 5
    db_statement_timeout_ms: int = 15_000

    # --- audit (secret)
    audit_hmac_keys: SecretStr

    # --- AI agents (docs/phase-1/DESIGN.md section 8). Money is Decimal USD, never float.
    # False where no worker with a key is installed (the server package without a key): nothing is asked of an
    # AI that would never answer.
    ai_installed: bool = True
    agent_model_planner: str = "claude-opus-5-5"
    agent_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    agent_max_output_tokens: int = 8000
    agent_request_timeout_seconds: float = 120.0
    agent_refusal_fallback: bool = True
    agent_daily_budget_usd: Decimal = Decimal("5.00")
    agent_run_budget_usd: Decimal = Decimal("1.00")
    # Real-model evaluations have a daily budget of their own, for all of them together; 0 keeps them off.
    agent_eval_daily_budget_usd: Decimal = Decimal("0")
    agent_budget_utc_offset_minutes: int = 420  # WIB (Asia/Jakarta, no daylight saving time)
    agent_runs_per_user_per_hour: int = 20
    agent_approval_ttl_seconds: int = 86_400
    agent_job_max_attempts: int = 3  # worker claims per job before it is dead-lettered (run FAILED)

    # --- video generation (docs/phase-7/DESIGN.md section 7): a budget apart from the agents' and the
    # evaluations'.
    video_version_budget_usd: Decimal = Decimal("5.00")
    video_daily_budget_usd: Decimal = Decimal("8.00")
    video_versions_per_user_per_hour: int = 10
    video_model: str = ""  # empty: the planner's model
    video_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    video_request_timeout_seconds: float = 1200.0

    # --- media limits (docs/phase-2/DESIGN.md section 6). The defaults are ceilings: lower only.
    media_max_video_bytes: int = media.MAX_VIDEO_BYTES
    media_max_image_bytes: int = media.MAX_IMAGE_BYTES
    media_max_audio_bytes: int = media.MAX_AUDIO_BYTES
    media_max_video_seconds: int = media.MAX_VIDEO_SECONDS
    media_max_audio_seconds: int = media.MAX_AUDIO_SECONDS
    media_render_max_input_bytes: int = media.MAX_RENDER_INPUT_BYTES

    @property
    def media_limits(self) -> media.MediaLimits:
        return media.MediaLimits(
            video_max_bytes=self.media_max_video_bytes,
            video_max_seconds=self.media_max_video_seconds,
            image_max_bytes=self.media_max_image_bytes,
            audio_max_bytes=self.media_max_audio_bytes,
            audio_max_seconds=self.media_max_audio_seconds,
            render_max_input_bytes=self.media_render_max_input_bytes,
        )

    @property
    def video_model_id(self) -> str:
        return self.video_model or self.agent_model_planner

    @cached_property
    def audit_keyring(self) -> Keyring:
        return Keyring.parse(self.audit_hmac_keys.get_secret_value())

    @property
    def async_database_url(self) -> str:
        return to_asyncpg_url(self.database_url.get_secret_value())

    def _common_problems(self) -> list[str]:
        problems: list[str] = []
        try:
            Keyring.parse(self.audit_hmac_keys.get_secret_value())
        except SecretFormatError as exc:
            problems.append(f"AUDIT_HMAC_KEYS invalid: {exc}")
        if not _MODEL_ID.fullmatch(self.agent_model_planner):
            problems.append("AGENT_MODEL_PLANNER must be a Claude model id (claude-...)")
        if not 1024 <= self.agent_max_output_tokens <= 32_000:
            problems.append("AGENT_MAX_OUTPUT_TOKENS must be between 1024 and 32000")
        if not 5 <= self.agent_request_timeout_seconds <= 600:
            problems.append("AGENT_REQUEST_TIMEOUT_SECONDS must be between 5 and 600")
        if self.agent_daily_budget_usd <= 0 or self.agent_run_budget_usd <= 0:
            problems.append("AGENT_DAILY_BUDGET_USD and AGENT_RUN_BUDGET_USD must be positive")
        elif self.agent_run_budget_usd > self.agent_daily_budget_usd:
            problems.append("AGENT_RUN_BUDGET_USD must not exceed AGENT_DAILY_BUDGET_USD")
        if not 0 <= self.agent_eval_daily_budget_usd <= 100:
            problems.append("AGENT_EVAL_DAILY_BUDGET_USD must be between 0 and 100")
        if not -720 <= self.agent_budget_utc_offset_minutes <= 840:
            problems.append("AGENT_BUDGET_UTC_OFFSET_MINUTES must be between -720 and 840")
        if not 1 <= self.agent_runs_per_user_per_hour <= 1000:
            problems.append("AGENT_RUNS_PER_USER_PER_HOUR must be between 1 and 1000")
        if not 1 <= self.agent_job_max_attempts <= 10:
            problems.append("AGENT_JOB_MAX_ATTEMPTS must be between 1 and 10")
        if not 300 <= self.agent_approval_ttl_seconds <= 7 * 86_400:
            problems.append("AGENT_APPROVAL_TTL_SECONDS must be between 300 and 604800")
        if self.video_model and not _MODEL_ID.fullmatch(self.video_model):
            problems.append("VIDEO_MODEL must be a Claude model id (claude-...) or empty")
        if not 0 < self.video_version_budget_usd <= self.video_daily_budget_usd <= 100:
            problems.append(
                "VIDEO_VERSION_BUDGET_USD must be positive and at most VIDEO_DAILY_BUDGET_USD, "
                "which is at most 100"
            )
        if not 1 <= self.video_versions_per_user_per_hour <= 100:
            problems.append("VIDEO_VERSIONS_PER_USER_PER_HOUR must be between 1 and 100")
        if not 60 <= self.video_request_timeout_seconds <= 1800:
            problems.append("VIDEO_REQUEST_TIMEOUT_SECONDS must be between 60 and 1800")
        for name, value, ceiling in (
            ("MEDIA_MAX_VIDEO_BYTES", self.media_max_video_bytes, media.MAX_VIDEO_BYTES),
            ("MEDIA_MAX_IMAGE_BYTES", self.media_max_image_bytes, media.MAX_IMAGE_BYTES),
            ("MEDIA_MAX_AUDIO_BYTES", self.media_max_audio_bytes, media.MAX_AUDIO_BYTES),
            ("MEDIA_MAX_VIDEO_SECONDS", self.media_max_video_seconds, media.MAX_VIDEO_SECONDS),
            ("MEDIA_MAX_AUDIO_SECONDS", self.media_max_audio_seconds, media.MAX_AUDIO_SECONDS),
            ("MEDIA_RENDER_MAX_INPUT_BYTES", self.media_render_max_input_bytes, media.MAX_RENDER_INPUT_BYTES),
        ):
            if not 1 <= value <= ceiling:
                problems.append(f"{name} must be between 1 and {ceiling} (the default is the ceiling)")
        if self.app_env.is_hardened:
            db_url = self.database_url.get_secret_value()
            if not _dsn_requires_tls(db_url):
                problems.append("DATABASE_URL must require TLS (ssl=require|verify-ca|verify-full)")
            problems.extend(_secret_strength("DATABASE_URL password", dsn_password(db_url)))
            if looks_like_placeholder(self.audit_hmac_keys.get_secret_value()):
                problems.append("AUDIT_HMAC_KEYS looks like a placeholder")
        return problems

    def problems(self) -> list[str]:
        """Return human-readable configuration problems. Never includes secret values."""
        return self._common_problems()

    def ensure_valid(self) -> Any:
        problems = self.problems()
        if problems:
            raise ConfigurationError(problems)
        return self


class Settings(BaseAppSettings):
    """API settings."""

    # --- application
    app_base_url: str = "http://localhost:3000"
    allowed_hosts: Annotated[list[str], NoDecode] = ["localhost", "127.0.0.1"]
    enable_api_docs: bool | None = None
    max_request_body_bytes: int = 1_048_576

    # --- database / cache (secrets)
    migration_database_url: SecretStr | None = None
    redis_url: SecretStr

    # --- OIDC
    oidc_issuer: str
    oidc_discovery_url: str | None = None
    oidc_client_id: str
    oidc_client_secret: SecretStr
    oidc_scopes: str = "openid email profile"
    oidc_allowed_algorithms: Annotated[list[str], NoDecode] = ["RS256", "ES256"]
    oidc_mfa_amr_values: Annotated[list[str], NoDecode] = ["mfa", "otp", "hwk", "swk"]
    oidc_mfa_acr_values: Annotated[list[str], NoDecode] = []
    oidc_trust_idp_mfa_policy: bool = False
    oidc_http_timeout_seconds: float = 10.0
    oidc_clock_skew_seconds: int = 60
    oidc_max_token_age_seconds: int = 600
    oidc_transaction_ttl_seconds: int = 600

    # --- sessions
    session_idle_timeout_seconds: int = 1800
    session_absolute_timeout_seconds: int = 43_200
    session_touch_interval_seconds: int = 60
    step_up_max_age_seconds: int = 900

    # --- rate limits
    rate_limit_login_per_minute: int = 20
    rate_limit_api_per_minute_per_ip: int = 600

    # --- object storage (docs/phase-2/DESIGN.md section 4). Optional here so the CLI and the migration
    # job need no storage credentials; the API refuses to start without them (``storage_problems``).
    storage_endpoint_url: str | None = None
    storage_credentials: SecretStr | None = None  # "<access_key_id>:<secret_access_key>"
    storage_region: str = "us-east-1"
    signed_url_ttl_seconds: int = 300  # signed GET (previews, review player, downloads)
    upload_url_ttl_seconds: int = 300  # signed PUT; an upload that started in time may finish later
    upload_intent_ttl_seconds: int = 86_400  # window to complete an upload (and incoming retention)
    media_url_rate_limit_per_hour: int = 60  # full-resolution URLs per user (fails closed without Redis)
    upload_intents_per_user_per_hour: int = 120  # signed upload URLs per user (fails closed without Redis)
    client_proof_uploads_per_user_per_hour: int = 60  # proofs stored per user (fails closed without Redis)
    delivery_redeem_rate_limit_per_ip: int = 30  # redeem attempts per client IP and 10 minutes
    delivery_redeem_rate_limit_per_link: int = 30  # redeem attempts per link and 10 minutes, from any IP

    @field_validator(
        "allowed_hosts",
        "oidc_allowed_algorithms",
        "oidc_mfa_amr_values",
        "oidc_mfa_acr_values",
        mode="before",
    )
    @classmethod
    def _csv(cls, value: Any) -> Any:
        return _split_csv(value)

    @field_validator("app_base_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.rstrip("/")

    # NOTE: OIDC_ISSUER is compared byte-for-byte with the provider's ``issuer`` and the ID token's
    # ``iss`` (OIDC Discovery 4.3), so it is deliberately *not* normalised (some IdPs end with "/").

    # ------------------------------------------------------------------ derived values
    @property
    def docs_enabled(self) -> bool:
        if self.enable_api_docs is not None:
            return self.enable_api_docs
        return self.app_env in (AppEnv.LOCAL, AppEnv.TEST, AppEnv.DEVELOPMENT)

    @property
    def app_origin(self) -> str:
        parts = urlsplit(self.app_base_url)
        return f"{parts.scheme}://{parts.netloc}"

    @property
    def oidc_redirect_uri(self) -> str:
        return f"{self.app_origin}/api/v1/auth/callback"

    @property
    def effective_discovery_url(self) -> str:
        return self.oidc_discovery_url or f"{self.oidc_issuer.rstrip('/')}/.well-known/openid-configuration"

    @property
    def cookie_secure(self) -> bool:
        # __Host- cookies require Secure. Browsers treat http://localhost as a secure context.
        return True

    # ------------------------------------------------------------------ validation
    def problems(self) -> list[str]:
        """Return human-readable configuration problems. Never includes secret values."""
        problems = self._common_problems()
        base = urlsplit(self.app_base_url)
        if base.scheme not in ("http", "https") or not base.hostname:
            problems.append("APP_BASE_URL must be an absolute http(s) URL")
        if base.path not in ("", "/"):
            problems.append("APP_BASE_URL must be an origin without a path")

        unsafe_algs = sorted(set(self.oidc_allowed_algorithms) - SAFE_JWS_ALGORITHMS)
        if unsafe_algs or not self.oidc_allowed_algorithms:
            problems.append("OIDC_ALLOWED_ALGORITHMS must be a non-empty subset of asymmetric JWS algorithms")
        if "openid" not in self.oidc_scopes.split():
            problems.append("OIDC_SCOPES must include 'openid'")
        if (
            not self.oidc_mfa_amr_values
            and not self.oidc_mfa_acr_values
            and not self.oidc_trust_idp_mfa_policy
        ):
            problems.append("Configure OIDC_MFA_AMR_VALUES or OIDC_MFA_ACR_VALUES so MFA can be verified")
        if not (0 < self.session_idle_timeout_seconds <= self.session_absolute_timeout_seconds):
            problems.append(
                "SESSION_IDLE_TIMEOUT_SECONDS must be > 0 and <= SESSION_ABSOLUTE_TIMEOUT_SECONDS"
            )
        if self.session_absolute_timeout_seconds > 7 * 24 * 3600:
            problems.append("SESSION_ABSOLUTE_TIMEOUT_SECONDS must not exceed 7 days")
        if not (60 <= self.step_up_max_age_seconds <= 3600):
            problems.append("STEP_UP_MAX_AGE_SECONDS must be between 60 and 3600")
        if self.max_request_body_bytes <= 0 or self.max_request_body_bytes > 10 * 1_048_576:
            problems.append("MAX_REQUEST_BODY_BYTES must be between 1 and 10 MiB")
        if not self.allowed_hosts:
            problems.append("ALLOWED_HOSTS must not be empty")
        if not 60 <= self.signed_url_ttl_seconds <= 300:
            problems.append("SIGNED_URL_TTL_SECONDS must be between 60 and 300")
        if not 60 <= self.upload_url_ttl_seconds <= 300:
            problems.append("UPLOAD_URL_TTL_SECONDS must be between 60 and 300")
        if not 3600 <= self.upload_intent_ttl_seconds <= 86_400:
            problems.append("UPLOAD_INTENT_TTL_SECONDS must be between 3600 and 86400")
        if not 1 <= self.media_url_rate_limit_per_hour <= 1000:
            problems.append("MEDIA_URL_RATE_LIMIT_PER_HOUR must be between 1 and 1000")
        if not 1 <= self.upload_intents_per_user_per_hour <= 1000:
            problems.append("UPLOAD_INTENTS_PER_USER_PER_HOUR must be between 1 and 1000")
        if not 1 <= self.client_proof_uploads_per_user_per_hour <= 1000:
            problems.append("CLIENT_PROOF_UPLOADS_PER_USER_PER_HOUR must be between 1 and 1000")
        if not 1 <= self.delivery_redeem_rate_limit_per_ip <= 300:
            problems.append("DELIVERY_REDEEM_RATE_LIMIT_PER_IP must be between 1 and 300")
        if not 1 <= self.delivery_redeem_rate_limit_per_link <= 300:
            problems.append("DELIVERY_REDEEM_RATE_LIMIT_PER_LINK must be between 1 and 300")
        if self.storage_endpoint_url is not None or self.storage_credentials is not None:
            problems.extend(self.storage_problems())

        issuer_host = self._issuer_host
        if self.uses_dev_login and not self.app_env.allows_dev_tooling:
            problems.append("OIDC_ISSUER points to a local/dev identity provider outside local/test")

        if self.app_env.is_hardened:
            problems.extend(self._hardened_problems(base.scheme, issuer_host))
        return problems

    @property
    def _issuer_host(self) -> str:
        return (urlsplit(self.oidc_issuer).hostname or "").lower()

    @property
    def uses_dev_login(self) -> bool:
        """Whether people sign in through the local provider, which asks for no password."""
        return _is_dev_host(self._issuer_host)

    def _hardened_problems(self, base_scheme: str, issuer_host: str) -> list[str]:
        problems: list[str] = []
        if base_scheme != "https":
            problems.append("APP_BASE_URL must use https in staging/production")
        if urlsplit(self.oidc_issuer).scheme != "https" or _is_dev_host(issuer_host):
            problems.append("OIDC_ISSUER must be an https URL of a real identity provider")
        if self.oidc_discovery_url:
            discovery = urlsplit(self.oidc_discovery_url)
            if discovery.scheme != "https" or (discovery.hostname or "").lower() != issuer_host:
                problems.append("OIDC_DISCOVERY_URL must be https on the issuer host")
        if "*" in self.allowed_hosts:
            problems.append("ALLOWED_HOSTS must list explicit host names in staging/production")
        if self.enable_api_docs:
            problems.append("ENABLE_API_DOCS must be false in staging/production")

        redis_url = self.redis_url.get_secret_value()
        if urlsplit(redis_url).scheme != "rediss":
            problems.append("REDIS_URL must use rediss:// (TLS) in staging/production")
        problems.extend(_secret_strength("REDIS_URL password", dsn_password(redis_url)))
        problems.extend(_secret_strength("OIDC_CLIENT_SECRET", self.oidc_client_secret.get_secret_value()))
        return problems

    def storage_problems(self) -> list[str]:
        """Problems that stop the API from serving media (missing or unsafe object storage settings)."""
        return _storage_problems(
            self.storage_endpoint_url, self.storage_credentials, hardened=self.app_env.is_hardened
        )

    def ensure_valid(self) -> Settings:
        super().ensure_valid()
        return self


class WorkerSettings(BaseAppSettings):
    """Agent worker settings. Only the worker ever receives the Anthropic API key."""

    agent_provider: Literal["scripted", "anthropic"] = "scripted"
    anthropic_api_key: SecretStr | None = None
    worker_id: str | None = None
    worker_poll_interval_seconds: float = 1.0
    worker_job_lease_seconds: int = 300
    worker_heartbeat_file: str | None = None

    def problems(self) -> list[str]:
        problems = self._common_problems()
        if self.agent_provider == "anthropic" and self.anthropic_api_key is None:
            problems.append(
                "ANTHROPIC_API_KEY (secret file anthropic_api_key) is required for AGENT_PROVIDER=anthropic"
            )
        if not 0.1 <= self.worker_poll_interval_seconds <= 60:
            problems.append("WORKER_POLL_INTERVAL_SECONDS must be between 0.1 and 60")
        if not self.agent_request_timeout_seconds + 30 <= self.worker_job_lease_seconds <= 3600:
            problems.append("WORKER_JOB_LEASE_SECONDS must exceed the model timeout by 30s and be <= 3600")
        if self.app_env.is_hardened:
            if self.agent_provider != "anthropic":
                problems.append(
                    "AGENT_PROVIDER=scripted is a local/test simulator; use anthropic in staging/production"
                )
            if self.anthropic_api_key is not None:
                problems.extend(
                    _secret_strength("ANTHROPIC_API_KEY", self.anthropic_api_key.get_secret_value())
                )
        return problems

    def ensure_valid(self) -> WorkerSettings:
        super().ensure_valid()
        return self


class SchedulerSettings(BaseAppSettings):
    """The scheduler of automations: the database and the audit key. It never talks to a model, so it does not
    start where someone gave it a key or a provider."""

    scheduler_id: str | None = None
    scheduler_heartbeat_file: str | None = None
    agent_provider: str | None = None
    anthropic_api_key: SecretStr | None = None

    def problems(self) -> list[str]:
        problems = self._common_problems()
        if self.anthropic_api_key is not None:
            problems.append("ANTHROPIC_API_KEY belongs to the agent worker; the scheduler must not have it")
        if self.agent_provider is not None:
            problems.append("AGENT_PROVIDER belongs to the agent worker; the scheduler calls no model")
        return problems

    def ensure_valid(self) -> SchedulerSettings:
        super().ensure_valid()
        return self


class MediaWorkerSettings(BaseAppSettings):
    """Media worker (dispatcher) settings: storage, clamd and the sandbox spool. No model key, no Redis."""

    storage_endpoint_url: str
    storage_credentials: SecretStr  # "<access_key_id>:<secret_access_key>"
    storage_region: str = "us-east-1"
    clamd_host: str = "clamav"
    clamd_port: int = 3310
    # Longer than clamd's MaxScanTime (600 s): a 2 GiB stream took 186 s to scan on 4 vCPUs.
    clamd_timeout_seconds: float = 900.0
    clamav_max_signature_age_days: int = 7
    media_spool_dir: str = "/spool"
    media_sandbox_timeout_seconds: int = 3600
    media_job_lease_seconds: int = 600
    media_worker_id: str | None = None
    media_worker_heartbeat_file: str | None = None
    media_poll_interval_seconds: float = 2.0
    # Retention (docs/phase-2/DESIGN.md section 15): defaults of the design, configurable within bounds.
    media_purge_interval_seconds: int = 3600
    media_incoming_retention_hours: int = 24
    media_quarantine_retention_days: int = 30
    delivery_download_retention_days: int = 365

    def problems(self) -> list[str]:
        problems = self._common_problems()
        problems.extend(
            _storage_problems(
                self.storage_endpoint_url, self.storage_credentials, hardened=self.app_env.is_hardened
            )
        )
        if not self.clamd_host or not 1 <= self.clamd_port <= 65_535:
            problems.append("CLAMD_HOST and CLAMD_PORT must name the clamd service")
        if not 10 <= self.clamd_timeout_seconds <= 1800:
            problems.append("CLAMD_TIMEOUT_SECONDS must be between 10 and 1800")
        if not 1 <= self.clamav_max_signature_age_days <= 30:
            problems.append("CLAMAV_MAX_SIGNATURE_AGE_DAYS must be between 1 and 30")
        if not self.media_spool_dir.startswith("/"):
            problems.append("MEDIA_SPOOL_DIR must be an absolute path")
        if not 60 <= self.media_sandbox_timeout_seconds <= 7200:
            problems.append("MEDIA_SANDBOX_TIMEOUT_SECONDS must be between 60 and 7200")
        if not 120 <= self.media_job_lease_seconds <= 3600:
            problems.append("MEDIA_JOB_LEASE_SECONDS must be between 120 and 3600")
        if not 0.1 <= self.media_poll_interval_seconds <= 60:
            problems.append("MEDIA_POLL_INTERVAL_SECONDS must be between 0.1 and 60")
        if not 60 <= self.media_purge_interval_seconds <= 86_400:
            problems.append("MEDIA_PURGE_INTERVAL_SECONDS must be between 60 and 86400")
        if not 1 <= self.media_incoming_retention_hours <= 168:
            problems.append("MEDIA_INCOMING_RETENTION_HOURS must be between 1 and 168")
        if not 1 <= self.media_quarantine_retention_days <= 365:
            problems.append("MEDIA_QUARANTINE_RETENTION_DAYS must be between 1 and 365")
        if not 30 <= self.delivery_download_retention_days <= 3650:
            problems.append("DELIVERY_DOWNLOAD_RETENTION_DAYS must be between 30 and 3650")
        return problems

    def ensure_valid(self) -> MediaWorkerSettings:
        super().ensure_valid()
        return self


class StorageInitSettings(BaseSettings):
    """``python -m app.cli storage-init`` (storage-init one-shot): the only settings with the storage root
    key. No database, no audit key: provisioning storage needs neither."""

    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore", frozen=True)

    app_env: AppEnv = AppEnv.LOCAL
    storage_endpoint_url: str  # S3 API (health, buckets, policies)
    storage_admin_url: str  # VersityGW admin API (accounts), a port the edge never forwards
    storage_region: str = "us-east-1"
    storage_root_credentials: SecretStr
    storage_api_credentials: SecretStr
    storage_media_credentials: SecretStr
    aws_ca_bundle: str | None = None  # who signed the storage's certificate; boto3 reads the same name

    def problems(self) -> list[str]:
        hardened = self.app_env.is_hardened
        return [
            *_origin_problems("STORAGE_ENDPOINT_URL", self.storage_endpoint_url, hardened=hardened),
            *_origin_problems("STORAGE_ADMIN_URL", self.storage_admin_url, hardened=hardened),
            *_storage_key_problems(
                "STORAGE_ROOT_CREDENTIALS", self.storage_root_credentials, hardened=hardened
            ),
            *_storage_key_problems(
                "STORAGE_API_CREDENTIALS", self.storage_api_credentials, hardened=hardened
            ),
            *_storage_key_problems(
                "STORAGE_MEDIA_CREDENTIALS", self.storage_media_credentials, hardened=hardened
            ),
        ]

    def ensure_valid(self) -> StorageInitSettings:
        problems = self.problems()
        if problems:
            raise ConfigurationError(problems)
        return self


class LoginAdminSettings(BaseSettings):
    """``python -m app.cli login-init|login-add|login-reset`` (docs/runbooks/PRODUCTION.md): the only settings
    with the administration secret of the login server that the server package brings. No database."""

    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore", frozen=True)

    app_env: AppEnv = AppEnv.LOCAL
    app_base_url: str
    oidc_issuer: str  # https://<login host>/realms/<realm>
    oidc_client_id: str
    oidc_client_secret: SecretStr
    login_admin_url: str  # the login server on the package's own network, which the front never forwards to
    login_admin_ca_file: str | None = None  # who signed its certificate there
    login_admin_client_id: str = "kbt-login-admin"
    login_admin_secret: SecretStr

    @property
    def realm(self) -> str:
        found = _REALM_ISSUER.match(self.oidc_issuer)
        return found.group(1) if found else ""

    @property
    def oidc_redirect_uri(self) -> str:
        return f"{self.app_base_url.rstrip('/')}/api/v1/auth/callback"

    def problems(self) -> list[str]:
        hardened = self.app_env.is_hardened
        problems = [
            *_origin_problems("APP_BASE_URL", self.app_base_url, hardened=hardened),
            *_origin_problems("LOGIN_ADMIN_URL", self.login_admin_url, hardened=hardened),
        ]
        if not self.realm:
            problems.append("OIDC_ISSUER must end with /realms/<name>")
        if self.realm == "master":
            problems.append("OIDC_ISSUER must not be master, the realm of the login server's administrators")
        if hardened:
            for name, secret in (
                ("OIDC_CLIENT_SECRET", self.oidc_client_secret),
                ("LOGIN_ADMIN_SECRET", self.login_admin_secret),
            ):
                problems += _secret_strength(name, secret.get_secret_value())
        return problems

    def ensure_valid(self) -> LoginAdminSettings:
        problems = self.problems()
        if problems:
            raise ConfigurationError(problems)
        return self


def storage_credentials_pair(credentials: SecretStr) -> tuple[str, str]:
    """Split ``<access_key_id>:<secret_access_key>`` (validated by the settings classes)."""
    access_key, _, secret = credentials.get_secret_value().partition(":")
    return access_key, secret


def _storage_problems(endpoint: str | None, credentials: SecretStr | None, *, hardened: bool) -> list[str]:
    return _origin_problems("STORAGE_ENDPOINT_URL", endpoint, hardened=hardened) + _storage_key_problems(
        "STORAGE_CREDENTIALS (secret file storage_credentials)", credentials, hardened=hardened
    )


def _origin_problems(name: str, url: str | None, *, hardened: bool) -> list[str]:
    parts = urlsplit(url or "")
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.path not in ("", "/"):
        return [f"{name} must be an http(s) origin"]
    if hardened and parts.scheme != "https":
        return [f"{name} must use https in staging/production"]
    return []


def _storage_key_problems(name: str, credentials: SecretStr | None, *, hardened: bool) -> list[str]:
    access_key, separator, secret = (credentials.get_secret_value() if credentials else "").partition(":")
    if not separator or not access_key or not secret:
        return [f"{name} must be '<access_key>:<secret>'"]
    return _secret_strength(f"{name} secret", secret) if hardened else []


def _is_dev_host(host: str) -> bool:
    return host in _LOCAL_HOSTS or host.endswith(_RESERVED_TEST_SUFFIXES)


def _dsn_requires_tls(dsn: str) -> bool:
    query = parse_qs(urlsplit(dsn).query)
    values = {v.lower() for key in ("ssl", "sslmode") for v in query.get(key, [])}
    return bool(values & _TLS_SSL_VALUES)


def _secret_strength(name: str, value: str | None) -> list[str]:
    if not value:
        return [f"{name} is missing"]
    problems = []
    if len(value) < MIN_SECRET_LENGTH:
        problems.append(f"{name} must be at least {MIN_SECRET_LENGTH} characters")
    if looks_like_placeholder(value):
        problems.append(f"{name} looks like a placeholder")
    return problems


def to_asyncpg_url(dsn: str) -> str:
    """Normalise ``postgresql://`` / ``postgres://`` DSNs to the SQLAlchemy asyncpg dialect."""
    for prefix in ("postgresql+asyncpg://", "postgresql://", "postgres://"):
        if dsn.startswith(prefix):
            return "postgresql+asyncpg://" + dsn[len(prefix) :]
    raise ValueError("database URL must start with postgresql://")


def load_settings(**overrides: Any) -> Settings:
    """Load API settings from the environment and the secrets directory (``KBT_SECRETS_DIR``)."""
    secrets_dir = os.environ.get("KBT_SECRETS_DIR") or None
    return Settings(_secrets_dir=secrets_dir, **overrides)


def load_worker_settings(**overrides: Any) -> WorkerSettings:
    """Load agent-worker settings (environment + ``KBT_SECRETS_DIR``)."""
    secrets_dir = os.environ.get("KBT_SECRETS_DIR") or None
    return WorkerSettings(_secrets_dir=secrets_dir, **overrides)


def load_scheduler_settings(**overrides: Any) -> SchedulerSettings:
    """Load scheduler settings (environment + ``KBT_SECRETS_DIR``)."""
    secrets_dir = os.environ.get("KBT_SECRETS_DIR") or None
    return SchedulerSettings(_secrets_dir=secrets_dir, **overrides)


def load_media_worker_settings(**overrides: Any) -> MediaWorkerSettings:
    """Load media-worker settings (environment + ``KBT_SECRETS_DIR``)."""
    secrets_dir = os.environ.get("KBT_SECRETS_DIR") or None
    return MediaWorkerSettings(_secrets_dir=secrets_dir, **overrides)


def load_storage_init_settings(**overrides: Any) -> StorageInitSettings:
    """Load storage-init settings (environment + ``KBT_SECRETS_DIR``)."""
    secrets_dir = os.environ.get("KBT_SECRETS_DIR") or None
    return StorageInitSettings(_secrets_dir=secrets_dir, **overrides)


def load_login_admin_settings(**overrides: Any) -> LoginAdminSettings:
    """Load the settings of the login server's commands (environment + ``KBT_SECRETS_DIR``)."""
    secrets_dir = os.environ.get("KBT_SECRETS_DIR") or None
    return LoginAdminSettings(_secrets_dir=secrets_dir, **overrides)
