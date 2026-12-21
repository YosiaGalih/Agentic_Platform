"""Client invoices (docs/phase-4/DESIGN.md sections 5.7, 6, 11 and 13).

* Issued by a holder of ``clients.invoices.issue`` (Sales/CS, Finance, the Owner) from an ``ACCEPTED`` quote
  of an ``OPEN`` client project: a base quote is invoiced as ``DP`` and ``FINAL``, an additional quote as one
  ``ADDITIONAL`` invoice. The amount is never typed: the accepted version's ``dp_amount``, ``final_amount`` or
  ``total`` (computed by ``pricing.py`` when the version was priced). A zero amount is 409
  ``NOTHING_TO_INVOICE``; a kind that already has an invoice that is not ``VOID`` is 409 ``INVOICE_EXISTS``.
* Numbered when issued (``INV/2026/0001``, ``numbering.py``: per unit and Jakarta year, without gaps). Due on
  the issue date for a DP; otherwise after ``due_in_days`` (default 7, 0 to 30). The PDF is rendered once with
  the unit's active document profile and bank account, whose id the invoice keeps, and stored in PostgreSQL
  (``pdf_store.py``). An ``Idempotency-Key`` makes a retry return the same invoice without a new number.
* ``paid_amount``, ``outstanding`` and ``payment_status`` (``UNPAID``, ``PARTIALLY_PAID``, ``PAID``) come from
  SQL: the sum of the invoice's ``VERIFIED`` payments (cash plus PPh 23 withheld). Only an ``ISSUED`` invoice
  is owed.
* Voided by a holder of ``clients.invoices.void`` (Finance, the Owner) with a reason and a step-up, only while
  it is ``ISSUED`` and has no payment ``PENDING_VERIFICATION`` or ``VERIFIED`` (409 ``INVOICE_HAS_PAYMENTS``).
  Its number stays used; a replacement gets a new one.
* Read with ``clients.invoices.read``. Audit ``client.invoice.issued`` and ``client.invoice.voided``: numbers,
  amounts as decimal strings and ids, never the void reason.
* Locks, in this order: the quote, then its project (issue); the invoice (void). Recording a payment (Task
  12) locks the invoice too, so a void and a new payment happen one after the other.
"""

from __future__ import annotations

import asyncio
import builtins
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import bindparam, select, text, tuple_
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, StepUpRequired, ValidationFailed
from app.core.logging import get_logger
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.agents.canonical import payload_hash
from app.domains.assets.uploads import IDEMPOTENCY_KEY
from app.domains.assets.views import user_names
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.documents import (
    BankAccount,
    DocumentLine,
    DocumentTooLong,
    InvoiceDocument,
    Issuer,
    render_invoice,
)
from app.domains.clients.numbering import DocumentKind, jakarta_today, next_number
from app.domains.clients.pdf_store import pdf_bytes, pdf_filename, store_pdf
from app.domains.clients.pricing import rupiah_text
from app.domains.clients.profile import active_profile
from app.domains.clients.projects import ProjectLifecycle
from app.domains.clients.quote_status import QuoteStatus
from app.domains.clients.text import clean_reason
from app.domains.clients.units import require_permission, visible
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import (
    Client,
    ClientDocumentProfile,
    ClientInvoice,
    ClientPayment,
    ClientProject,
    ClientQuote,
    ClientQuoteLine,
    ClientQuoteVersion,
)

log = get_logger("kbt.clients.invoices")

RESOURCE_TYPE = "client_invoice"
MAX_PAGE_SIZE = 50
DEFAULT_DUE_DAYS = 7
MAX_DUE_DAYS = 30
VOID_REASON_MAX = 500


class InvoiceKind(StrEnum):
    DP = "DP"
    FINAL = "FINAL"
    ADDITIONAL = "ADDITIONAL"


class InvoiceState(StrEnum):
    ISSUED = "ISSUED"
    VOID = "VOID"
    CLOSED = "CLOSED"


class PaymentStatus(StrEnum):
    UNPAID = "UNPAID"
    PARTIALLY_PAID = "PARTIALLY_PAID"
    PAID = "PAID"


# Payments that block a void: one waiting for verification may still be verified.
_HOLDING_PAYMENTS = ("PENDING_VERIFICATION", "VERIFIED")

