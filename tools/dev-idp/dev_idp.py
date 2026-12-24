"""Development OpenID Provider for local runs and end-to-end tests. NEVER deploy it.

It implements just enough of OpenID Connect for the application's login flow, with the same rules a
real provider enforces (exact redirect URIs, PKCE S256, single-use short-lived codes, confidential
client authentication) so the application is exercised realistically:

* ``GET  /.well-known/openid-configuration``  discovery (RFC 8414 / OIDC Discovery)
* ``GET  /jwks``                              signing keys (RSA, generated in memory at start-up)
* ``GET  /authorize``                         a sign-in form listing the demo users (no passwords)
* ``POST /authorize``                         issues a code; redirects with ``code``, ``state``, ``iss``
* ``POST /token``                             authorization_code grant, ``client_secret_basic``

There is no provider session: every authorization shows the form, so ``auth_time`` is always "now"
and ``prompt=login`` / ``max_age=0`` (step-up) are honoured by construction.

Start-up guard: refuses to run unless ``DEV_IDP_ENABLED=true`` and ``APP_ENV`` is ``local`` or
``test``. The client secret comes from ``DEV_IDP_CLIENT_SECRET_FILE`` (or ``DEV_IDP_CLIENT_SECRET``).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

ALLOWED_ENVS = frozenset({"local", "test"})
_PKCE_VALUE = re.compile(r"\A[A-Za-z0-9._~-]{43,128}\Z")
_STATE_VALUE = re.compile(r"\A[\x21-\x7e]{1,512}\Z")
_MAX_FORM_BYTES = 16 * 1024


@dataclass(frozen=True)
class DevUser:
    sub: str
    email: str
    name: str
    email_verified: bool = True


# The application seeds the first nine (``python -m app.cli seed-dev``); the outsider is unknown to it.
USERS: tuple[DevUser, ...] = (
    DevUser("dev-owner", "owner@kbt.test", "Owner Demo"),
    DevUser("dev-admin", "admin@kbt.test", "Admin Demo"),
    DevUser("dev-stock", "stock@kbt.test", "Stock Operator Demo"),
    DevUser("dev-client", "client@kbt.test", "Client Creative Demo"),
    DevUser("dev-sales", "sales@kbt.test", "Sales Demo"),
    DevUser("dev-kopi", "kopi@kbt.test", "Kopi Marketing Demo"),
    DevUser("dev-kasir", "kasir@kbt.test", "Kasir Demo"),
    DevUser("dev-finance", "finance@kbt.test", "Finance Demo"),
    DevUser("dev-auditor", "auditor@kbt.test", "Auditor Demo"),
    DevUser("dev-outsider", "outsider@kbt.test", "Outsider Demo"),
)
USERS_BY_SUB = {user.sub: user for user in USERS}


class StartupRefused(SystemExit):
    pass


def _strip_slash(url: str) -> str:
    return url[:-1] if url.endswith("/") else url


@dataclass(frozen=True)
class Config:
    issuer: str  # public base URL (what browsers use) and the ``iss`` value
    internal_url: str  # base URL the application's server uses for /token and /jwks
    client_id: str
    client_secret: str = field(repr=False)
    redirect_uris: frozenset[str]
    code_ttl_seconds: int = 60
    id_token_ttl_seconds: int = 300

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Config:
        if env.get("DEV_IDP_ENABLED") != "true" or env.get("APP_ENV") not in ALLOWED_ENVS:
            raise StartupRefused("dev-idp refuses to start: it requires DEV_IDP_ENABLED=true and APP_ENV=local or test")
        secret = env.get("DEV_IDP_CLIENT_SECRET", "")
        secret_file = env.get("DEV_IDP_CLIENT_SECRET_FILE")
        if secret_file:
            secret = Path(secret_file).read_text(encoding="utf-8").strip()
        if len(secret) < 16:
            raise StartupRefused("dev-idp: the client secret must be at least 16 characters")
        redirect_uris = frozenset(u.strip() for u in env.get("DEV_IDP_REDIRECT_URIS", "").split(",") if u.strip())
        if not redirect_uris:
            raise StartupRefused("dev-idp: DEV_IDP_REDIRECT_URIS is required")
        issuer = _strip_slash(env.get("DEV_IDP_ISSUER", "http://localhost:9000"))
        return cls(
            issuer=issuer,
            internal_url=_strip_slash(env.get("DEV_IDP_INTERNAL_URL", issuer)),
            client_id=env.get("DEV_IDP_CLIENT_ID", "kbt-office-local"),
            client_secret=secret,
            redirect_uris=redirect_uris,
        )


@dataclass
class IssuedCode:
    client_id: str
    redirect_uri: str
    user: DevUser
    nonce: str
    code_challenge: str
    auth_time: int
    mfa: bool
    expires_at: float


class SigningKey:
    def __init__(self) -> None:
        self._private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.kid = secrets.token_hex(8)
        public = jwt.algorithms.RSAAlgorithm.to_jwk(self._private.public_key(), as_dict=True)
        self.public_jwk = {**public, "kid": self.kid, "alg": "RS256", "use": "sig"}

    def sign(self, claims: Mapping[str, Any]) -> str:
        return jwt.encode(dict(claims), self._private, algorithm="RS256", headers={"kid": self.kid})


def _b64url_sha256(value: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(value.encode("ascii")).digest()).rstrip(b"=").decode()


class AuthorizationError(Exception):
    """An error reported back to the client through its (validated) redirect URI."""

    def __init__(self, error: str, description: str) -> None:
        super().__init__(error)
        self.error = error
        self.description = description


class Provider:
    def __init__(self, config: Config, *, now: Callable[[], float] = time.time) -> None:
        self.config = config
        self.key = SigningKey()
        self._codes: dict[str, IssuedCode] = {}
        self._now = now

    # ------------------------------------------------------------------ authorization
    def check_client(self, params: Mapping[str, str]) -> str:
        """Client and redirect URI first: errors here are shown, never redirected (RFC 6749 4.1.2.1)."""
        if params.get("client_id") != self.config.client_id:
            raise ValueError("unknown client_id")
        redirect_uri = params.get("redirect_uri", "")
        if redirect_uri not in self.config.redirect_uris:
            raise ValueError("redirect_uri is not registered for this client")
        return redirect_uri

    def check_request(self, params: Mapping[str, str]) -> None:
        if params.get("response_type") != "code":
            raise AuthorizationError("unsupported_response_type", "only response_type=code is supported")
        if "openid" not in params.get("scope", "").split():
            raise AuthorizationError("invalid_scope", "the openid scope is required")
        if not _STATE_VALUE.fullmatch(params.get("state", "")):
            raise AuthorizationError("invalid_request", "state is required")
        if not params.get("nonce") or len(params["nonce"]) > 512:
            raise AuthorizationError("invalid_request", "nonce is required")
        if params.get("code_challenge_method") != "S256":
            raise AuthorizationError("invalid_request", "PKCE with code_challenge_method=S256 is required")
        if not _PKCE_VALUE.fullmatch(params.get("code_challenge", "")):
            raise AuthorizationError("invalid_request", "code_challenge is malformed")
        max_age = params.get("max_age")
        if max_age is not None and not max_age.isdigit():
            raise AuthorizationError("invalid_request", "max_age must be a non-negative integer")
        prompt = params.get("prompt")
        if prompt == "none":
            raise AuthorizationError("login_required", "this provider has no session: prompt=none fails")
        if prompt not in (None, "login"):
            raise AuthorizationError("invalid_request", "unsupported prompt value")

    def issue_code(self, params: Mapping[str, str], user: DevUser, *, mfa: bool) -> str:
        self._expire_codes()
        code = secrets.token_urlsafe(32)
        self._codes[code] = IssuedCode(
            client_id=params["client_id"],
            redirect_uri=params["redirect_uri"],
            user=user,
            nonce=params["nonce"],
            code_challenge=params["code_challenge"],
            auth_time=int(self._now()),
            mfa=mfa,
            expires_at=self._now() + self.config.code_ttl_seconds,
        )
        return code

    def redirect(self, redirect_uri: str, **params: str) -> str:
        separator = "&" if urlsplit(redirect_uri).query else "?"
        return redirect_uri + separator + urlencode({**params, "iss": self.config.issuer})

    # ------------------------------------------------------------------ token endpoint
    def authenticate_client(self, authorization: str | None) -> bool:
        if not authorization or not authorization.startswith("Basic "):
            return False
        try:
            decoded = base64.b64decode(authorization[6:], validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return False
        raw_id, sep, raw_secret = decoded.partition(":")
        if not sep:
            return False
        # RFC 6749 2.3.1: both parts are form-urlencoded before Basic encoding.
        client_id, client_secret = unquote(raw_id.replace("+", " ")), unquote(raw_secret.replace("+", " "))
        return hmac.compare_digest(client_id.encode(), self.config.client_id.encode()) and hmac.compare_digest(
            client_secret.encode(), self.config.client_secret.encode()
        )

    def exchange(self, form: Mapping[str, str]) -> dict[str, Any]:
        if form.get("grant_type") != "authorization_code":
            raise AuthorizationError("unsupported_grant_type", "only authorization_code is supported")
        issued = self._codes.pop(form.get("code", ""), None)  # single use, even when the rest fails
        if issued is None or issued.expires_at < self._now():
            raise AuthorizationError("invalid_grant", "the code is unknown, used or expired")
        if form.get("redirect_uri") != issued.redirect_uri:
            raise AuthorizationError("invalid_grant", "redirect_uri does not match the authorization request")
        verifier = form.get("code_verifier", "")
        if not _PKCE_VALUE.fullmatch(verifier) or not hmac.compare_digest(
            _b64url_sha256(verifier), issued.code_challenge
        ):
            raise AuthorizationError("invalid_grant", "PKCE verification failed")
        now = int(self._now())
        claims = {
            "iss": self.config.issuer,
            "sub": issued.user.sub,
            "aud": issued.client_id,
            "azp": issued.client_id,
            "iat": now,
            "exp": now + self.config.id_token_ttl_seconds,
            "auth_time": issued.auth_time,
            "nonce": issued.nonce,
            "email": issued.user.email,
            "email_verified": issued.user.email_verified,
            "name": issued.user.name,
            "amr": ["pwd", "mfa"] if issued.mfa else ["pwd"],
        }
        return {
            "access_token": secrets.token_urlsafe(32),
            "token_type": "Bearer",
            "expires_in": self.config.id_token_ttl_seconds,
            "id_token": self.key.sign(claims),
        }

    def _expire_codes(self) -> None:
        now = self._now()
        for code in [c for c, issued in self._codes.items() if issued.expires_at < now]:
            del self._codes[code]

    def discovery(self) -> dict[str, Any]:
        return {
            "issuer": self.config.issuer,
            "authorization_endpoint": f"{self.config.issuer}/authorize",
            "token_endpoint": f"{self.config.internal_url}/token",
            "jwks_uri": f"{self.config.internal_url}/jwks",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic"],
            "code_challenge_methods_supported": ["S256"],
            "scopes_supported": ["openid", "email", "profile"],
            "claims_supported": ["sub", "email", "email_verified", "name", "auth_time", "amr", "nonce"],
            "prompt_values_supported": ["login"],
            "authorization_response_iss_parameter_supported": True,
        }


# ---------------------------------------------------------------------- HTTP layer
_AUTH_PARAMS = (
    "response_type",
    "client_id",
    "redirect_uri",
    "scope",
    "state",
    "nonce",
    "code_challenge",
    "code_challenge_method",
    "max_age",
    "prompt",
)


def _page_headers(config: Config) -> dict[str, str]:
    targets = " ".join(sorted({f"{urlsplit(u).scheme}://{urlsplit(u).netloc}" for u in config.redirect_uris}))
    return {
        "Content-Security-Policy": (
            "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; "
            f"form-action 'self' {targets}"
        ),
        "X-Frame-Options": "DENY",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "no-store",
    }


def _form_page(params: Mapping[str, str]) -> str:
    hidden = "\n".join(
        f'<input type="hidden" name="{name}" value="{html.escape(params[name], quote=True)}">'
        for name in _AUTH_PARAMS
        if name in params
    )
    users = "\n".join(
        f'<li><label><input type="radio" name="user" value="{html.escape(u.sub)}" required> '
        f"{html.escape(u.email)} &mdash; {html.escape(u.name)}</label></li>"
        for u in USERS
    )
    step_up = (
        '<p class="note">Aplikasi meminta autentikasi ulang (step-up).</p>' if params.get("prompt") == "login" else ""
    )
    return f"""<!doctype html>
