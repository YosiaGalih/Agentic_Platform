"""Read access to the audit log (newest first, keyset pagination on ``seq``)."""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import FieldError, ValidationFailed
from app.infrastructure.models import AuditLog

MAX_PAGE_SIZE = 200


@dataclass(frozen=True)
class AuditFilters:
    action: str | None = None
    outcome: str | None = None
    actor_user_id: uuid.UUID | None = None
    business_unit_id: uuid.UUID | None = None


@dataclass(frozen=True)
class AuditEntryView:
    id: uuid.UUID
    seq: int
    occurred_at: datetime
    actor_type: str
    actor_user_id: uuid.UUID | None
    business_unit_id: uuid.UUID | None
    action: str
    resource_type: str
    resource_id: str | None
    outcome: str
    reason_code: str | None
    request_id: str | None
    metadata: dict[str, Any]


_MAX_SEQ = 2**63 - 1  # audit_log.seq is a bigint: a larger number would fail in the driver, not here


def encode_cursor(seq: int) -> str:
    return base64.urlsafe_b64encode(json.dumps({"s": seq}).encode()).rstrip(b"=").decode()


def decode_cursor(cursor: str) -> int:
    invalid = ValidationFailed(field_errors=[FieldError(field="cursor", code="invalid_cursor")])
    if len(cursor) > 100:
        raise invalid
    try:
        data = json.loads(base64.urlsafe_b64decode((cursor + "=" * (-len(cursor) % 4)).encode("ascii")))
        seq = data["s"]
    except (ValueError, KeyError, TypeError, UnicodeEncodeError, binascii.Error) as exc:
        raise invalid from exc
    if not isinstance(seq, int) or isinstance(seq, bool) or not 1 <= seq <= _MAX_SEQ:
        raise invalid
    return seq


async def list_entries(
    session: AsyncSession, filters: AuditFilters, *, limit: int, cursor: str | None
) -> tuple[list[AuditEntryView], str | None]:
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    stmt = select(AuditLog)
    if filters.action:
        stmt = stmt.where(AuditLog.action == filters.action)
    if filters.outcome:
        stmt = stmt.where(AuditLog.outcome == filters.outcome)
    if filters.actor_user_id:
        stmt = stmt.where(AuditLog.actor_user_id == filters.actor_user_id)
    if filters.business_unit_id:
        stmt = stmt.where(AuditLog.business_unit_id == filters.business_unit_id)
    if cursor:
        stmt = stmt.where(AuditLog.seq < decode_cursor(cursor))
    rows = (await session.execute(stmt.order_by(AuditLog.seq.desc()).limit(limit + 1))).scalars().all()
    items = [
        AuditEntryView(
            id=row.id,
            seq=row.seq,
            occurred_at=row.occurred_at,
            actor_type=row.actor_type,
            actor_user_id=row.actor_user_id,
            business_unit_id=row.business_unit_id,
            action=row.action,
            resource_type=row.resource_type,
            resource_id=row.resource_id,
            outcome=row.outcome,
            reason_code=row.reason_code,
            request_id=row.request_id,
            metadata=row.safe_metadata if isinstance(row.safe_metadata, dict) else {},
        )
        for row in rows[:limit]
    ]
    next_cursor = encode_cursor(items[-1].seq) if len(rows) > limit and items else None
    return items, next_cursor
