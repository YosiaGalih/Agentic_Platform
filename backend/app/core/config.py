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

SAFE_JWS_ALGORITHMS = frozenset(
    {"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"}
)
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0", "dev-idp"})  # noqa: S104  # nosec B104
_RESERVED_TEST_SUFFIXES = (".localhost", ".local", ".test", ".invalid", ".example")
_TLS_SSL_VALUES = frozenset({"require", "verify-ca", "verify-full", "true"})
MIN_SECRET_LENGTH = 16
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
    agent_model_planner: str = "claude-opus-5-5"
    agent_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    agent_max_output_tokens: int = 8000
    agent_request_timeout_seconds: float = 120.0
    agent_refusal_fallback: bool = True
    agent_daily_budget_usd: Decimal = Decimal("5.00")
    agent_run_budget_usd: Decimal = Decimal("1.00")
    agent_budget_utc_offset_minutes: int = 420  # WIB (Asia/Jakarta, no daylight saving time)
    agent_runs_per_user_per_hour: int = 20
    agent_approval_ttl_seconds: int = 86_400
    agent_job_max_attempts: int = 3  # worker claims per job before it is dead-lettered (run FAILED)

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
        if not -720 <= self.agent_budget_utc_offset_minutes <= 840:
            problems.append("AGENT_BUDGET_UTC_OFFSET_MINUTES must be between -720 and 840")
        if not 1 <= self.agent_runs_per_user_per_hour <= 1000:
            problems.append("AGENT_RUNS_PER_USER_PER_HOUR must be between 1 and 1000")
        if not 1 <= self.agent_job_max_attempts <= 10:
            problems.append("AGENT_JOB_MAX_ATTEMPTS must be between 1 and 10")
        if not 300 <= self.agent_approval_ttl_seconds <= 7 * 86_400:
            problems.append("AGENT_APPROVAL_TTL_SECONDS must be between 300 and 604800")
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

        issuer_host = (urlsplit(self.oidc_issuer).hostname or "").lower()
        if _is_dev_host(issuer_host) and not self.app_env.allows_dev_tooling:
            problems.append("OIDC_ISSUER points to a local/dev identity provider outside local/test")

        if self.app_env.is_hardened:
            problems.extend(self._hardened_problems(base.scheme, issuer_host))
        return problems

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
