"""Receipts (docs/phase-4/DESIGN.md section 5.12).

* Every verified payment with cash gets one receipt, made in the verification transaction: numbered
  ``KWT/YYYY/NNNN`` (``numbering.py``: per unit and Jakarta year, without gaps), printed once with the issuer
  of the invoice's document profile and stored in PostgreSQL with its SHA-256 (``pdf_store.py``). A payment
  that only records PPh 23 withheld by the client has no receipt: no money changed hands.
* When its payment is reversed, the receipt becomes ``VOID`` and keeps its number; the replacement payment
gets a
  new receipt.
* Read with ``clients.invoices.read``, like the invoices they pay. Audit ``client.receipt.issued`` and
  ``client.receipt.voided`` (numbers, amounts as decimal strings and ids).
"""

from __future__ import annotations

import asyncio
import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, NotFound
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.assets.views import user_names
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.documents import DocumentTooLong, Issuer, ReceiptDocument, render_receipt
from app.domains.clients.numbering import DocumentKind, next_number
from app.domains.clients.pdf_store import pdf_bytes, pdf_filename, store_pdf
from app.domains.clients.pricing import rupiah_text
from app.domains.clients.units import visible
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import (
    Client,
    ClientDocumentProfile,
    ClientInvoice,
    ClientPayment,
    ClientProject,
    ClientReceipt,
)

RESOURCE_TYPE = "client_receipt"
MAX_PAGE_SIZE = 50


class ReceiptStatus(StrEnum):
    ISSUED = "ISSUED"
    VOID = "VOID"


@dataclass(frozen=True, slots=True)
class ReceiptView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    number: str
    payment_id: uuid.UUID
    invoice_id: uuid.UUID
    invoice_number: str
    invoice_kind: str
    client_id: uuid.UUID
    client_name: str
    amount: Decimal
    currency_code: str
    issued_on: date
    status: str
    issued_by_id: uuid.UUID
    issued_by_name: str
    issued_at: datetime
    voided_by_id: uuid.UUID | None
    voided_by_name: str | None
    voided_at: datetime | None


@dataclass(frozen=True, slots=True)
class ReceiptPage:
    items: builtins.list[ReceiptView]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class ReceiptPdf:
    filename: str
    content: bytes


async def receipt_views(
    session: AsyncSession, receipts: Sequence[ClientReceipt]
) -> builtins.list[ReceiptView]:
    """The views of ``receipts``, in their order."""
    if not receipts:
        return []
    rows = {
        row.payment_id: row
        for row in await session.execute(
            select(
                ClientPayment.id.label("payment_id"),
                ClientInvoice.id.label("invoice_id"),
                ClientInvoice.number,
                ClientInvoice.kind,
                Client.id.label("client_id"),
                Client.display_name,
            )
            .join(ClientInvoice, ClientInvoice.id == ClientPayment.invoice_id)
            .join(ClientProject, ClientProject.id == ClientInvoice.client_project_id)
            .join(Client, Client.id == ClientProject.client_id)
            .where(ClientPayment.id.in_({receipt.payment_id for receipt in receipts}))
        )
    }
    names = await user_names(
        session,
        {receipt.issued_by for receipt in receipts}
        | {receipt.voided_by for receipt in receipts if receipt.voided_by is not None},
    )
    views = []
    for receipt in receipts:
        row = rows[receipt.payment_id]
        views.append(
            ReceiptView(
                id=receipt.id,
                business_unit_id=receipt.business_unit_id,
                number=receipt.number,
                payment_id=receipt.payment_id,
                invoice_id=row.invoice_id,
                invoice_number=row.number,
                invoice_kind=row.kind,
                client_id=row.client_id,
                client_name=row.display_name,
                amount=receipt.amount,
                currency_code=receipt.currency_code,
                issued_on=receipt.issued_on,
                status=receipt.status,
                issued_by_id=receipt.issued_by,
                issued_by_name=names.get(receipt.issued_by, ""),
                issued_at=receipt.issued_at,
                voided_by_id=receipt.voided_by,
                voided_by_name=None if receipt.voided_by is None else names.get(receipt.voided_by, ""),
                voided_at=receipt.voided_at,
            )
        )
    return views


def receipt_event(
    principal: Principal, receipt: ClientReceipt, action: str, metadata: dict[str, Any]
) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type=RESOURCE_TYPE,
        resource_id=str(receipt.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=receipt.business_unit_id,
        metadata=metadata,
    )


async def issue_receipt(
    session: AsyncSession,
    principal: Principal,
    *,
    payment: ClientPayment,
    invoice: ClientInvoice,
    today: date,
    now: datetime,
) -> tuple[ClientReceipt, str]:
    """Number, print and store the receipt of a payment being verified (the caller's transaction): (the
    receipt, the SHA-256 of its PDF). The issuer is the document profile the invoice was printed with."""
    profile = await session.get(ClientDocumentProfile, invoice.profile_id)
    project = await session.get(ClientProject, invoice.client_project_id)
    client = None if project is None else await session.get(Client, project.client_id)
    if profile is None or project is None or client is None:  # pragma: no cover - foreign keys
        raise NotFound()
    number = await next_number(session, invoice.business_unit_id, DocumentKind.KWT, today)
    document = ReceiptDocument(
        number=number,
        received_on=payment.received_on,
        issuer=Issuer(
            business_name=profile.business_name,
            address=profile.address,
            phone=profile.phone,
            email=profile.email,
            npwp=profile.npwp,
        ),
        client_name=client.display_name,
        cash_amount=payment.cash_amount,
        invoice_number=invoice.number,
        project_title=project.title,
        withholding_amount=payment.withholding_amount,
        withholding_reference=payment.withholding_ref,
    )
    try:
        pdf = await asyncio.to_thread(render_receipt, document)
    except DocumentTooLong:  # pragma: no cover - a receipt is one page of bounded fields
        raise Conflict("The receipt does not fit the PDF page limit.", code="DOCUMENT_TOO_LONG") from None
    file = await store_pdf(
        session,
        business_unit_id=invoice.business_unit_id,
        made_by=principal.user_id,
        purpose="RECEIPT_PDF",
        content=pdf,
        now=now,
    )
    receipt = ClientReceipt(
        id=uuid.uuid4(),
        business_unit_id=invoice.business_unit_id,
        number=number,
        payment_id=payment.id,
        amount=payment.cash_amount,
        currency_code="IDR",
        issued_on=today,
        status=ReceiptStatus.ISSUED.value,
        pdf_file_id=file.id,
        issued_by=principal.user_id,
        issued_at=now,
        voided_by=None,
        voided_at=None,
        updated_at=now,
    )
    session.add(receipt)
    await session.flush()
    return receipt, file.sha256


async def receipt_of(
    session: AsyncSession, payment_id: uuid.UUID, *, for_update: bool = False
) -> ClientReceipt | None:
    statement = select(ClientReceipt).where(ClientReceipt.payment_id == payment_id)
    if for_update:
        statement = statement.with_for_update(key_share=True).execution_options(populate_existing=True)
    return (await session.execute(statement)).scalar_one_or_none()


def receipt_issued_event(principal: Principal, receipt: ClientReceipt, pdf_sha256: str) -> AuditEvent:
    return receipt_event(
        principal,
        receipt,
        "client.receipt.issued",
        {
            "number": receipt.number,
            "payment_id": str(receipt.payment_id),
            "amount": rupiah_text(receipt.amount),
            "pdf_sha256": pdf_sha256,
        },
    )


class ReceiptService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        payment_id: uuid.UUID | None,
        status: ReceiptStatus | None,
        limit: int,
        cursor: str | None,
    ) -> ReceiptPage:
        """Newest first (``issued_at``, then id)."""
        units = await self._authorizer.units_for(
            principal, Permission.CLIENTS_INVOICES_READ, business_unit_id, action="client.receipt.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(ClientReceipt).where(ClientReceipt.business_unit_id.in_(units))
        if payment_id is not None:
            statement = statement.where(ClientReceipt.payment_id == payment_id)
        if status is not None:
            statement = statement.where(ClientReceipt.status == status.value)
        if cursor:
            issued_at, last_id = decode_cursor(cursor)
            statement = statement.where(
                tuple_(ClientReceipt.issued_at, ClientReceipt.id) < tuple_(issued_at, last_id)
            )
        statement = statement.order_by(ClientReceipt.issued_at.desc(), ClientReceipt.id.desc())
        receipts = builtins.list((await uow.session.execute(statement.limit(limit + 1))).scalars())
        page = receipts[:limit]
        next_cursor = encode_cursor(page[-1].issued_at, page[-1].id) if len(receipts) > limit else None
        return ReceiptPage(items=await receipt_views(uow.session, page), next_cursor=next_cursor)

    async def get(self, uow: UnitOfWork, principal: Principal, receipt_id: uuid.UUID) -> ReceiptView:
        receipt = await self._visible(uow.session, principal, receipt_id, "client.receipt.get")
        return (await receipt_views(uow.session, [receipt]))[0]

    async def pdf(self, uow: UnitOfWork, principal: Principal, receipt_id: uuid.UUID) -> ReceiptPdf:
        receipt = await self._visible(uow.session, principal, receipt_id, "client.receipt.pdf")
        content = await pdf_bytes(uow.session, receipt.pdf_file_id, receipt.business_unit_id)
        if content is None:  # pragma: no cover - written in the transaction that issued the receipt
            raise NotFound()
        return ReceiptPdf(filename=pdf_filename(receipt.number), content=content)

    async def _visible(
        self, session: AsyncSession, principal: Principal, receipt_id: uuid.UUID, action: str
    ) -> ClientReceipt:
        return await visible(
            session,
            principal,
            ClientReceipt,
            receipt_id,
            Permission.CLIENTS_INVOICES_READ,
            authorizer=self._authorizer,
            action=action,
        )


__all__ = [
    "ReceiptPage",
    "ReceiptPdf",
    "ReceiptService",
    "ReceiptStatus",
    "ReceiptView",
    "issue_receipt",
    "receipt_event",
    "receipt_issued_event",
    "receipt_of",
    "receipt_views",
]
