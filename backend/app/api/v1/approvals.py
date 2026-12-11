"""Approvals: review the exact payload of a proposed action, then approve (hash-bound) or reject."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.schemas import (
    ApprovalApprove,
    ApprovalOut,
    ApprovalPageOut,
    ApprovalStatusName,
    RequiredReasonBody,
    UserRef,
)
from app.domains.agents.approvals import ApprovalView

router = APIRouter(prefix="/approvals", tags=["approvals"])


def approval_out(view: ApprovalView) -> ApprovalOut:
    return ApprovalOut(
        id=view.id,
        business_unit_id=view.business_unit_id,
        run_id=view.run_id,
        step_id=view.step_id,
        task_id=view.task_id,
        task_title=view.task_title,
        tool_name=view.tool_name,
        risk_level=view.risk_level,
        status=view.status,
        summary=view.summary,
        payload=view.payload,
        payload_hash=view.payload_hash,
        requested_by=UserRef(id=view.requested_by_id, display_name=view.requested_by_name),
        requested_at=view.requested_at,
        expires_at=view.expires_at,
        decided_by=(
            UserRef(id=view.decided_by_id, display_name=view.decided_by_name or "?")
            if view.decided_by_id
            else None
        ),
        decided_at=view.decided_at,
        decision_reason=view.decision_reason,
        can_decide=view.can_decide,
        requires_step_up=view.requires_step_up,
        self_approval=view.self_approval,
    )


@router.get("", response_model=ApprovalPageOut)
async def list_approvals(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    status: ApprovalStatusName | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> ApprovalPageOut:
    page = await services.approvals.list(
        uow, principal, business_unit_id=business_unit_id, status=status, limit=limit, cursor=cursor
    )
    return ApprovalPageOut(items=[approval_out(a) for a in page.items], next_cursor=page.next_cursor)


@router.get("/{approval_id}", response_model=ApprovalOut)
async def get_approval(
    approval_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ApprovalOut:
    return approval_out(await services.approvals.get(uow, principal, approval_id))


@router.post("/{approval_id}/approve", response_model=ApprovalOut)
async def approve(
    approval_id: uuid.UUID, body: ApprovalApprove, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ApprovalOut:
    view = await services.approvals.approve(
        uow, principal, approval_id, payload_hash=body.payload_hash, reason=body.reason
    )
    await uow.commit()
    return approval_out(view)


@router.post("/{approval_id}/reject", response_model=ApprovalOut)
async def reject(
    approval_id: uuid.UUID,
    body: RequiredReasonBody,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> ApprovalOut:
    view = await services.approvals.reject(uow, principal, approval_id, reason=body.reason)
    await uow.commit()
    return approval_out(view)