<html lang="id"><head><meta charset="utf-8"><title>Dev IdP - Masuk</title>
<style>body{{font-family:system-ui,sans-serif;max-width:34rem;margin:3rem auto;padding:0 1rem}}
.warn{{background:#fff3cd;border:1px solid #c9a227;padding:.75rem}}ul{{list-style:none;padding:0}}
li{{margin:.4rem 0}}.note{{color:#555}}button{{margin-right:.5rem;padding:.4rem 1rem}}</style></head>
<body><h1>Dev Identity Provider</h1>
<p class="warn">Hanya untuk pengembangan lokal dan pengujian. Tidak ada kata sandi.</p>
{step_up}
<form method="post" action="/authorize">
{hidden}
<fieldset><legend>Pilih pengguna</legend><ul>
{users}
</ul></fieldset>
<p><input type="checkbox" id="mfa" name="mfa" value="on" checked>
<label for="mfa">Simulasikan MFA berhasil</label></p>
<button type="submit" id="login-button" name="action" value="login">Masuk</button>
<button type="submit" id="cancel-button" name="action" value="cancel" formnovalidate>Batal</button>
</form></body></html>"""


def _error_page(message: str) -> str:
    return (
        '<!doctype html><html lang="id"><head><meta charset="utf-8"><title>Dev IdP - Galat</title></head>'
        f"<body><h1>Permintaan ditolak</h1><p>{html.escape(message)}</p></body></html>"
    )


def _single_values(raw: Mapping[str, list[str]]) -> dict[str, str] | None:
    """Repeated parameters are rejected (RFC 6749 3.1)."""
    if any(len(values) != 1 for values in raw.values()):
        return None
    return {key: values[0] for key, values in raw.items()}


async def _read_form(request: Request) -> dict[str, str] | None:
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/x-www-form-urlencoded":
        return None
    body = await request.body()
    if len(body) > _MAX_FORM_BYTES:
        return None
    try:
        parsed = parse_qs(body.decode("utf-8"), keep_blank_values=True, strict_parsing=False)
    except UnicodeDecodeError:
        return None
    return _single_values(parsed)


def create_app(config: Config | None = None, *, provider: Provider | None = None) -> FastAPI:
    config = config or Config.from_env(os.environ)
    provider = provider or Provider(config)
    app = FastAPI(title="KBT dev IdP (local/test only)", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.provider = provider

    def no_store(payload: Mapping[str, Any], status: int = 200, **headers: str) -> JSONResponse:
        return JSONResponse(dict(payload), status_code=status, headers={"Cache-Control": "no-store", **headers})

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/.well-known/openid-configuration")
    async def discovery() -> JSONResponse:
        return no_store(provider.discovery())

    @app.get("/jwks")
    async def jwks() -> JSONResponse:
        return no_store({"keys": [provider.key.public_jwk]})

    def _authorization(params: Mapping[str, str] | None) -> tuple[str | None, Response | None]:
        """Validate the client and redirect URI; returns the URI or an error page response."""
        if params is None:
            return None, HTMLResponse(_error_page("Parameter ganda atau tidak valid."), 400, _page_headers(config))
        try:
            return provider.check_client(params), None
        except ValueError as exc:
            return None, HTMLResponse(_error_page(str(exc)), 400, _page_headers(config))

    @app.get("/authorize")
    async def authorize_form(request: Request) -> Response:
        params = _single_values(parse_qs(request.url.query, keep_blank_values=True))
        redirect_uri, error = _authorization(params)
        if error is not None or params is None or redirect_uri is None:
            return error or Response(status_code=400)
        try:
            provider.check_request(params)
        except AuthorizationError as exc:
            target = provider.redirect(redirect_uri, error=exc.error, state=params.get("state", ""))
            return RedirectResponse(target, status_code=303)
        return HTMLResponse(_form_page(params), headers=_page_headers(config))

    @app.post("/authorize")
    async def authorize_submit(request: Request) -> Response:
        form = await _read_form(request)
        redirect_uri, error = _authorization(form)
        if error is not None or form is None or redirect_uri is None:
            return error or Response(status_code=400)
        state = form.get("state", "")
        try:
            provider.check_request(form)  # hidden fields are client input: validate again
            if form.get("action") == "cancel":
                raise AuthorizationError("access_denied", "the user cancelled the sign-in")
            user = USERS_BY_SUB.get(form.get("user", ""))
            if user is None:
                return HTMLResponse(_error_page("Pilih pengguna."), 400, _page_headers(config))
            code = provider.issue_code(form, user, mfa=form.get("mfa") == "on")
        except AuthorizationError as exc:
            return RedirectResponse(provider.redirect(redirect_uri, error=exc.error, state=state), status_code=303)
        return RedirectResponse(provider.redirect(redirect_uri, code=code, state=state), status_code=303)

    @app.post("/token")
    async def token(request: Request) -> JSONResponse:
        if not provider.authenticate_client(request.headers.get("authorization")):
            return no_store({"error": "invalid_client"}, 401, **{"WWW-Authenticate": 'Basic realm="dev-idp"'})
        form = await _read_form(request)
        if form is None:
            return no_store({"error": "invalid_request"}, 400)
        try:
            return no_store(provider.exchange(form))
        except AuthorizationError as exc:
            return no_store({"error": exc.error, "error_description": exc.description}, 400)

    return app


if __name__ == "__main__":  # pragma: no cover - documentation of the entry point
    print(json.dumps({"run": "uvicorn --factory dev_idp:create_app --host 0.0.0.0 --port 9000"}))
