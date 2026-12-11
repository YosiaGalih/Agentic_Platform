"""Application settings with fail-closed validation.

Non-secret settings come from environment variables. Secrets come from files in
``KBT_SECRETS_DIR`` (Docker/Kubernetes secrets, one file per field name, e.g.
``/run/secrets/database_url``) or from environment variables injected by a secret manager.
The application never reads ``.env`` files.
"""

from __future__ import annotations

import os
from enum import StrEnum
from functools import cached_property
from typing import Annotated, Any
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


class Settings(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore", frozen=True)

    # --- application
    app_env: AppEnv = AppEnv.LOCAL
    app_base_url: str = "http://localhost:3000"
    allowed_hosts: Annotated[list[str], NoDecode] = ["localhost", "127.0.0.1"]
    enable_api_docs: bool | None = None
    log_level: str = "INFO"
    log_json: bool = True
    max_request_body_bytes: int = 1_048_576

    # --- database / cache (secrets)
    database_url: SecretStr
    migration_database_url: SecretStr | None = None
    db_runtime_role: str = "kbt_app"
    db_pool_size: int = 10
    db_max_overflow: int = 5
    db_statement_timeout_ms: int = 15_000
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

    # --- audit (secret)
    audit_hmac_keys: SecretStr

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

    @cached_property
    def audit_keyring(self) -> Keyring:
        return Keyring.parse(self.audit_hmac_keys.get_secret_value())

    @property
    def async_database_url(self) -> str:
        return to_asyncpg_url(self.database_url.get_secret_value())

    # ------------------------------------------------------------------ validation
    def problems(self) -> list[str]:
        """Return human-readable configuration problems. Never includes secret values."""
        problems: list[str] = []
        base = urlsplit(self.app_base_url)
        if base.scheme not in ("http", "https") or not base.hostname:
            problems.append("APP_BASE_URL must be an absolute http(s) URL")
        if base.path not in ("", "/"):
            problems.append("APP_BASE_URL must be an origin without a path")

        try:
            Keyring.parse(self.audit_hmac_keys.get_secret_value())
        except SecretFormatError as exc:
            problems.append(f"AUDIT_HMAC_KEYS invalid: {exc}")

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

        db_url = self.database_url.get_secret_value()
        if not _dsn_requires_tls(db_url):
            problems.append("DATABASE_URL must require TLS (ssl=require|verify-ca|verify-full)")
        problems.extend(_secret_strength("DATABASE_URL password", dsn_password(db_url)))

        redis_url = self.redis_url.get_secret_value()
        if urlsplit(redis_url).scheme != "rediss":
            problems.append("REDIS_URL must use rediss:// (TLS) in staging/production")
        problems.extend(_secret_strength("REDIS_URL password", dsn_password(redis_url)))
        problems.extend(_secret_strength("OIDC_CLIENT_SECRET", self.oidc_client_secret.get_secret_value()))
        if looks_like_placeholder(self.audit_hmac_keys.get_secret_value()):
            problems.append("AUDIT_HMAC_KEYS looks like a placeholder")
        return problems

    def ensure_valid(self) -> Settings:
        problems = self.problems()
        if problems:
            raise ConfigurationError(problems)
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
    """Load settings from the environment and the secrets directory (``KBT_SECRETS_DIR``)."""
    secrets_dir = os.environ.get("KBT_SECRETS_DIR") or None
    return Settings(_secrets_dir=secrets_dir, **overrides)
