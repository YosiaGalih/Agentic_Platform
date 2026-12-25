"""Refunds of cancelled client projects (docs/phase-4/DESIGN.md sections 5.13 and 6).

Finance (or the Owner) asks for a refund of at most the cash received; the Owner approves or rejects it with a
step-up (401 ``STEP_UP_REQUIRED``) before any money leaves; the transfer is made by hand outside the
application and then recorded with its day and bank reference, or the approved refund is cancelled. Amounts
are whole rupiah strings, never typed by a model."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.client_quotes import IdempotencyKey
from app.api.v1.client_schemas import (
    ClientRef,
    ProjectRefOut,
    RefundComplete,
    RefundCreate,
    RefundOut,
    RefundPageOut,
    RefundReason,
    RefundStatusName,
)
from app.api.v1.schemas import UserRef
from app.domains.clients.pricing import parse_rupiah, rupiah_text
from app.domains.clients.refunds import RefundStatus, RefundView

router = APIRouter(prefix="/client-refunds", tags=["clients"])


def _user(user_id: uuid.UUID | None, name: str | None) -> UserRef | None:
    return None if user_id is None else UserRef(id=user_id, display_name=name or "")


def refund_out(view: RefundView) -> RefundOut:
    return RefundOut.model_validate(
        {
            "id": view.id,
            "business_unit_id": view.business_unit_id,
            "project": ProjectRefOut(id=view.project_id, code=view.project_code),
            "client": ClientRef(id=view.client_id, display_name=view.client_name),
            "amount": rupiah_text(view.amount),
            "currency_code": view.currency_code,
            "reason": view.reason,
            "status": view.status,
            "requested_by": UserRef(id=view.requested_by_id, display_name=view.requested_by_name),
            "requested_at": view.requested_at,
            "decided_by": _user(view.decided_by_id, view.decided_by_name),
            "decided_at": view.decided_at,
            "reject_reason": view.reject_reason,
            "completed_by": _user(view.completed_by_id, view.completed_by_name),
            "completed_at": view.completed_at,
            "paid_on": view.paid_on,
            "bank_reference": view.bank_reference,
            "cancelled_by": _user(view.cancelled_by_id, view.cancelled_by_name),
            "cancelled_at": view.cancelled_at,
            "cancel_reason": view.cancel_reason,
            "updated_at": view.updated_at,
            "version": view.version,
        }
    )


@router.get("", response_model=RefundPageOut)
async def list_refunds(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    client_project_id: uuid.UUID | None = None,
    status: RefundStatusName | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> RefundPageOut:
    """Newest first."""
    page = await services.client_refunds.list(
        uow,
        principal,
        business_unit_id=business_unit_id,
        client_project_id=client_project_id,
        status=None if status is None else RefundStatus(status),
        limit=limit,
        cursor=cursor,
    )
    return RefundPageOut(items=[refund_out(view) for view in page.items], next_cursor=page.next_cursor)


@router.post("", status_code=status.HTTP_201_CREATED, response_model=RefundOut)
async def request_refund(
    body: RefundCreate,
    idempotency_key: IdempotencyKey,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> RefundOut:
    """Waits for the Owner's approval; a retry with the same key returns the same refund."""
    view = await services.client_refunds.request(
        uow,
        principal,
        client_project_id=body.client_project_id,
        amount=parse_rupiah(body.amount),
        reason=body.reason,
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    return refund_out(view)


@router.get("/{refund_id}", response_model=RefundOut)
async def get_refund(
    refund_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RefundOut:
    return refund_out(await services.client_refunds.get(uow, principal, refund_id))


@router.post("/{refund_id}/approve", response_model=RefundOut)
async def approve_refund(
    refund_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RefundOut:
    """The Owner, not the requester (the global Owner excepted), with a recent step-up."""
    view = await services.client_refunds.approve(uow, principal, refund_id)
    await uow.commit()
    return refund_out(view)


@router.post("/{refund_id}/reject", response_model=RefundOut)
async def reject_refund(
    refund_id: uuid.UUID, body: RefundReason, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RefundOut:
    view = await services.client_refunds.reject(uow, principal, refund_id, reason=body.reason)
    await uow.commit()
    return refund_out(view)


@router.post("/{refund_id}/complete", response_model=RefundOut)
async def complete_refund(
    refund_id: uuid.UUID, body: RefundComplete, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RefundOut:
    """Records a transfer made outside the application; the application never sends money."""
    view = await services.client_refunds.complete(
        uow, principal, refund_id, paid_on=body.paid_on, bank_reference=body.bank_reference
    )
    await uow.commit()
    return refund_out(view)


@router.post("/{refund_id}/cancel", response_model=RefundOut)
async def cancel_refund(
    refund_id: uuid.UUID, body: RefundReason, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RefundOut:
    """An approved refund that was not transferred after all."""
    view = await services.client_refunds.cancel(uow, principal, refund_id, reason=body.reason)
    await uow.commit()
    return refund_out(view)
