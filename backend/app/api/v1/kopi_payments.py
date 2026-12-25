"""KOPI BUKA TUTUP payments and refunds (docs/phase-5/DESIGN.md sections 5.4, 5.5 and 11).

Reading payments and refunds needs ``kopi.orders.read``. Recording and reversing a payment needs
``kopi.orders.manage`` and returns the order with its money; asking for, paying out and cancelling a refund
needs ``kopi.refunds.request``; approving or rejecting one ``kopi.refunds.approve`` with step-up. Recording a
payment and asking for a refund take an ``Idempotency-Key``: the same key with the same body returns what the
first request made, a different body is a 409 ``IDEMPOTENCY_KEY_REUSED``. The money is derived in SQL.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import APIRouter

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.kopi_orders import IdempotencyKey, order_out, payment_out
from app.api.v1.kopi_schemas import (
    KopiPaymentIn,
    KopiPaymentListOut,
    KopiPaymentReverseIn,
    KopiRefundApproveIn,
    KopiRefundCancelIn,
    KopiRefundCompleteIn,
    KopiRefundIn,
    KopiRefundListOut,
    KopiRefundOut,
    KopiRefundRejectIn,
    OrderOut,
    RefundStatusName,
)
from app.domains.clients.pricing import rupiah_text
from app.domains.kopi.payments import PaymentInput, PaymentMethod
from app.domains.kopi.refund_status import RefundStatus
from app.domains.kopi.refunds import RefundInput, RefundView

router = APIRouter(prefix="/kopi", tags=["kopi"])


def refund_out(refund: RefundView) -> KopiRefundOut:
    return KopiRefundOut(
        id=refund.id,
        business_unit_id=refund.business_unit_id,
        order_id=refund.order_id,
        order_number=refund.order_number,
        amount=rupiah_text(refund.amount),
        method=refund.method,
        reason=refund.reason,
        status=refund.status,
        requested_by=refund.requested_by,
        requested_at=refund.requested_at,
        decided_by=refund.decided_by,
        decided_at=refund.decided_at,
        decision_reason=refund.decision_reason,
        own_request=refund.own_request,
        completed_by=refund.completed_by,
        completed_at=refund.completed_at,
        completed_business_date=refund.completed_business_date,
        reference=refund.reference,
        cancelled_by=refund.cancelled_by,
        cancelled_at=refund.cancelled_at,
        cancel_reason=refund.cancel_reason,
        version=refund.version,
    )


# ---------------------------------------------------------------------- payments
@router.get("/orders/{order_id}/payments", response_model=KopiPaymentListOut)
async def list_payments(
    order_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> KopiPaymentListOut:
    """Every payment of the order, reversed ones included, in the order they were recorded."""
    payments = await services.kopi_payments.list(uow, principal, order_id)
    return KopiPaymentListOut(payments=[payment_out(payment) for payment in payments])


@router.post("/orders/{order_id}/payments", status_code=201, response_model=OrderOut)
async def record_payment(
    order_id: uuid.UUID,
    body: KopiPaymentIn,
    idempotency_key: IdempotencyKey,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> OrderOut:
    """Record money received for a confirmed or finished order; never more than what is left to pay."""
    order = await services.kopi_payments.record(
        uow,
        principal,
        order_id,
        PaymentInput(
            method=PaymentMethod(body.method), amount=Decimal(body.amount), reference=body.reference
        ),
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    return order_out(order)


@router.post("/payments/{payment_id}/reverse", response_model=OrderOut)
async def reverse_payment(
    payment_id: uuid.UUID,
    body: KopiPaymentReverseIn,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> OrderOut:
    """Reverse a payment recorded by mistake; it stays on the order as ``DIBALIK`` with its reason."""
    order = await services.kopi_payments.reverse(uow, principal, payment_id, reason=body.reason)
    await uow.commit()
    return order_out(order)


# ---------------------------------------------------------------------- refunds
@router.get("/refunds", response_model=KopiRefundListOut)
async def list_refunds(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    status: RefundStatusName | None = None,
) -> KopiRefundListOut:
    """The refunds of the units whose orders the person reads, oldest first."""
    refunds = await services.kopi_refunds.list(
        uow,
        principal,
        business_unit_id=business_unit_id,
        status=None if status is None else RefundStatus(status),
    )
    return KopiRefundListOut(refunds=[refund_out(refund) for refund in refunds])


@router.get("/orders/{order_id}/refunds", response_model=KopiRefundListOut)
async def list_order_refunds(
    order_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> KopiRefundListOut:
    refunds = await services.kopi_refunds.list_for_order(uow, principal, order_id)
    return KopiRefundListOut(refunds=[refund_out(refund) for refund in refunds])


@router.post("/orders/{order_id}/refunds", status_code=201, response_model=KopiRefundOut)
async def request_refund(
    order_id: uuid.UUID,
    body: KopiRefundIn,
    idempotency_key: IdempotencyKey,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> KopiRefundOut:
    """Ask for a refund of money received; the Owner approves it before the money leaves."""
    refund = await services.kopi_refunds.request(
        uow,
        principal,
        order_id,
        RefundInput(amount=Decimal(body.amount), method=PaymentMethod(body.method), reason=body.reason),
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    return refund_out(refund)


@router.post("/refunds/{refund_id}/approve", response_model=KopiRefundOut)
async def approve_refund(
    refund_id: uuid.UUID,
    body: KopiRefundApproveIn,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> KopiRefundOut:
    """Approve a refund with step-up; someone other than its requester, except the global Owner."""
    refund = await services.kopi_refunds.approve(uow, principal, refund_id)
    await uow.commit()
    return refund_out(refund)


@router.post("/refunds/{refund_id}/reject", response_model=KopiRefundOut)
async def reject_refund(
    refund_id: uuid.UUID,
    body: KopiRefundRejectIn,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> KopiRefundOut:
    """Reject a refund with a reason and step-up."""
    refund = await services.kopi_refunds.reject(uow, principal, refund_id, reason=body.reason)
    await uow.commit()
    return refund_out(refund)


@router.post("/refunds/{refund_id}/complete", response_model=KopiRefundOut)
async def complete_refund(
    refund_id: uuid.UUID,
    body: KopiRefundCompleteIn,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> KopiRefundOut:
    """Record that an approved refund was paid out; a transfer names its bank reference."""
    refund = await services.kopi_refunds.complete(uow, principal, refund_id, reference=body.reference)
    await uow.commit()
    return refund_out(refund)


@router.post("/refunds/{refund_id}/cancel", response_model=KopiRefundOut)
async def cancel_refund(
    refund_id: uuid.UUID,
    body: KopiRefundCancelIn,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> KopiRefundOut:
    """Cancel a request, or an approval that was not paid out, with a reason."""
    refund = await services.kopi_refunds.cancel(uow, principal, refund_id, reason=body.reason)
    await uow.commit()
    return refund_out(refund)