_PAYMENT_FIGURES = text(
    """
    SELECT i.id, x.paid,
           CASE WHEN i.state = 'ISSUED' THEN greatest(i.amount - x.paid, 0) ELSE 0 END AS outstanding,
           CASE WHEN x.paid >= i.amount THEN 'PAID' WHEN x.paid > 0 THEN 'PARTIALLY_PAID' ELSE 'UNPAID' END
               AS payment_status
    FROM app.client_invoices i
    CROSS JOIN LATERAL (
        SELECT COALESCE(sum(p.cash_amount + p.withholding_amount), 0) AS paid
        FROM app.client_payments p WHERE p.invoice_id = i.id AND p.status = 'VERIFIED'
    ) x
    WHERE i.id = ANY(:ids)
    """
).bindparams(bindparam("ids", type_=ARRAY(UUID(as_uuid=True))))


@dataclass(frozen=True, slots=True)
class InvoiceView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    number: str
    kind: str
    state: str
    payment_status: str
    amount: Decimal
    paid_amount: Decimal
    outstanding: Decimal
    currency_code: str
    issued_on: date
    due_on: date
    quote_id: uuid.UUID
    quote_number: str
    quote_version_no: int
    client_project_id: uuid.UUID
    project_code: str
    client_id: uuid.UUID
    client_name: str
    issued_by_id: uuid.UUID
    issued_by_name: str
    issued_at: datetime
    voided_by_id: uuid.UUID | None
    voided_by_name: str | None
    voided_at: datetime | None
    void_reason: str | None
    updated_at: datetime
    version: int


@dataclass(frozen=True, slots=True)
class InvoicePage:
    items: builtins.list[InvoiceView]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class InvoicePdf:
    filename: str
    content: bytes


async def invoice_views(
    session: AsyncSession, invoices: Sequence[ClientInvoice]
) -> builtins.list[InvoiceView]:
    """The views of ``invoices``, in their order: payment figures in one SQL statement."""
    if not invoices:
        return []
    ids = [invoice.id for invoice in invoices]
    figures = {row.id: row for row in await session.execute(_PAYMENT_FIGURES, {"ids": ids})}
    quotes = {
        row.id: row
        for row in await session.execute(
            select(ClientQuote.id, ClientQuote.number).where(
                ClientQuote.id.in_({invoice.quote_id for invoice in invoices})
            )
        )
    }
    versions = {
        row.id: row.version_no
        for row in await session.execute(
            select(ClientQuoteVersion.id, ClientQuoteVersion.version_no).where(
                ClientQuoteVersion.id.in_({invoice.quote_version_id for invoice in invoices})
            )
        )
    }
    projects = {
        row.id: row
        for row in await session.execute(
            select(ClientProject.id, ClientProject.code, ClientProject.client_id).where(
                ClientProject.id.in_({invoice.client_project_id for invoice in invoices})
            )
        )
    }
    clients = {
        row.id: row.display_name
        for row in await session.execute(
            select(Client.id, Client.display_name).where(
                Client.id.in_({project.client_id for project in projects.values()})
            )
        )
    }
    names = await user_names(
        session,
        {invoice.issued_by for invoice in invoices}
        | {invoice.voided_by for invoice in invoices if invoice.voided_by is not None},
    )
    views = []
    for invoice in invoices:
        figure = figures[invoice.id]
        project = projects[invoice.client_project_id]
        views.append(
            InvoiceView(
                id=invoice.id,
                business_unit_id=invoice.business_unit_id,
                number=invoice.number,
                kind=invoice.kind,
                state=invoice.state,
                payment_status=figure.payment_status,
                amount=invoice.amount,
                paid_amount=Decimal(figure.paid),
                outstanding=Decimal(figure.outstanding),
                currency_code=invoice.currency_code,
                issued_on=invoice.issued_on,
                due_on=invoice.due_on,
                quote_id=invoice.quote_id,
                quote_number=quotes[invoice.quote_id].number or "",
                quote_version_no=versions[invoice.quote_version_id],
                client_project_id=invoice.client_project_id,
                project_code=project.code,
                client_id=project.client_id,
                client_name=clients.get(project.client_id, ""),
                issued_by_id=invoice.issued_by,
                issued_by_name=names.get(invoice.issued_by, ""),
                issued_at=invoice.issued_at,
                voided_by_id=invoice.voided_by,
                voided_by_name=None if invoice.voided_by is None else names.get(invoice.voided_by, ""),
                voided_at=invoice.voided_at,
                void_reason=invoice.void_reason,
                updated_at=invoice.updated_at,
                version=invoice.version,
            )
        )
    return views


def invoice_event(
    principal: Principal, invoice: ClientInvoice, action: str, metadata: dict[str, Any]
) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type=RESOURCE_TYPE,
        resource_id=str(invoice.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=invoice.business_unit_id,
        metadata=metadata,
    )


