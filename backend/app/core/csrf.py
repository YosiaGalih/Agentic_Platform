"""CSRF defence for cookie-authenticated, state-changing requests.

Applied as middleware so every new endpoint is protected by default:

1. ``Origin`` (or ``Referer``) must be present and equal to the web application's origin.
2. ``Sec-Fetch-Site``, when the browser sends it, must be ``same-origin``.
3. When a session cookie is present, ``X-CSRF-Token`` must equal the token derived from that session.

The token is ``base64url(SHA-256("kbt-csrf-v1\\0" || session_token))``. It is bound to the secret,
HttpOnly session token, so an attacker who cannot read the cookie cannot compute it, and it rotates
whenever the session rotates. No extra server secret is required.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.requests import cookie_parser
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.errors import CsrfFailed, error_json
from app.core.logging import get_logger

log = get_logger("kbt.csrf")

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
CSRF_HEADER = "x-csrf-token"
_DOMAIN = b"kbt-csrf-v1\x00"


def csrf_token_for(session_token: str) -> str:
    digest = hashlib.sha256(_DOMAIN + session_token.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _origin_of(url: str) -> str | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if not parts.scheme or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}"


class CsrfMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        allowed_origin: str,
        session_cookie_name: str,
        protected_prefix: str = "/api/",
        exempt_prefixes: tuple[str, ...] = (),
    ) -> None:
        self.app = app
        self.allowed_origin = allowed_origin
        self.session_cookie_name = session_cookie_name
        self.protected_prefix = protected_prefix
        self.exempt_prefixes = exempt_prefixes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] in SAFE_METHODS
            or not scope["path"].startswith(self.protected_prefix)
            or scope["path"].startswith(self.exempt_prefixes)
        ):
            await self.app(scope, receive, send)
            return

        reason = self._check(Headers(scope=scope))
        if reason is not None:
            log.warning("csrf_rejected", reason=reason, path=scope["path"], method=scope["method"])
            await error_json(403, CsrfFailed.code, CsrfFailed.message)(scope, receive, send)
            return
        await self.app(scope, receive, send)

    def _check(self, headers: Headers) -> str | None:
        origin = headers.get("origin")
        if origin is None or origin == "null":
            referer = headers.get("referer")
            origin = _origin_of(referer) if referer else None
        if origin is None:
            return "origin_missing"
        if origin != self.allowed_origin:
            return "origin_mismatch"
        fetch_site = headers.get("sec-fetch-site")
        if fetch_site is not None and fetch_site != "same-origin":
            return "cross_site_fetch"
        token = cookie_parser(headers.get("cookie", "")).get(self.session_cookie_name)
        if token:
            provided = headers.get(CSRF_HEADER)
            if not provided:
                return "token_missing"
            if not hmac.compare_digest(provided.encode("utf-8"), csrf_token_for(token).encode("utf-8")):
                return "token_mismatch"
        return None
