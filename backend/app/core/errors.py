"""Stable error contract: ``{code, message, request_id, field_errors?}``.

Error responses never contain stack traces, SQL, prompts, tokens or secret values.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from redis.exceptions import RedisError
from sqlalchemy.exc import IntegrityError, InterfaceError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import get_logger
from app.core.request_context import current_request_id

log = get_logger(__name__)


class FieldError(BaseModel):
    field: str
    code: str


class ErrorResponse(BaseModel):
    code: str
    message: str
    request_id: str
    field_errors: list[FieldError] | None = None
    # What a conflict conflicts with, such as document numbers: values the application made, never input.
    details: dict[str, list[str]] | None = None


class AppError(Exception):
    status_code: int = 500
    code: str = "INTERNAL_ERROR"
    message: str = "An unexpected error occurred."

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        field_errors: Sequence[FieldError] | None = None,
        headers: Mapping[str, str] | None = None,
        details: Mapping[str, Sequence[str]] | None = None,
    ) -> None:
        self.message = message or type(self).message
        self.code = code or type(self).code
        self.field_errors = list(field_errors) if field_errors else None
        self.headers = dict(headers) if headers else None
        self.details = {key: list(values) for key, values in details.items()} if details else None
        super().__init__(self.message)


class ValidationFailed(AppError):
    status_code, code, message = 400, "VALIDATION_FAILED", "The request is invalid."


class AuthRequired(AppError):
    status_code, code, message = 401, "AUTH_REQUIRED", "Authentication is required."


class SessionExpired(AppError):
    status_code, code, message = 401, "SESSION_EXPIRED", "Your session has expired. Please sign in again."


class StepUpRequired(AppError):
    status_code, code, message = 401, "STEP_UP_REQUIRED", "Recent multi-factor authentication is required."


class PermissionDenied(AppError):
    status_code, code, message = (
        403,
        "PERMISSION_DENIED",
        "You do not have permission to perform this action.",
    )


class ScopeDenied(AppError):
    status_code, code, message = 403, "SCOPE_DENIED", "You do not have access to this business unit."


class CsrfFailed(AppError):
    status_code, code, message = 403, "CSRF_FAILED", "The request failed cross-site request forgery checks."


class NotFound(AppError):
    status_code, code, message = 404, "NOT_FOUND", "The requested resource was not found."


class DeliveryUnavailable(AppError):
    """Every refused redeem of a delivery link, whatever the cause: the answer never tells whether the link
    exists or why it cannot be used."""

    status_code, code, message = (
        404,
        "DELIVERY_UNAVAILABLE",
        "This link cannot be used. Ask whoever sent it for a new one.",
    )


class Conflict(AppError):
    status_code, code, message = 409, "CONFLICT", "The request conflicts with the current state."


class PayloadTooLarge(AppError):
    status_code, code, message = 413, "PAYLOAD_TOO_LARGE", "The request body is too large."


class UnsupportedMediaType(AppError):
    status_code, code, message = (
        415,
        "UNSUPPORTED_MEDIA_TYPE",
        "The request body has an unsupported content type.",
    )


class RateLimited(AppError):
    status_code, code, message = 429, "RATE_LIMITED", "Too many requests. Please retry later."


class ServiceUnavailable(AppError):
    status_code, code, message = 503, "SERVICE_UNAVAILABLE", "The service is temporarily unavailable."


def error_payload(
    code: str,
    message: str,
    request_id: str | None,
    field_errors: Sequence[FieldError] | None = None,
    details: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    body = ErrorResponse(
        code=code,
        message=message,
        request_id=request_id or "unknown",
        field_errors=list(field_errors) if field_errors else None,
        details=details,
    )
    return body.model_dump(exclude_none=True)


def error_json(
    status_code: int,
    code: str,
    message: str,
    *,
    request_id: str | None = None,
    field_errors: Sequence[FieldError] | None = None,
    headers: Mapping[str, str] | None = None,
    details: dict[str, list[str]] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=error_payload(code, message, request_id or current_request_id(), field_errors, details),
        headers=dict(headers) if headers else None,
    )


_LOCATIONS = frozenset({"body", "query", "path", "header", "cookie"})


def _field_name(loc: Sequence[Any]) -> str:
    """Dotted path of the offending field without its location, e.g. ``title`` or ``cursor``.

    Matches the field names the domain services use; ``body`` alone means the whole body.
    """
    parts = [str(part) for part in loc]
    if len(parts) > 1 and parts[0] in _LOCATIONS:
        parts = parts[1:]
    return ".".join(parts) or "request"


async def _handle_app_error(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, AppError):  # pragma: no cover - registered for AppError only
        raise exc
    return error_json(
        exc.status_code,
        exc.code,
        exc.message,
        field_errors=exc.field_errors,
        headers=exc.headers,
        details=exc.details,
    )


async def _handle_validation_error(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):  # pragma: no cover
        raise exc
    # Pydantic errors include the rejected input; never echo it back (it may contain secrets).
    fields = [
        FieldError(field=_field_name(err.get("loc", ())), code=str(err.get("type", "invalid")))
        for err in exc.errors()
    ]
    return error_json(400, ValidationFailed.code, ValidationFailed.message, field_errors=fields[:50])


_HTTP_STATUS_CODES = {
    400: ("BAD_REQUEST", "The request is invalid."),
    404: ("NOT_FOUND", NotFound.message),
    405: ("METHOD_NOT_ALLOWED", "The method is not allowed for this resource."),
    413: ("PAYLOAD_TOO_LARGE", PayloadTooLarge.message),
}


async def _handle_http_exception(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):  # pragma: no cover
        raise exc
    code, message = _HTTP_STATUS_CODES.get(
        exc.status_code, ("HTTP_ERROR", "The request could not be processed.")
    )
    return error_json(exc.status_code, code, message, headers=getattr(exc, "headers", None))


# SQLSTATEs of transactions PostgreSQL aborted because of a concurrent one (serialization failure,
# deadlock). The asyncpg dialect reports them as ``OperationalError``; they are conflicts, not outages.
_CONCURRENCY_SQLSTATES = frozenset({"40001", "40P01"})


async def _handle_dependency_unavailable(_: Request, exc: Exception) -> JSONResponse:
    sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
    if sqlstate in _CONCURRENCY_SQLSTATES:
        log.warning("concurrent_update_conflict", sqlstate=sqlstate)
        return error_json(409, Conflict.code, Conflict.message)
    # Database/Redis outages and timeouts: details go to the log only (they can contain DSNs).
    log.error("dependency_unavailable", error_type=type(exc).__name__)
    return error_json(503, ServiceUnavailable.code, ServiceUnavailable.message)


async def _handle_integrity_error(_: Request, exc: Exception) -> JSONResponse:
    constraint = getattr(getattr(exc, "orig", None), "constraint_name", None)
    log.warning("integrity_conflict", constraint=constraint)
    return error_json(409, Conflict.code, Conflict.message)


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
    app.add_exception_handler(IntegrityError, _handle_integrity_error)
    for exc_type in (OperationalError, InterfaceError, RedisError, ConnectionError, TimeoutError):
        app.add_exception_handler(exc_type, _handle_dependency_unavailable)
