"""Client payments and receipts (docs/phase-4/DESIGN.md sections 5.8 and 5.12).

A payment is recorded by one person and verified by another with a step-up (401 ``STEP_UP_REQUIRED``); a
verified payment with cash gets a numbered receipt whose PDF is served by ``GET /client-receipts/{id}/pdf``
from the database, never by an object-storage URL. Amounts are whole rupiah strings, never typed by a
model."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Query
from fastapi import Response as RawResponse

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.client_schemas import (
    ClientRef,
    PaymentCreate,
    PaymentInvoiceRef,
    PaymentOut,
    PaymentPageOut,
    PaymentReason,
    PaymentStateName,
    PaymentVerify,
    ProjectRefOut,
    ProofRefOut,
    ReceiptOut,
    ReceiptPageOut,
    ReceiptRefOut,
    ReceiptStatusName,
    WithholdingRefAdd,
    WithholdingReferenceOut,
)
from app.api.v1.schemas import UserRef
from app.domains.clients.payments import PaymentInput, PaymentMethod, PaymentState, PaymentView, ProofRef
from app.domains.clients.pricing import parse_rupiah, rupiah_text
from app.domains.clients.receipts import ReceiptStatus, ReceiptView

router = APIRouter(prefix="/client-payments", tags=["clients"])
receipts_router = APIRouter(prefix="/client-receipts", tags=["clients"])

IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]


def _user(user_id: uuid.UUID | None, name: str | None) -> UserRef | None:
    return None if user_id is None else UserRef(id=user_id, display_name=name or "")


def _proof(proof: ProofRef | None) -> ProofRefOut | None:
    if proof is None:
        return None
    return ProofRefOut.model_validate(
        {
            "id": proof.id,
            "purpose": proof.purpose,
            "mime_type": proof.mime_type,
            "scan_status": proof.scan_status,
        }
    )


def payment_out(view: PaymentView) -> PaymentOut:
    figures = view.withholding_reference
    return PaymentOut.model_validate(
        {
            "id": view.id,
            "business_unit_id": view.business_unit_id,
            "invoice": PaymentInvoiceRef.model_validate(
                {"id": view.invoice_id, "number": view.invoice_number, "kind": view.invoice_kind}
            ),
            "project": ProjectRefOut(id=view.client_project_id, code=view.project_code),
            "client": ClientRef(id=view.client_id, display_name=view.client_name),
            "cash_amount": rupiah_text(view.cash_amount),
            "withholding_amount": rupiah_text(view.withholding_amount),
            "applied_amount": rupiah_text(view.applied_amount),
            "currency_code": "IDR",
            "received_on": view.received_on,
            "method": view.method,
            "note": view.note,
            "withholding_ref": view.withholding_ref,
            "withholding_ref_added_by": _user(
                view.withholding_ref_added_by_id, view.withholding_ref_added_by_name
            ),
            "withholding_ref_added_at": view.withholding_ref_added_at,
            "withholding_reference": WithholdingReferenceOut(
                two_percent=rupiah_text(figures.two_percent),
                four_percent=rupiah_text(figures.four_percent),
                matches=figures.matches,
            ),
            "payment_proof": _proof(view.payment_proof),
            "withholding_proof": _proof(view.withholding_proof),
            "status": view.status,
            "recorded_by": UserRef(id=view.recorded_by_id, display_name=view.recorded_by_name),
            "recorded_at": view.recorded_at,
            "verified_by": _user(view.verified_by_id, view.verified_by_name),
            "verified_at": view.verified_at,
            "bank_reference": view.bank_reference,
            "duplicate_reference_acknowledged": view.duplicate_reference_acknowledged,
            "rejected_by": _user(view.rejected_by_id, view.rejected_by_name),
            "rejected_at": view.rejected_at,
            "reject_reason": view.reject_reason,
            "reversed_by": _user(view.reversed_by_id, view.reversed_by_name),
            "reversed_at": view.reversed_at,
            "reverse_reason": view.reverse_reason,
            "receipt": None
            if view.receipt is None
            else ReceiptRefOut.model_validate(
                {"id": view.receipt.id, "number": view.receipt.number, "status": view.receipt.status}
            ),
            "updated_at": view.updated_at,
            "version": view.version,
        }
    )


def receipt_out(view: ReceiptView) -> ReceiptOut:
    return ReceiptOut.model_validate(
        {
            "id": view.id,
            "business_unit_id": view.business_unit_id,
            "number": view.number,
            "payment_id": view.payment_id,
            "invoice": {"id": view.invoice_id, "number": view.invoice_number, "kind": view.invoice_kind},
            "client": {"id": view.client_id, "display_name": view.client_name},
            "amount": rupiah_text(view.amount),
            "currency_code": "IDR",
            "issued_on": view.issued_on,
            "status": view.status,
            "issued_by": {"id": view.issued_by_id, "display_name": view.issued_by_name},
            "issued_at": view.issued_at,
            "voided_by": _user(view.voided_by_id, view.voided_by_name),
            "voided_at": view.voided_at,
        }
    )


# ---------------------------------------------------------------------- payments
@router.get("", response_model=PaymentPageOut)
async def list_payments(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    invoice_id: uuid.UUID | None = None,
    client_project_id: uuid.UUID | None = None,
    status: PaymentStateName | None = None,
    withholding_ref_missing: bool = False,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> PaymentPageOut:
    """Newest first. ``withholding_ref_missing=true``: PPh 23 withheld and no slip number recorded yet."""
    page = await services.client_payments.list(
        uow,
        principal,
        business_unit_id=business_unit_id,
        invoice_id=invoice_id,
        client_project_id=client_project_id,
        status=None if status is None else PaymentState(status),
        limit=limit,
        cursor=cursor,
        withholding_ref_missing=withholding_ref_missing,
    )
    return PaymentPageOut(items=[payment_out(view) for view in page.items], next_cursor=page.next_cursor)


@router.post("", status_code=201, response_model=PaymentOut)
async def record_payment(
    body: PaymentCreate,
    idempotency_key: IdempotencyKey,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> PaymentOut:
    """Waits for verification by another person; a retry with the same key returns the same payment."""
    view = await services.client_payments.record(
        uow,
        principal,
        PaymentInput(
            invoice_id=body.invoice_id,
            cash_amount=parse_rupiah(body.cash_amount),
            withholding_amount=parse_rupiah(body.withholding_amount),
            withholding_ref=body.withholding_ref,
            received_on=body.received_on,
            method=PaymentMethod(body.method),
            note=body.note,
            payment_proof_file_id=body.payment_proof_file_id,
            withholding_proof_file_id=body.withholding_proof_file_id,
        ),
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    return payment_out(view)


@router.get("/{payment_id}", response_model=PaymentOut)
async def get_payment(
    payment_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PaymentOut:
    return payment_out(await services.client_payments.get(uow, principal, payment_id))


@router.post("/{payment_id}/verify", response_model=PaymentOut)
async def verify_payment(
    payment_id: uuid.UUID, body: PaymentVerify, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PaymentOut:
    """Finance or the Owner, not the person who recorded it, with a step-up; cash gets a receipt."""
    view = await services.client_payments.verify(
        uow,
        principal,
        payment_id,
        bank_reference=body.bank_reference,
        acknowledge_duplicate_reference=body.acknowledge_duplicate_reference,
    )
    await uow.commit()
    return payment_out(view)


@router.post("/{payment_id}/reject", response_model=PaymentOut)
async def reject_payment(
    payment_id: uuid.UUID, body: PaymentReason, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PaymentOut:
    """With a step-up, like verification; the recorder may reject their own entry (no money moves)."""
    view = await services.client_payments.reject(uow, principal, payment_id, reason=body.reason)
    await uow.commit()
    return payment_out(view)


@router.post("/{payment_id}/reverse", response_model=PaymentOut)
async def reverse_payment(
    payment_id: uuid.UUID, body: PaymentReason, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> PaymentOut:
    """Someone other than its verifier, with a step-up; its receipt becomes VOID."""
    view = await services.client_payments.reverse(uow, principal, payment_id, reason=body.reason)
    await uow.commit()
    return payment_out(view)


@router.post("/{payment_id}/withholding-ref", response_model=PaymentOut)
async def add_withholding_ref(
    payment_id: uuid.UUID,
    body: WithholdingRefAdd,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> PaymentOut:
    """The withholding slip that came after the payment: added once."""
    view = await services.client_payments.add_withholding_ref(
        uow,
        principal,
        payment_id,
        withholding_ref=body.withholding_ref,
        withholding_proof_file_id=body.withholding_proof_file_id,
    )
    await uow.commit()
    return payment_out(view)


# ---------------------------------------------------------------------- receipts
@receipts_router.get("", response_model=ReceiptPageOut)
async def list_receipts(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    payment_id: uuid.UUID | None = None,
    status: ReceiptStatusName | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> ReceiptPageOut:
    """Newest first."""
    page = await services.client_receipts.list(
        uow,
        principal,
        business_unit_id=business_unit_id,
        payment_id=payment_id,
        status=None if status is None else ReceiptStatus(status),
        limit=limit,
        cursor=cursor,
    )
    return ReceiptPageOut(items=[receipt_out(view) for view in page.items], next_cursor=page.next_cursor)


@receipts_router.get("/{receipt_id}", response_model=ReceiptOut)
async def get_receipt(
    receipt_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> ReceiptOut:
    return receipt_out(await services.client_receipts.get(uow, principal, receipt_id))


@receipts_router.get(
    "/{receipt_id}/pdf",
    response_class=RawResponse,
    responses={
        200: {"content": {"application/pdf": {}}, "description": "The receipt PDF, as an attachment."}
    },
)
async def receipt_pdf(
    receipt_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RawResponse:
    pdf = await services.client_receipts.pdf(uow, principal, receipt_id)
    return RawResponse(
        content=pdf.content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{pdf.filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )
