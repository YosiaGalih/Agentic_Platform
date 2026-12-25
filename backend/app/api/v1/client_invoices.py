"""Client invoices (docs/phase-4/DESIGN.md sections 5.7 and 11).

Issued from an accepted quote (the amount comes from the accepted version, never from the request), numbered
``INV/YYYY/NNNN``, voided with a step-up (401 ``STEP_UP_REQUIRED``). The PDF made when the invoice was issued
is served by ``GET /client-invoices/{id}/pdf`` from the database, never by an object-storage URL."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Query
from fastapi import Response as RawResponse

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.client_schemas import (
    ClientRef,
    InvoiceCreate,
    InvoiceOut,
    InvoicePageOut,
    InvoiceQuoteRef,
    InvoiceStateName,
    InvoiceVoid,
    ProjectRefOut,
)
from app.api.v1.schemas import UserRef
from app.domains.clients.invoices import InvoiceKind, InvoiceState, InvoiceView
from app.domains.clients.pricing import rupiah_text

router = APIRouter(prefix="/client-invoices", tags=["clients"])

IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]


def invoice_out(view: InvoiceView) -> InvoiceOut:
    return InvoiceOut(
        id=view.id,
        business_unit_id=view.business_unit_id,
        number=view.number,
        kind=view.kind,
        state=view.state,
        payment_status=view.payment_status,
        amount=rupiah_text(view.amount),
        paid_amount=rupiah_text(view.paid_amount),
        outstanding=rupiah_text(view.outstanding),
        currency_code="IDR",
        issued_on=view.issued_on,
        due_on=view.due_on,
        quote=InvoiceQuoteRef(id=view.quote_id, number=view.quote_number, version_no=view.quote_version_no),
        project=ProjectRefOut(id=view.client_project_id, code=view.project_code),
        client=ClientRef(id=view.client_id, display_name=view.client_name),
        issued_by=UserRef(id=view.issued_by_id, display_name=view.issued_by_name),
        issued_at=view.issued_at,
        voided_by=None
        if view.voided_by_id is None
        else UserRef(id=view.voided_by_id, display_name=view.voided_by_name or ""),
        voided_at=view.voided_at,
        void_reason=view.void_reason,
        updated_at=view.updated_at,
        version=view.version,
    )


@router.get("", response_model=InvoicePageOut)
async def list_invoices(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    client_id: uuid.UUID | None = None,
    client_project_id: uuid.UUID | None = None,
    quote_id: uuid.UUID | None = None,
    state: InvoiceStateName | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> InvoicePageOut:
    """Newest first, with the payment status of each invoice; ``client_id`` keeps one client's invoices."""
    page = await services.client_invoices.list(
        uow,
        principal,
        business_unit_id=business_unit_id,
        client_id=client_id,
        client_project_id=client_project_id,
        quote_id=quote_id,
        state=None if state is None else InvoiceState(state),
        limit=limit,
        cursor=cursor,
    )
    return InvoicePageOut(items=[invoice_out(view) for view in page.items], next_cursor=page.next_cursor)


@router.post("", status_code=201, response_model=InvoiceOut)
async def issue_invoice(
    body: InvoiceCreate,
    idempotency_key: IdempotencyKey,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> InvoiceOut:
    """Issues and numbers the invoice and renders its PDF; a retry with the same key returns it again."""
    view = await services.client_invoices.issue(
        uow,
        principal,
        quote_id=body.quote_id,
        kind=InvoiceKind(body.kind),
        due_in_days=body.due_in_days,
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    return invoice_out(view)


@router.get("/{invoice_id}", response_model=InvoiceOut)
async def get_invoice(
    invoice_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> InvoiceOut:
    return invoice_out(await services.client_invoices.get(uow, principal, invoice_id))


@router.post("/{invoice_id}/void", response_model=InvoiceOut)
async def void_invoice(
    invoice_id: uuid.UUID, body: InvoiceVoid, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> InvoiceOut:
    """Finance or the Owner, with a step-up, while no payment is verified or waiting for verification."""
    view = await services.client_invoices.void(uow, principal, invoice_id, reason=body.reason)
    await uow.commit()
    return invoice_out(view)


@router.get(
    "/{invoice_id}/pdf",
    response_class=RawResponse,
    responses={
        200: {"content": {"application/pdf": {}}, "description": "The invoice PDF, as an attachment."}
    },
)
async def invoice_pdf(
    invoice_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RawResponse:
    pdf = await services.client_invoices.pdf(uow, principal, invoice_id)
    return RawResponse(
        content=pdf.content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{pdf.filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )
