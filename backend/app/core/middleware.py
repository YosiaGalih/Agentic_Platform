"""Pure ASGI middleware: request context + security headers + safety net, request body limits."""

from __future__ import annotations

import time
import uuid
from collections.abc import Mapping

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import AppError, error_json
from app.core.logging import get_logger
from app.core.request_context import client_ip_var, request_id_var

log = get_logger("kbt.http")

_BASE_SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Cache-Control": "no-store",
}
_API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
_HSTS = "max-age=63072000; includeSubDomains"


class RequestContextMiddleware:
    """Outermost application middleware.

    - assigns a server-generated request id (never trusts a client-provided one),
    - adds security headers to every response,
    - converts any unhandled exception into the generic 500 error contract (no stack traces),
    - writes one structured access-log line without the query string (OIDC codes live there).
    """

    def __init__(self, app: ASGIApp, *, hsts: bool, docs_paths: frozenset[str] = frozenset()) -> None:
        self.app = app
        self.hsts = hsts
        self.docs_paths = docs_paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid.uuid4().hex
        client = scope.get("client")
        client_ip = client[0] if client else None
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        rid_token = request_id_var.set(request_id)
        ip_token = client_ip_var.set(client_ip)
        structlog.contextvars.bind_contextvars(request_id=request_id)

        path: str = scope.get("path", "")
        started = time.perf_counter()
        status = 500
        response_started = False

        async def send_wrapper(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                message.setdefault("headers", [])
                headers = MutableHeaders(scope=message)
                for name, value in _BASE_SECURITY_HEADERS.items():
                    headers[name] = value
                if path not in self.docs_paths:
                    headers["Content-Security-Policy"] = _API_CSP
                if self.hsts:
                    headers["Strict-Transport-Security"] = _HSTS
                headers["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            log.exception("unhandled_exception", method=scope.get("method"), path=path)
            if response_started:
                raise
            response = error_json(500, AppError.code, AppError.message, request_id=request_id)
            await response(scope, receive, send_wrapper)
        finally:
            log.info(
                "http_request",
                method=scope.get("method"),
                path=path,
                status=status,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
                client_ip=client_ip,
                user_id=state.get("user_id"),
            )
            structlog.contextvars.unbind_contextvars("request_id")
            request_id_var.reset(rid_token)
            client_ip_var.reset(ip_token)


class BodySizeLimitMiddleware:
    """Rejects bodies above the limit before the application reads them.

    Chunked bodies are refused (411): every legitimate client of this API sends Content-Length, and
    a declared length lets us reject oversized payloads without buffering them. ``overrides`` gives an
    exact (method, path) its own limit: the routes that take a file (a proof of payment, up to 5 MiB);
    every other request keeps ``max_bytes``.
    """

    def __init__(
        self, app: ASGIApp, *, max_bytes: int, overrides: Mapping[tuple[str, str], int] | None = None
    ) -> None:
        limits = dict(overrides or {})
        if max_bytes <= 0 or any(limit <= 0 for limit in limits.values()):
            raise ValueError("a body size limit is a positive number of bytes")
        self.app = app
        self.max_bytes = max_bytes
        self.overrides = {(method.upper(), path): limit for (method, path), limit in limits.items()}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        if "transfer-encoding" in headers:
            await error_json(411, "LENGTH_REQUIRED", "A Content-Length header is required.")(
                scope, receive, send
            )
            return
        declared = headers.get("content-length")
        if declared is not None:
            if not declared.isdigit():
                await error_json(400, "BAD_REQUEST", "The request is invalid.")(scope, receive, send)
                return
            limit = self.overrides.get((scope["method"], scope["path"]), self.max_bytes)
            if int(declared) > limit:
                await error_json(413, "PAYLOAD_TOO_LARGE", "The request body is too large.")(
                    scope, receive, send
                )
                return
        await self.app(scope, receive, send)
