"""What the adapters of the Anthropic API share: the client, the usage of a reply, and what a failure means.

The key is passed in from the worker's secret file and never logged: a failure is a code, the HTTP status and
the request id. SDK retries are off, so every attempt goes through a queue of ours with its own
reservation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import anthropic
import httpx2

from app.domains.agents.pricing import TokenUsage

# Pinned: the SDK would otherwise honour an inherited ANTHROPIC_BASE_URL and send the key elsewhere.
DEFAULT_BASE_URL = "https://api.anthropic.com"
_TRANSIENT_STATUSES = frozenset({408, 409, 429})
_TRANSIENT_KINDS = frozenset({"overloaded_error", "api_error", "rate_limit_error", "timeout_error"})
# Failures before any byte of the request left: no connection was made (DNS, TCP, TLS handshake, proxy
# CONNECT) or none came free in the pool. Nothing can have been billed, so the reservation is released.
# Every other transport failure (read/write errors, timeouts mid-request) may have been billed.
_NOT_SENT_ERRORS = (httpx2.ConnectError, httpx2.ProxyError)
_NOT_SENT_TIMEOUTS = (httpx2.ConnectTimeout, httpx2.PoolTimeout)


@dataclass(frozen=True)
class Failure:
    code: str
    transient: bool
    status: int | None = None
    request_id: str | None = None
    request_sent: bool = True


def make_client(
    api_key: str, *, transport: httpx2.AsyncBaseTransport | None = None, base_url: str | None = None
) -> anthropic.AsyncAnthropic:
    http_client = anthropic.DefaultAsyncHttpxClient(transport=transport) if transport is not None else None
    return anthropic.AsyncAnthropic(
        api_key=api_key, max_retries=0, http_client=http_client, base_url=base_url or DEFAULT_BASE_URL
    )


def usage_of(value: Any) -> TokenUsage:
    return TokenUsage(
        input_tokens=int(getattr(value, "input_tokens", 0) or 0),
        output_tokens=int(getattr(value, "output_tokens", 0) or 0),
        cache_read_tokens=int(getattr(value, "cache_read_input_tokens", 0) or 0),
        cache_write_tokens=int(getattr(value, "cache_creation_input_tokens", 0) or 0),
    )


def _error_kind(body: object) -> str:
    error = body.get("error") if isinstance(body, dict) else None
    kind = error.get("type") if isinstance(error, dict) else None
    known = {*_TRANSIENT_KINDS, "invalid_request_error", "authentication_error", "permission_error"}
    return kind if isinstance(kind, str) and kind in known else "error"


def failure_of(exc: anthropic.APIError | httpx2.RequestError) -> Failure:
    """Transport errors arrive wrapped by the SDK while the request is made, and bare while a stream is
    read."""
    cause = exc.__cause__ if isinstance(exc, anthropic.APIError) else exc
    if isinstance(exc, anthropic.APITimeoutError | httpx2.TimeoutException):
        if isinstance(cause, _NOT_SENT_TIMEOUTS):
            return Failure("connect_timeout", transient=True, request_sent=False)
        return Failure("timeout", transient=True)
    if isinstance(exc, anthropic.APIStatusError):
        status = int(exc.status_code)
        if status < 400:  # the stream had begun, so the call is billed as far as it came
            kind = _error_kind(exc.body)
            return Failure(f"stream_{kind}", transient=kind in _TRANSIENT_KINDS, request_id=exc.request_id)
        transient = status in _TRANSIENT_STATUSES or status >= 500
        return Failure(f"http_{status}", transient=transient, status=status, request_id=exc.request_id)
    if isinstance(cause, _NOT_SENT_ERRORS):
        return Failure("connect_failed", transient=True, request_sent=False)
    return Failure("connection_error", transient=True)
