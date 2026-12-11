"""Audit log read API (``audit.read``, GLOBAL)."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from app.api.deps import UowDep, require_global
from app.api.v1.schemas import AuditEntryOut, AuditPage
from app.domains.audit.query import AuditFilters, list_entries
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal

router = APIRouter(prefix="/audit-logs", tags=["audit"])

AuditReader = Annotated[Principal, Depends(require_global(Permission.AUDIT_READ))]


@router.get("", response_model=AuditPage)
async def list_audit_logs(
    _: AuditReader,
    uow: UowDep,
    action: Annotated[str | None, Query(max_length=160, pattern=r"^[a-z0-9_.]+$")] = None,
    outcome: Literal["SUCCESS", "DENIED", "FAILED"] | None = None,
    actor_user_id: uuid.UUID | None = None,
    business_unit_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(max_length=100)] = None,
) -> AuditPage:
    items, next_cursor = await list_entries(
        uow.session,
        AuditFilters(
            action=action, outcome=outcome, actor_user_id=actor_user_id, business_unit_id=business_unit_id
        ),
        limit=limit,
        cursor=cursor,
    )
    return AuditPage(
        items=[
            AuditEntryOut(
                id=e.id,
                seq=e.seq,
                occurred_at=e.occurred_at,
                actor_type=e.actor_type,
                actor_user_id=e.actor_user_id,
                business_unit_id=e.business_unit_id,
                action=e.action,
                resource_type=e.resource_type,
                resource_id=e.resource_id,
                outcome=e.outcome,
                reason_code=e.reason_code,
                request_id=e.request_id,
                metadata=e.metadata,
            )
            for e in items
        ],
        next_cursor=next_cursor,
    )
