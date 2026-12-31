"""What every Kopi service shares: its audit events, the stale-version refusal, inserts that a unique
constraint may refuse (a code taken by a concurrent request is the same 409 as one taken before), the
``Idempotency-Key`` rules (DESIGN.md section 11) and the longest period a list or card covers."""

from __future__ import annotations

import re
import uuid
from datetime import date, timedelta
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, Conflict, FieldError, ValidationFailed
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.identity.principal import Principal
from app.infrastructure.models import Base


def event(
    principal: Principal,
    *,
    action: str,
    resource_type: str,
    resource_id: uuid.UUID,
    business_unit_id: uuid.UUID | None,
    metadata: dict[str, Any] | None = None,
) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=business_unit_id,
        metadata=metadata or {},
    )


def version_conflict() -> Conflict:
    return Conflict("The record was changed by someone else. Reload and try again.", code="VERSION_CONFLICT")


def code_taken() -> Conflict:
    return Conflict("This code is already used in the unit.", code="CODE_TAKEN")


async def add_unique(session: AsyncSession, row: Base, *, constraint: str, error: AppError) -> None:
    """Insert ``row``; a violation of ``constraint`` becomes ``error`` (any other violation is raised)."""
    try:
        async with session.begin_nested():
            session.add(row)
    except IntegrityError as exc:
        if violated_constraint(exc) == constraint:
            raise error from None
        raise


def violated_constraint(exc: IntegrityError) -> str | None:
    """The constraint PostgreSQL named (asyncpg's error is the cause of the DB-API error SQLAlchemy wraps)."""
    for candidate in (exc.orig, getattr(exc.orig, "__cause__", None)):
        name = getattr(candidate, "constraint_name", None)
        if isinstance(name, str):
            return name
    return None


# ---------------------------------------------------------------------- idempotency and periods
IDEMPOTENCY_KEY = re.compile(r"\A[A-Za-z0-9._:-]{8,100}\Z")
MAX_PERIOD_DAYS = 366


class PeriodTooLong(AppError):
    status_code, code, message = (
        400,
        "PERIOD_TOO_LONG",
        "A period covers at most 366 days and does not end before it starts.",
    )


def check_idempotency_key(key: str) -> None:
    if not IDEMPOTENCY_KEY.match(key):
        raise ValidationFailed(field_errors=[FieldError(field="Idempotency-Key", code="invalid")])


def key_reused() -> Conflict:
    return Conflict("This Idempotency-Key was used for a different request.", code="IDEMPOTENCY_KEY_REUSED")


def check_period(start: date, end: date) -> None:
    """``start`` to ``end`` inclusive: at most 366 days, never backwards (400 ``PERIOD_TOO_LONG``)."""
    if end < start or end - start >= timedelta(days=MAX_PERIOD_DAYS):
        raise PeriodTooLong()
