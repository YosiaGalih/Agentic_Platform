"""OpenID Connect relying-party client (Authorization Code + PKCE, confidential client).

Only the ID token is used; IdP access/refresh tokens are discarded immediately and never stored.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, TypeGuard
from urllib.parse import quote, urlencode, urlsplit

import httpx
import jwt

from app.core.clock import Clock
from app.core.config import Settings
from app.core.logging import get_logger

log = get_logger("kbt.oidc")

_METADATA_TTL_SECONDS = 3600
_JWKS_TTL_SECONDS = 3600
_JWKS_MIN_REFRESH_SECONDS = 60
_MAX_DOCUMENT_BYTES = 512 * 1024


class OidcError(Exception):
    """Login failure with a stable, non-sensitive reason code (logged and audited)."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True)
class ProviderMetadata:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str


@dataclass(frozen=True)
class IdTokenClaims:
    subject: str
    email: str | None
    email_verified: bool
    name: str | None
    auth_time: datetime
    amr: tuple[str, ...]
    acr: str | None


def new_pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
    )
    return verifier, challenge


class OidcClient:
    def __init__(self, settings: Settings, http: httpx.AsyncClient, clock: Clock) -> None:
        self._settings = settings
        self._http = http
        self._clock = clock
        self._metadata: ProviderMetadata | None = None
        self._metadata_expires = 0.0
        self._jwks: dict[str, dict[str, Any]] = {}
        self._jwks_expires = 0.0
        self._jwks_fetched_at = 0.0
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ discovery
    async def metadata(self) -> ProviderMetadata:
        if self._metadata is not None and time.monotonic() < self._metadata_expires:
            return self._metadata
        async with self._lock:
            if self._metadata is not None and time.monotonic() < self._metadata_expires:
                return self._metadata
            document = await self._get_json(self._settings.effective_discovery_url, "discovery_failed")
            metadata = self._parse_metadata(document)
            self._metadata = metadata
            self._metadata_expires = time.monotonic() + _METADATA_TTL_SECONDS
            return metadata

    def _parse_metadata(self, document: dict[str, Any]) -> ProviderMetadata:
        try:
            metadata = ProviderMetadata(
                issuer=str(document["issuer"]),
                authorization_endpoint=str(document["authorization_endpoint"]),
                token_endpoint=str(document["token_endpoint"]),
                jwks_uri=str(document["jwks_uri"]),
            )
        except KeyError as exc:
            raise OidcError("discovery_incomplete") from exc
        # Mix-up defence: the provider must identify as exactly the configured issuer.
        if metadata.issuer != self._settings.oidc_issuer:
            raise OidcError("issuer_mismatch")
        methods = document.get("code_challenge_methods_supported")
        if isinstance(methods, list) and "S256" not in methods:
            raise OidcError("pkce_s256_unsupported")
        if self._settings.app_env.is_hardened:
            for url in (metadata.authorization_endpoint, metadata.token_endpoint, metadata.jwks_uri):
                if urlsplit(url).scheme != "https":
                    raise OidcError("insecure_provider_endpoint")
        return metadata

    # ------------------------------------------------------------------ authorization request
    def authorization_url(
        self,
        metadata: ProviderMetadata,
        *,
        state: str,
        nonce: str,
        code_challenge: str,
        max_age: int,
        force_login: bool,
    ) -> str:
        """Build the authorization request.

        ``max_age`` is always sent: a compliant provider then MUST return ``auth_time`` (OIDC Core 3.1.2.1),
        which step-up freshness depends on. ``force_login`` (step-up) adds ``prompt=login``.
        """
        params = {
            "response_type": "code",
            "client_id": self._settings.oidc_client_id,
            "redirect_uri": self._settings.oidc_redirect_uri,
            "scope": self._settings.oidc_scopes,
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "max_age": str(max_age),
        }
        if force_login:
            params["prompt"] = "login"
            if self._settings.oidc_mfa_acr_values:
                params["acr_values"] = " ".join(self._settings.oidc_mfa_acr_values)
        separator = "&" if "?" in metadata.authorization_endpoint else "?"
        return f"{metadata.authorization_endpoint}{separator}{urlencode(params)}"

    # ------------------------------------------------------------------ token exchange
    async def exchange_code(self, metadata: ProviderMetadata, *, code: str, code_verifier: str) -> str:
        client_id = quote(self._settings.oidc_client_id, safe="")
        client_secret = quote(self._settings.oidc_client_secret.get_secret_value(), safe="")
        try:
            response = await self._http.post(
                metadata.token_endpoint,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": self._settings.oidc_redirect_uri,
                    "code_verifier": code_verifier,
                },
                auth=(client_id, client_secret),
                headers={"Accept": "application/json"},
                timeout=self._settings.oidc_http_timeout_seconds,
                follow_redirects=False,
            )
        except httpx.HTTPError as exc:
            log.warning("oidc_token_request_failed", error_type=type(exc).__name__)
            raise OidcError("token_exchange_failed") from exc
        if response.status_code != 200:
            log.warning("oidc_token_rejected", status=response.status_code)
            raise OidcError("token_exchange_rejected")
        try:
            body = response.json()
        except ValueError as exc:
            raise OidcError("token_response_invalid") from exc
        id_token = body.get("id_token") if isinstance(body, dict) else None
        if not isinstance(id_token, str) or len(id_token) > 16_384:
            raise OidcError("id_token_missing")
        return id_token

    # ------------------------------------------------------------------ ID token validation
    async def validate_id_token(
        self, id_token: str, *, expected_nonce: str, require_auth_after: datetime
    ) -> IdTokenClaims:
        """Validate signature and claims.

        ``auth_time`` is mandatory and must not precede ``require_auth_after`` (minus clock skew).
        """
        settings = self._settings
        try:
            header = jwt.get_unverified_header(id_token)
        except jwt.PyJWTError as exc:
            raise OidcError("id_token_malformed") from exc
        alg = header.get("alg")
        if alg not in settings.oidc_allowed_algorithms:
            raise OidcError("id_token_alg_not_allowed")
        key = await self._signing_key(header.get("kid"), alg)
        try:
            claims: dict[str, Any] = jwt.decode(
                id_token,
                key=key,
                algorithms=[alg],
                audience=settings.oidc_client_id,
                issuer=settings.oidc_issuer,
                leeway=settings.oidc_clock_skew_seconds,
                options={
                    "require": ["exp", "iat", "iss", "aud", "sub", "nonce"],
                    # Time claims are checked below against the injected clock (one time source).
                    "verify_exp": False,
                    "verify_iat": False,
                    "verify_nbf": False,
                    "enforce_minimum_key_length": True,
                },
            )
        except jwt.InvalidAudienceError as exc:
            raise OidcError("id_token_audience_invalid") from exc
        except jwt.InvalidIssuerError as exc:
            raise OidcError("id_token_issuer_invalid") from exc
        except jwt.PyJWTError as exc:
            raise OidcError("id_token_invalid") from exc

        now = self._clock.now().timestamp()
        skew = settings.oidc_clock_skew_seconds
        exp = claims.get("exp")
        if not _is_number(exp) or exp <= now - skew:
            raise OidcError("id_token_expired")
        nbf = claims.get("nbf")
        if nbf is not None and (not _is_number(nbf) or nbf > now + skew):
            raise OidcError("id_token_not_yet_valid")
        iat = claims.get("iat")
        if (
            not isinstance(iat, int | float)
            or iat > now + skew
            or iat < now - settings.oidc_max_token_age_seconds
        ):
            raise OidcError("id_token_iat_invalid")
        aud = claims.get("aud")
        azp = claims.get("azp")
        if (isinstance(aud, list) and len(aud) > 1 and azp is None) or (
            azp is not None and azp != settings.oidc_client_id
        ):
            raise OidcError("id_token_azp_invalid")
        nonce = claims.get("nonce")
        if not isinstance(nonce, str) or not hmac.compare_digest(nonce.encode(), expected_nonce.encode()):
            raise OidcError("id_token_nonce_mismatch")
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject or len(subject) > 255:
            raise OidcError("id_token_subject_invalid")

        auth_time = _epoch_to_datetime(claims.get("auth_time"))
        if auth_time is None:
            raise OidcError("auth_time_missing")
        if auth_time.timestamp() > now + skew:
            raise OidcError("auth_time_invalid")
        if auth_time.timestamp() < require_auth_after.timestamp() - skew:
            raise OidcError("auth_time_stale")
        amr_claim = claims.get("amr")
        amr = tuple(str(v) for v in amr_claim) if isinstance(amr_claim, list) else ()
        email = claims.get("email")
        name = claims.get("name")
        acr = claims.get("acr")
        return IdTokenClaims(
            subject=subject,
            email=email.strip() if isinstance(email, str) else None,
            email_verified=claims.get("email_verified") is True,
            name=name.strip()[:160] if isinstance(name, str) and name.strip() else None,
            auth_time=auth_time,
            amr=amr,
            acr=acr if isinstance(acr, str) else None,
        )

    def is_mfa(self, claims: IdTokenClaims) -> bool:
        if self._settings.oidc_trust_idp_mfa_policy:
            return True
        if set(claims.amr) & set(self._settings.oidc_mfa_amr_values):
            return True
        return claims.acr is not None and claims.acr in self._settings.oidc_mfa_acr_values

    # ------------------------------------------------------------------ JWKS
    async def _signing_key(self, kid: object, alg: str) -> jwt.PyJWK:
        if not isinstance(kid, str) or not kid:
            raise OidcError("id_token_kid_missing")
        keys = await self._jwks_keys(force=False)
        if kid not in keys:
            keys = await self._jwks_keys(force=True)  # key rotation at the IdP
        raw = keys.get(kid)
        if raw is None:
            raise OidcError("id_token_kid_unknown")
        declared = raw.get("alg")
        if declared is not None and declared != alg:
            raise OidcError("id_token_alg_key_mismatch")
        try:
            # Bind the verification algorithm to the allow-listed header alg; a key of another type
            # (e.g. an RSA key presented for ES256) fails here.
            return jwt.PyJWK(raw, algorithm=alg)
        except jwt.PyJWTError as exc:
            raise OidcError("id_token_alg_key_mismatch") from exc

    async def _jwks_keys(self, *, force: bool) -> dict[str, dict[str, Any]]:
        now = time.monotonic()
        recently_fetched = now - self._jwks_fetched_at < _JWKS_MIN_REFRESH_SECONDS
        if self._jwks and ((now < self._jwks_expires and not force) or recently_fetched):
            return self._jwks
        metadata = await self.metadata()
        document = await self._get_json(metadata.jwks_uri, "jwks_fetch_failed")
        raw_keys = document.get("keys")
        keys: dict[str, dict[str, Any]] = {}
        for raw in raw_keys if isinstance(raw_keys, list) else []:
            if not isinstance(raw, dict) or raw.get("use", "sig") != "sig" or not raw.get("kid"):
                continue
            if raw.get("kty") not in ("RSA", "EC", "OKP"):
                continue  # never accept symmetric ("oct") keys from a JWKS
            keys[str(raw["kid"])] = raw
        if not keys:
            raise OidcError("jwks_empty")
        self._jwks = keys
        self._jwks_fetched_at = now
        self._jwks_expires = now + _JWKS_TTL_SECONDS
        return keys

    async def _get_json(self, url: str, reason: str) -> dict[str, Any]:
        try:
            response = await self._http.get(
                url, timeout=self._settings.oidc_http_timeout_seconds, follow_redirects=False
            )
        except httpx.HTTPError as exc:
            log.warning("oidc_fetch_failed", reason=reason, error_type=type(exc).__name__)
            raise OidcError(reason) from exc
        if response.status_code != 200 or len(response.content) > _MAX_DOCUMENT_BYTES:
            log.warning("oidc_fetch_rejected", reason=reason, status=response.status_code)
            raise OidcError(reason)
        try:
            document = response.json()
        except ValueError as exc:
            raise OidcError(reason) from exc
        if not isinstance(document, dict):
            raise OidcError(reason)
        return document


def _is_number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _epoch_to_datetime(value: object) -> datetime | None:
    if not _is_number(value):
        return None
    return datetime.fromtimestamp(value, tz=UTC)