def _key_reused() -> Conflict:
    return Conflict("This Idempotency-Key was used for a different request.", code="IDEMPOTENCY_KEY_REUSED")


def _invoice_exists() -> Conflict:
    return Conflict("This quote already has an invoice of that kind.", code="INVOICE_EXISTS")


def _due_on(kind: InvoiceKind, issued_on: date, due_in_days: int | None) -> date:
    if kind is InvoiceKind.DP:
        return issued_on  # a down payment is due when it is asked for
    days = DEFAULT_DUE_DAYS if due_in_days is None else due_in_days
    return issued_on + timedelta(days=days)


class InvoiceService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    # ------------------------------------------------------------------ issue
    async def issue(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        quote_id: uuid.UUID,
        kind: InvoiceKind,
        due_in_days: int | None,
        idempotency_key: str,
    ) -> InvoiceView:
        """Input (400) → permission (403) → replay → quote and project state, amount, duplicate (409)."""
        action = "client.invoice.issue"
        if not IDEMPOTENCY_KEY.match(idempotency_key):
            raise ValidationFailed(field_errors=[FieldError(field="Idempotency-Key", code="invalid")])
        if due_in_days is not None and not 0 <= due_in_days <= MAX_DUE_DAYS:
            raise ValidationFailed(field_errors=[FieldError(field="due_in_days", code="out_of_range")])
        session = uow.session
        quote = await visible(
            session,
            principal,
            ClientQuote,
            quote_id,
            Permission.CLIENTS_INVOICES_READ,
            authorizer=self._authorizer,
            action=action,
            for_update=True,  # one invoice of a quote at a time: the duplicate check below holds
        )
        await require_permission(
            principal,
            quote,
            Permission.CLIENTS_INVOICES_ISSUE,
            resource_type="client_quote",
            authorizer=self._authorizer,
            action=action,
        )
        fingerprint = payload_hash(
            {"quote_id": str(quote.id), "kind": kind.value, "due_in_days": due_in_days}
        )
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        base = quote.client_project_id is None
        if (kind is InvoiceKind.ADDITIONAL) == base:
            raise ValidationFailed(field_errors=[FieldError(field="kind", code="invalid")])
        if quote.status != QuoteStatus.ACCEPTED.value or quote.current_version_id is None:
            raise Conflict("Only an accepted quote is invoiced.", code="QUOTE_NOT_ACCEPTED")
        project = await self._project_of(session, quote)
        if project.lifecycle != ProjectLifecycle.OPEN.value:
            raise Conflict("The client project is no longer open.", code="PROJECT_NOT_OPEN")
        version = (
            await session.execute(
                select(ClientQuoteVersion).where(ClientQuoteVersion.id == quote.current_version_id)
            )
        ).scalar_one()
        amount = {
            InvoiceKind.DP: version.dp_amount,
            InvoiceKind.FINAL: version.final_amount,
            InvoiceKind.ADDITIONAL: version.total,
        }[kind]
        if amount <= 0:
            raise Conflict("The accepted quote asks nothing for this invoice.", code="NOTHING_TO_INVOICE")
        if await self._has_open_invoice(session, quote.id, kind):
            raise _invoice_exists()
        profile = await active_profile(session, quote.business_unit_id)
        if profile is None:
            raise Conflict("The unit has no active document profile.", code="DOCUMENT_PROFILE_MISSING")
        client = await session.get(Client, project.client_id)
        if client is None or quote.number is None:  # pragma: no cover - foreign key and numbered check
            raise NotFound()
        today = jakarta_today(self._clock)
        due_on = _due_on(kind, today, due_in_days)
        number = await next_number(session, quote.business_unit_id, DocumentKind.INV, today)
        lines = (
            await session.execute(
                select(ClientQuoteLine)
                .where(ClientQuoteLine.version_id == version.id)
                .order_by(ClientQuoteLine.position)
            )
        ).scalars()
        document = _invoice_document(
            number, kind, today, due_on, amount, profile, client, project, quote.number, version, list(lines)
        )
        try:
            pdf = await asyncio.to_thread(render_invoice, document)
        except DocumentTooLong:
            raise Conflict("The invoice does not fit the PDF page limit.", code="DOCUMENT_TOO_LONG") from None
        now = self._clock.now()
        file = await store_pdf(
            session,
            business_unit_id=quote.business_unit_id,
            made_by=principal.user_id,
            purpose="INVOICE_PDF",
            content=pdf,
            now=now,
        )
        invoice = ClientInvoice(
            id=uuid.uuid4(),
            business_unit_id=quote.business_unit_id,
            number=number,
            kind=kind.value,
            client_project_id=project.id,
            quote_id=quote.id,
            quote_version_id=version.id,
            amount=amount,
            currency_code="IDR",
            issued_on=today,
            due_on=due_on,
            state=InvoiceState.ISSUED.value,
            profile_id=profile.id,
            pdf_file_id=file.id,
            issued_by=principal.user_id,
            issued_at=now,
            voided_by=None,
            voided_at=None,
            void_reason=None,
            void_step_up_at=None,
            closed_at=None,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            updated_at=now,
            version=1,
        )
        try:
            async with session.begin_nested():
                session.add(invoice)
                await session.flush()
        except IntegrityError:
            # The same key committed by a concurrent request (the quote lock makes a duplicate kind rare).
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            raise _invoice_exists() from None
        uow.record(
            invoice_event(
                principal,
                invoice,
                "client.invoice.issued",
                {
                    "number": number,
                    "kind": kind.value,
                    "quote_id": str(quote.id),
                    "client_project_id": str(project.id),
                    "amount": rupiah_text(amount),
                    "due_on": due_on.isoformat(),
                    "pdf_sha256": file.sha256,
                },
            )
        )
        return (await invoice_views(session, [invoice]))[0]

    # ------------------------------------------------------------------ void
    async def void(
        self, uow: UnitOfWork, principal: Principal, invoice_id: uuid.UUID, *, reason: str
    ) -> InvoiceView:
        """Permission (403) → state and payments (409) → reason (400) → step-up (401)."""
        action = "client.invoice.void"
        session = uow.session
        invoice = await self._visible(session, principal, invoice_id, action, for_update=True)
        await require_permission(
            principal,
            invoice,
            Permission.CLIENTS_INVOICES_VOID,
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )
        if invoice.state != InvoiceState.ISSUED.value:
            raise Conflict("Only an issued invoice is voided.", code="INVOICE_NOT_ISSUED")
        holding = (
            await session.execute(
                select(ClientPayment.id)
                .where(ClientPayment.invoice_id == invoice.id, ClientPayment.status.in_(_HOLDING_PAYMENTS))
                .limit(1)
            )
        ).scalar_one_or_none()
        if holding is not None:
            raise Conflict(
                "The invoice has a payment that is verified or waiting for verification.",
                code="INVOICE_HAS_PAYMENTS",
            )
        cleaned = clean_reason(reason, max_length=VOID_REASON_MAX)
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()
        now = self._clock.now()
        invoice.state = InvoiceState.VOID.value
        invoice.voided_by = principal.user_id
        invoice.voided_at = now
        invoice.void_reason = cleaned
        # When the session last proved MFA: within the step-up window (checked above).
        invoice.void_step_up_at = principal.session.auth_time
        invoice.updated_at = now
        invoice.version += 1
        await session.flush()
        uow.record(
            invoice_event(
                principal,
                invoice,
                "client.invoice.voided",
                {"number": invoice.number, "kind": invoice.kind, "step_up": True},
            )
        )
        return (await invoice_views(session, [invoice]))[0]

    # ------------------------------------------------------------------ read
    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        client_project_id: uuid.UUID | None,
        quote_id: uuid.UUID | None,
        state: InvoiceState | None,
        limit: int,
        cursor: str | None,
        client_id: uuid.UUID | None = None,
    ) -> InvoicePage:
        """Newest first (``issued_at``, then id); ``client_id`` keeps the invoices of that client's
        projects."""
        units = await self._authorizer.units_for(
            principal, Permission.CLIENTS_INVOICES_READ, business_unit_id, action="client.invoice.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(ClientInvoice).where(ClientInvoice.business_unit_id.in_(units))
        if client_project_id is not None:
            statement = statement.where(ClientInvoice.client_project_id == client_project_id)
        if client_id is not None:
            statement = statement.where(
                ClientInvoice.client_project_id.in_(
                    select(ClientProject.id).where(ClientProject.client_id == client_id)
                )
            )
        if quote_id is not None:
            statement = statement.where(ClientInvoice.quote_id == quote_id)
        if state is not None:
            statement = statement.where(ClientInvoice.state == state.value)
        if cursor:
            issued_at, last_id = decode_cursor(cursor)
            statement = statement.where(
                tuple_(ClientInvoice.issued_at, ClientInvoice.id) < tuple_(issued_at, last_id)
            )
        statement = statement.order_by(ClientInvoice.issued_at.desc(), ClientInvoice.id.desc())
        invoices = builtins.list((await uow.session.execute(statement.limit(limit + 1))).scalars())
        page = invoices[:limit]
        next_cursor = encode_cursor(page[-1].issued_at, page[-1].id) if len(invoices) > limit else None
        return InvoicePage(items=await invoice_views(uow.session, page), next_cursor=next_cursor)

    async def get(self, uow: UnitOfWork, principal: Principal, invoice_id: uuid.UUID) -> InvoiceView:
        invoice = await self._visible(uow.session, principal, invoice_id, "client.invoice.get")
        return (await invoice_views(uow.session, [invoice]))[0]

    async def pdf(self, uow: UnitOfWork, principal: Principal, invoice_id: uuid.UUID) -> InvoicePdf:
        invoice = await self._visible(uow.session, principal, invoice_id, "client.invoice.pdf")
        content = await pdf_bytes(uow.session, invoice.pdf_file_id, invoice.business_unit_id)
        if content is None:  # pragma: no cover - written in the transaction that issued the invoice
            raise NotFound()
        return InvoicePdf(filename=pdf_filename(invoice.number), content=content)

    # ------------------------------------------------------------------ helpers
    async def _visible(
        self,
        session: AsyncSession,
        principal: Principal,
        invoice_id: uuid.UUID,
        action: str,
        *,
        for_update: bool = False,
    ) -> ClientInvoice:
        return await visible(
            session,
            principal,
            ClientInvoice,
            invoice_id,
            Permission.CLIENTS_INVOICES_READ,
            authorizer=self._authorizer,
            action=action,
            for_update=for_update,
        )

    @staticmethod
    async def _project_of(session: AsyncSession, quote: ClientQuote) -> ClientProject:
        """The quote's client project, locked after the quote (the order cancellation keeps too)."""
        condition = (
            ClientProject.base_quote_id == quote.id
            if quote.client_project_id is None
            else ClientProject.id == quote.client_project_id
        )
        project = (
            await session.execute(
                select(ClientProject)
                .where(condition)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if project is None:  # pragma: no cover - accepting a quote makes or extends its project
            raise NotFound()
        return project

    @staticmethod
    async def _has_open_invoice(session: AsyncSession, quote_id: uuid.UUID, kind: InvoiceKind) -> bool:
        found = (
            await session.execute(
                select(ClientInvoice.id)
                .where(
                    ClientInvoice.quote_id == quote_id,
                    ClientInvoice.kind == kind.value,
                    ClientInvoice.state != InvoiceState.VOID.value,
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        return found is not None

    @staticmethod
    async def _replay(
        session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> InvoiceView | None:
        existing = (
            await session.execute(
                select(ClientInvoice)
                .where(
                    ClientInvoice.issued_by == principal.user_id,
                    ClientInvoice.idempotency_key == idempotency_key,
                )
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if existing is None:
            return None
        if existing.request_fingerprint != fingerprint:
            raise _key_reused()
        return (await invoice_views(session, [existing]))[0]


def _invoice_document(
    number: str,
    kind: InvoiceKind,
    issued_on: date,
    due_on: date,
    amount: Decimal,
    profile: ClientDocumentProfile,
    client: Client,
    project: ClientProject,
    quote_number: str,
    version: ClientQuoteVersion,
    lines: Sequence[ClientQuoteLine],
) -> InvoiceDocument:
    return InvoiceDocument(
        number=number,
        kind=kind.value,
        issued_on=issued_on,
        due_on=due_on,
        issuer=Issuer(
            business_name=profile.business_name,
            address=profile.address,
            phone=profile.phone,
            email=profile.email,
            npwp=profile.npwp,
        ),
        bank=BankAccount(
            bank_name=profile.bank_name,
            account_number=profile.bank_account_number,
            account_holder=profile.bank_account_holder,
        ),
        client_name=client.display_name,
        project_title=project.title,
        quote_number=quote_number,
        quote_version=version.version_no,
        lines=tuple(
            DocumentLine(
                name=line.item_name,
                quantity=line.quantity,
                unit_price=line.unit_price,
                line_total=line.line_total,
                revision_allowance=line.revision_allowance,
            )
            for line in lines
        ),
        quote_total=version.total,
        dp_percent=version.dp_percent,
        amount_due=amount,
    )


__all__ = [
    "InvoiceKind",
    "InvoicePage",
    "InvoicePdf",
    "InvoiceService",
    "InvoiceState",
    "InvoiceView",
    "PaymentStatus",
    "invoice_views",
]
