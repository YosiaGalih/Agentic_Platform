"""Client payments (docs/phase-4/DESIGN.md sections 5.8 and 5.12).

* Recorded by a holder of ``clients.payments.record`` (Sales/CS, Finance, the Owner) against an ``ISSUED``
  invoice or a ``CLOSED`` one (a cancelled project: no longer billed, but money that arrives is still
  recorded), waiting for verification (``PENDING_VERIFICATION``), with an ``Idempotency-Key``. The cash
  received and the PPh 23 the client withheld are kept apart; together (the applied amount) they are more than
  0 and no more than what the invoice still asks for (409 ``OVERPAYMENT``). Only ``VERIFIED`` payments count:
  one that waits may still be rejected. Proofs are files the recording person sent in (``proofs.py``), of the
  right purpose and not found infected or refused by the scan (409 ``PROOF_NOT_CLEAN``); one still being
  scanned may be linked.
* PPh 23 reference figures: 2 % and 4 % of the applied amount (``pricing.py``); ``matches`` says whether the
  withholding is within Rp 1 of either. A mismatch is a warning, never a refusal: the client's slip decides.
* Verified by a holder of ``clients.payments.verify`` (Finance, the Owner) who did not record it (409
  ``SELF_APPROVAL``, audited on its own; the global Owner is exempt and the exemption is audited), with a
  step-up and the bank or cash reference (for a withholding-only entry, the slip number). The invoice row is
  locked, so two verifications never pay more than the invoice; a reference already on another verified
  payment of the unit (compared without case or spaces, serialised on an advisory lock) is refused (409
  ``DUPLICATE_BANK_REFERENCE`` with the invoice numbers) unless the verifier says it is not a duplicate. Cash
  gets a receipt (``receipts.py``) in the same transaction. A proof being scanned or found infected does not
  hold verification up: it rests on the bank statement.
* Rejected by a verifier with a reason (no money moves, so the recording person may reject their own entry).
* Reversed by a verifier other than the one who verified it (the Owner excepted), with a reason and a step-up;
  its receipt becomes ``VOID`` and keeps its number. A verified payment is never edited. On a cancelled
  project (its invoice ``ISSUED`` or ``CLOSED``) the reversal is refused while the refunds asked for would be
  more than the cash left (409 ``REFUND_EXCEEDS_PAID``, ``refunds.py``).
* The withholding slip number (and its file) may come later: added once by a verifier (409
  ``WITHHOLDING_REF_SET``).
* Read with ``clients.invoices.read``. Audit ``client.payment.recorded|verified|rejected|reversed|
  withholding_ref_added``: numbers, amounts as decimal strings and flags; never a reference, note or reason.
* Locks, in this order: the invoice, then the payment; the receipt last. Voiding an invoice takes the invoice
  lock too.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import select, text, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, StepUpRequired, ValidationFailed
from app.core.logging import get_logger
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.agents.canonical import payload_hash
from app.domains.assets.uploads import IDEMPOTENCY_KEY
from app.domains.assets.views import user_names
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.invoices import InvoiceState, invoice_event
from app.domains.clients.numbering import jakarta_today
from app.domains.clients.pricing import applied, rupiah_text, withholding_reference
from app.domains.clients.projects import ProjectLifecycle
from app.domains.clients.proofs import ProofPurpose, ScanStatus
from app.domains.clients.receipts import (
    ReceiptStatus,
    issue_receipt,
    receipt_event,
    receipt_issued_event,
    receipt_of,
)
from app.domains.clients.refunds import exceeds_paid, refundable
from app.domains.clients.text import CLIENT_NOTE_MAX, clean_line, clean_note, clean_reason
from app.domains.clients.units import require_permission, visible
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission, RoleCode
from app.domains.identity.principal import Principal
from app.infrastructure.models import (
    Client,
    ClientDocumentFile,
    ClientInvoice,
    ClientPayment,
    ClientPaymentTransition,
    ClientProject,
    ClientReceipt,
)

log = get_logger("kbt.clients.payments")

RESOURCE_TYPE = "client_payment"
MAX_PAGE_SIZE = 50
REFERENCE_MAX = 100
REASON_MAX = 500
MATCH_TOLERANCE = Decimal(1)  # a slip rounded to the rupiah the other way still matches


class PaymentMethod(StrEnum):
    BANK_TRANSFER = "BANK_TRANSFER"
    CASH = "CASH"
    LAINNYA = "LAINNYA"


class PaymentState(StrEnum):
    PENDING_VERIFICATION = "PENDING_VERIFICATION"
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"
    REVERSED = "REVERSED"


# What the invoice still asks for: its amount less its VERIFIED payments, from SQL.
_REMAINING = text(
    """
    SELECT i.amount - COALESCE((
        SELECT sum(p.cash_amount + p.withholding_amount) FROM app.client_payments p
        WHERE p.invoice_id = i.id AND p.status = 'VERIFIED'
    ), 0) AS remaining
    FROM app.client_invoices i WHERE i.id = :invoice_id
    """
)
# The same reference whatever its case and spaces: one lock and one comparison, both in SQL.
_LOCK_REFERENCE = text(
    "SELECT pg_advisory_xact_lock(hashtextextended('client-payment-reference:' || CAST(:unit AS text) || ':' "
    "|| upper(regexp_replace(:reference, '\\s', '', 'g')), 0))"
)
_SAME_REFERENCE = text(
    """
    SELECT DISTINCT i.number FROM app.client_payments p JOIN app.client_invoices i ON i.id = p.invoice_id
    WHERE p.business_unit_id = :unit AND p.status = 'VERIFIED' AND p.id <> :payment_id
      AND upper(regexp_replace(p.bank_reference, '\\s', '', 'g'))
          = upper(regexp_replace(:reference, '\\s', '', 'g'))
    ORDER BY i.number
    """
)


@dataclass(frozen=True, slots=True)
class PaymentInput:
    invoice_id: uuid.UUID
    cash_amount: Decimal
    withholding_amount: Decimal
    withholding_ref: str | None
    received_on: date
    method: PaymentMethod
    note: str | None
    payment_proof_file_id: uuid.UUID | None
    withholding_proof_file_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class WithholdingFigures:
    two_percent: Decimal
    four_percent: Decimal
    matches: bool | None  # None when nothing was withheld


@dataclass(frozen=True, slots=True)
class ProofRef:
    id: uuid.UUID
    purpose: str
    mime_type: str
    scan_status: str


@dataclass(frozen=True, slots=True)
class ReceiptRef:
    id: uuid.UUID
    number: str
    status: str


@dataclass(frozen=True, slots=True)
class PaymentView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    invoice_id: uuid.UUID
    invoice_number: str
    invoice_kind: str
    client_project_id: uuid.UUID
    project_code: str
    client_id: uuid.UUID
    client_name: str
    cash_amount: Decimal
    withholding_amount: Decimal
    applied_amount: Decimal
    currency_code: str
    received_on: date
    method: str
    note: str | None
    withholding_ref: str | None
    withholding_ref_added_by_id: uuid.UUID | None
    withholding_ref_added_by_name: str | None
    withholding_ref_added_at: datetime | None
    withholding_reference: WithholdingFigures
    payment_proof: ProofRef | None
    withholding_proof: ProofRef | None
    status: str
    recorded_by_id: uuid.UUID
    recorded_by_name: str
    recorded_at: datetime
    verified_by_id: uuid.UUID | None
    verified_by_name: str | None
    verified_at: datetime | None
    bank_reference: str | None
    duplicate_reference_acknowledged: bool
    rejected_by_id: uuid.UUID | None
    rejected_by_name: str | None
    rejected_at: datetime | None
    reject_reason: str | None
    reversed_by_id: uuid.UUID | None
    reversed_by_name: str | None
    reversed_at: datetime | None
    reverse_reason: str | None
    receipt: ReceiptRef | None
    updated_at: datetime
    version: int


@dataclass(frozen=True, slots=True)
class PaymentPage:
    items: builtins.list[PaymentView]
    next_cursor: str | None


def withholding_figures(cash: Decimal, withholding: Decimal) -> WithholdingFigures:
    """PPh 23 at 2 % and 4 % of the applied amount, and whether the withholding is within Rp 1 of either."""
    two, four = withholding_reference(applied(cash, withholding))
    matches = (
        None if withholding == 0 else any(abs(withholding - rate) <= MATCH_TOLERANCE for rate in (two, four))
    )
    return WithholdingFigures(two_percent=two, four_percent=four, matches=matches)


async def payment_views(
    session: AsyncSession, payments: Sequence[ClientPayment]
) -> builtins.list[PaymentView]:
    """The views of ``payments``, in their order."""
    if not payments:
        return []
    invoices = {
        row.id: row
        for row in await session.execute(
            select(
                ClientInvoice.id,
                ClientInvoice.number,
                ClientInvoice.kind,
                ClientProject.id.label("project_id"),
                ClientProject.code,
                Client.id.label("client_id"),
                Client.display_name,
            )
            .join(ClientProject, ClientProject.id == ClientInvoice.client_project_id)
            .join(Client, Client.id == ClientProject.client_id)
            .where(ClientInvoice.id.in_({payment.invoice_id for payment in payments}))
        )
    }
    file_ids = {
        file_id
        for payment in payments
        for file_id in (payment.payment_proof_file_id, payment.withholding_proof_file_id)
        if file_id is not None
    }
    proofs = {
        row.id: ProofRef(id=row.id, purpose=row.purpose, mime_type=row.mime_type, scan_status=row.scan_status)
        for row in (
            await session.execute(
                select(
                    ClientDocumentFile.id,
                    ClientDocumentFile.purpose,
                    ClientDocumentFile.mime_type,
                    ClientDocumentFile.scan_status,
                ).where(ClientDocumentFile.id.in_(file_ids))
            )
            if file_ids
            else []
        )
    }
    receipts = {
        receipt.payment_id: ReceiptRef(id=receipt.id, number=receipt.number, status=receipt.status)
        for receipt in (
            await session.execute(
                select(ClientReceipt).where(
                    ClientReceipt.payment_id.in_({payment.id for payment in payments})
                )
            )
        ).scalars()
    }
    people = {
        person
        for payment in payments
        for person in (
            payment.recorded_by,
            payment.verified_by,
            payment.rejected_by,
            payment.reversed_by,
            payment.withholding_ref_added_by,
        )
        if person is not None
    }
    names = await user_names(session, people)

    def name(person: uuid.UUID | None) -> str | None:
        return None if person is None else names.get(person, "")

    views = []
    for payment in payments:
        invoice = invoices[payment.invoice_id]
        views.append(
            PaymentView(
                id=payment.id,
                business_unit_id=payment.business_unit_id,
                invoice_id=payment.invoice_id,
                invoice_number=invoice.number,
                invoice_kind=invoice.kind,
                client_project_id=invoice.project_id,
                project_code=invoice.code,
                client_id=invoice.client_id,
                client_name=invoice.display_name,
                cash_amount=payment.cash_amount,
                withholding_amount=payment.withholding_amount,
                applied_amount=applied(payment.cash_amount, payment.withholding_amount),
                currency_code=payment.currency_code,
                received_on=payment.received_on,
                method=payment.method,
                note=payment.note,
                withholding_ref=payment.withholding_ref,
                withholding_ref_added_by_id=payment.withholding_ref_added_by,
                withholding_ref_added_by_name=name(payment.withholding_ref_added_by),
                withholding_ref_added_at=payment.withholding_ref_added_at,
                withholding_reference=withholding_figures(payment.cash_amount, payment.withholding_amount),
                payment_proof=None
                if payment.payment_proof_file_id is None
                else proofs.get(payment.payment_proof_file_id),
                withholding_proof=None
                if payment.withholding_proof_file_id is None
                else proofs.get(payment.withholding_proof_file_id),
                status=payment.status,
                recorded_by_id=payment.recorded_by,
                recorded_by_name=names.get(payment.recorded_by, ""),
                recorded_at=payment.recorded_at,
                verified_by_id=payment.verified_by,
                verified_by_name=name(payment.verified_by),
                verified_at=payment.verified_at,
                bank_reference=payment.bank_reference,
                duplicate_reference_acknowledged=payment.duplicate_reference_acknowledged,
                rejected_by_id=payment.rejected_by,
                rejected_by_name=name(payment.rejected_by),
                rejected_at=payment.rejected_at,
                reject_reason=payment.reject_reason,
                reversed_by_id=payment.reversed_by,
                reversed_by_name=name(payment.reversed_by),
                reversed_at=payment.reversed_at,
                reverse_reason=payment.reverse_reason,
                receipt=receipts.get(payment.id),
                updated_at=payment.updated_at,
                version=payment.version,
            )
        )
    return views


def payment_event(
    principal: Principal, payment: ClientPayment, action: str, metadata: dict[str, Any]
) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type=RESOURCE_TYPE,
        resource_id=str(payment.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=payment.business_unit_id,
        metadata=metadata,
    )


def _key_reused() -> Conflict:
    return Conflict("This Idempotency-Key was used for a different request.", code="IDEMPOTENCY_KEY_REUSED")


def _overpayment() -> Conflict:
    return Conflict("The payment is more than the invoice still asks for.", code="OVERPAYMENT")


# A CLOSED invoice (its project was cancelled) bills nothing more, but money that does arrive on it, such as
# the correct entry after a mistaken one was reversed, is still recorded up to the invoice amount.
_TAKES_PAYMENTS = (InvoiceState.ISSUED.value, InvoiceState.CLOSED.value)


def _not_open() -> Conflict:
    return Conflict("The invoice is not open for payments.", code="INVOICE_NOT_OPEN")


class PaymentService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    # ------------------------------------------------------------------ record
    async def record(
        self, uow: UnitOfWork, principal: Principal, data: PaymentInput, *, idempotency_key: str
    ) -> PaymentView:
        """Input (400) → permission (403) → replay → invoice state, proofs, amount (409)."""
        action = "client.payment.record"
        if not IDEMPOTENCY_KEY.match(idempotency_key):
            raise ValidationFailed(field_errors=[FieldError(field="Idempotency-Key", code="invalid")])
        withholding_ref, note = self._clean_input(data)
        session = uow.session
        invoice = await visible(
            session,
            principal,
            ClientInvoice,
            data.invoice_id,
            Permission.CLIENTS_INVOICES_READ,
            authorizer=self._authorizer,
            action=action,
            for_update=True,  # a void, verification or other entry of this invoice waits
        )
        await require_permission(
            principal,
            invoice,
            Permission.CLIENTS_PAYMENTS_RECORD,
            resource_type="client_invoice",
            authorizer=self._authorizer,
            action=action,
        )
        fingerprint = payload_hash(
            {
                "invoice_id": str(invoice.id),
                "cash_amount": rupiah_text(data.cash_amount),
                "withholding_amount": rupiah_text(data.withholding_amount),
                "withholding_ref": withholding_ref,
                "received_on": data.received_on.isoformat(),
                "method": data.method.value,
                "note": note,
                "payment_proof_file_id": None
                if data.payment_proof_file_id is None
                else str(data.payment_proof_file_id),
                "withholding_proof_file_id": None
                if data.withholding_proof_file_id is None
                else str(data.withholding_proof_file_id),
            }
        )
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        if invoice.state not in _TAKES_PAYMENTS:
            raise _not_open()
        await self._own_proof(
            session,
            principal,
            invoice,
            data.payment_proof_file_id,
            ProofPurpose.PAYMENT_PROOF,
            "payment_proof_file_id",
        )
        await self._own_proof(
            session,
            principal,
            invoice,
            data.withholding_proof_file_id,
            ProofPurpose.WITHHOLDING_PROOF,
            "withholding_proof_file_id",
        )
        paid_off = applied(data.cash_amount, data.withholding_amount)
        if paid_off > await self._remaining(session, invoice.id):
            raise _overpayment()
        now = self._clock.now()
        payment = ClientPayment(
            id=uuid.uuid4(),
            business_unit_id=invoice.business_unit_id,
            invoice_id=invoice.id,
            cash_amount=data.cash_amount,
            withholding_amount=data.withholding_amount,
            currency_code="IDR",
            received_on=data.received_on,
            method=data.method.value,
            note=note,
            payment_proof_file_id=data.payment_proof_file_id,
            withholding_ref=withholding_ref,
            withholding_proof_file_id=data.withholding_proof_file_id,
            withholding_ref_added_by=None,
            withholding_ref_added_at=None,
            status=PaymentState.PENDING_VERIFICATION.value,
            recorded_by=principal.user_id,
            recorded_at=now,
            verified_by=None,
            verified_at=None,
            verify_step_up_at=None,
            bank_reference=None,
            duplicate_reference_acknowledged=False,
            rejected_by=None,
            rejected_at=None,
            reject_reason=None,
            reversed_by=None,
            reversed_at=None,
            reverse_reason=None,
            reverse_step_up_at=None,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            updated_at=now,
            version=1,
        )
        try:
            async with session.begin_nested():
                session.add(payment)
                await session.flush()
        except IntegrityError:
            # The same key committed by a concurrent request of the same person.
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            raise
        self._transition(session, principal, payment, None, now)
        await session.flush()
        uow.record(
            payment_event(
                principal,
                payment,
                "client.payment.recorded",
                {
                    "invoice_number": invoice.number,
                    "cash_amount": rupiah_text(payment.cash_amount),
                    "withholding_amount": rupiah_text(payment.withholding_amount),
                    "method": payment.method,
                },
            )
        )
        return (await payment_views(session, [payment]))[0]

    # ------------------------------------------------------------------ verify
    async def verify(
        self,
        uow: UnitOfWork,
        principal: Principal,
        payment_id: uuid.UUID,
        *,
        bank_reference: str,
        acknowledge_duplicate_reference: bool = False,
    ) -> PaymentView:
        """Permission (403) → status (409) → another person (409 SELF_APPROVAL) → reference (400) → step-up
        (401) → invoice, duplicate reference, amount (409)."""
        action = "client.payment.verify"
        session = uow.session
        invoice, payment = await self._locked(session, principal, payment_id, action)
        if payment.status != PaymentState.PENDING_VERIFICATION.value:
            raise Conflict("Only a payment waiting for verification is verified.", code="PAYMENT_NOT_PENDING")
        own = payment.recorded_by == principal.user_id
        if own and not principal.holds_global_role(RoleCode.OWNER):
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="self_approval_forbidden",
                error=Conflict(
                    "Someone other than the person who recorded it verifies a payment.", code="SELF_APPROVAL"
                ),
                business_unit_id=payment.business_unit_id,
                resource_type=RESOURCE_TYPE,
                resource_id=str(payment.id),
            )
        reference = clean_line(bank_reference, field="bank_reference", max_length=REFERENCE_MAX)
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()
        if invoice.state not in _TAKES_PAYMENTS:
            raise _not_open()
        unit = str(payment.business_unit_id)
        await session.execute(_LOCK_REFERENCE, {"unit": unit, "reference": reference})
        duplicates = builtins.list(
            (
                await session.execute(
                    _SAME_REFERENCE,
                    {"unit": payment.business_unit_id, "payment_id": payment.id, "reference": reference},
                )
            ).scalars()
        )
        if duplicates and not acknowledge_duplicate_reference:
            raise Conflict(
                "Another verified payment of this unit has the same bank reference.",
                code="DUPLICATE_BANK_REFERENCE",
                details={"invoice_numbers": duplicates},
            )
        if applied(payment.cash_amount, payment.withholding_amount) > await self._remaining(
            session, invoice.id
        ):
            raise _overpayment()
        now = self._clock.now()
        receipt, pdf_sha256 = None, ""
        if payment.cash_amount > 0:
            receipt, pdf_sha256 = await issue_receipt(
                session,
                principal,
                payment=payment,
                invoice=invoice,
                today=jakarta_today(self._clock),
                now=now,
            )
        payment.status = PaymentState.VERIFIED.value
        payment.verified_by = principal.user_id
        payment.verified_at = now
        # When the session last proved MFA: within the step-up window (checked above).
        payment.verify_step_up_at = principal.session.auth_time
        payment.bank_reference = reference
        payment.duplicate_reference_acknowledged = bool(duplicates)
        self._bump(payment, now)
        self._transition(session, principal, payment, PaymentState.PENDING_VERIFICATION, now)
        await session.flush()
        uow.record(
            payment_event(
                principal,
                payment,
                "client.payment.verified",
                {
                    "invoice_number": invoice.number,
                    "cash_amount": rupiah_text(payment.cash_amount),
                    "withholding_amount": rupiah_text(payment.withholding_amount),
                    "receipt_number": None if receipt is None else receipt.number,
                    "step_up": True,
                    "own_request": own,
                    "duplicate_reference": bool(duplicates),
                },
            )
        )
        if receipt is not None:
            uow.record(receipt_issued_event(principal, receipt, pdf_sha256))
        return (await payment_views(session, [payment]))[0]

    # ------------------------------------------------------------------ reject
    async def reject(
        self, uow: UnitOfWork, principal: Principal, payment_id: uuid.UUID, *, reason: str
    ) -> PaymentView:
        """Permission (403) → status (409) → reason (400) → step-up (401). Rejecting is the other outcome of
        verification, so it needs a fresh MFA like verify (Global Constraints); the recorder may reject their
        own entry (no money moves)."""
        action = "client.payment.reject"
        session = uow.session
        _, payment = await self._locked(session, principal, payment_id, action)
        if payment.status != PaymentState.PENDING_VERIFICATION.value:
            raise Conflict("Only a payment waiting for verification is rejected.", code="PAYMENT_NOT_PENDING")
        cleaned = clean_reason(reason, max_length=REASON_MAX)
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()
        now = self._clock.now()
        payment.status = PaymentState.REJECTED.value
        payment.rejected_by = principal.user_id
        payment.rejected_at = now
        payment.reject_reason = cleaned
        self._bump(payment, now)
        self._transition(session, principal, payment, PaymentState.PENDING_VERIFICATION, now)
        await session.flush()
        uow.record(
            payment_event(
                principal,
                payment,
                "client.payment.rejected",
                {"own_request": payment.recorded_by == principal.user_id},
            )
        )
        return (await payment_views(session, [payment]))[0]

    # ------------------------------------------------------------------ reverse
    async def reverse(
        self, uow: UnitOfWork, principal: Principal, payment_id: uuid.UUID, *, reason: str
    ) -> PaymentView:
        """Permission (403) → status (409) → not the verifier (409 SELF_APPROVAL) → reason (400) → step-up
        (401) → invoice (409)."""
        action = "client.payment.reverse"
        session = uow.session
        invoice, payment = await self._locked(session, principal, payment_id, action)
        if payment.status != PaymentState.VERIFIED.value:
            raise Conflict("Only a verified payment is reversed.", code="PAYMENT_NOT_VERIFIED")
        own = payment.verified_by == principal.user_id
        if own and not principal.holds_global_role(RoleCode.OWNER):
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="self_approval_forbidden",
                error=Conflict("Someone other than its verifier reverses a payment.", code="SELF_APPROVAL"),
                business_unit_id=payment.business_unit_id,
                resource_type=RESOURCE_TYPE,
                resource_id=str(payment.id),
            )
        cleaned = clean_reason(reason, max_length=REASON_MAX)
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()
        if invoice.state not in _TAKES_PAYMENTS:
            raise _not_open()
        cancelled = await self._keep_refunds_covered(session, invoice, payment)
        now = self._clock.now()
        payment.status = PaymentState.REVERSED.value
        payment.reversed_by = principal.user_id
        payment.reversed_at = now
        payment.reverse_reason = cleaned
        payment.reverse_step_up_at = principal.session.auth_time
        self._bump(payment, now)
        self._transition(session, principal, payment, PaymentState.VERIFIED, now)
        receipt = await receipt_of(session, payment.id, for_update=True)
        if receipt is not None:
            receipt.status = ReceiptStatus.VOID.value
            receipt.voided_by = principal.user_id
            receipt.voided_at = now
            receipt.updated_at = now
        await session.flush()
        uow.record(
            payment_event(
                principal,
                payment,
                "client.payment.reversed",
                {
                    "invoice_number": invoice.number,
                    "cash_amount": rupiah_text(payment.cash_amount),
                    "withholding_amount": rupiah_text(payment.withholding_amount),
                    "receipt_number": None if receipt is None else receipt.number,
                    "step_up": True,
                    "own_request": own,
                },
            )
        )
        if receipt is not None:
            uow.record(
                receipt_event(
                    principal,
                    receipt,
                    "client.receipt.voided",
                    {"number": receipt.number, "payment_id": str(payment.id)},
                )
            )
        if cancelled and invoice.state == InvoiceState.ISSUED.value:
            # As at the cancellation: a cancelled project bills nothing more, so the invoice the reversal
            # reopens is closed instead of becoming a receivable no one will collect.
            paid = invoice.amount - await self._remaining(session, invoice.id)
            invoice.state = InvoiceState.CLOSED.value
            invoice.closed_at = now
            invoice.updated_at = now
            invoice.version += 1
            await session.flush()
            uow.record(
                invoice_event(
                    principal,
                    invoice,
                    "client.invoice.closed",
                    {
                        "number": invoice.number,
                        "kind": invoice.kind,
                        "paid_amount": rupiah_text(paid),
                        "reversal": True,
                    },
                )
            )
        return (await payment_views(session, [payment]))[0]

    @staticmethod
    async def _keep_refunds_covered(
        session: AsyncSession, invoice: ClientInvoice, payment: ClientPayment
    ) -> bool:
        """On a cancelled project, the refunds asked for stay within the cash still received once ``payment``
        is reversed (409 ``REFUND_EXCEEDS_PAID``). The project row is locked only then, after the invoice and
        the payment: a cancellation takes the project first but stops before the invoices of a project already
        cancelled, and a refund request takes only the project, so the orders never cross."""
        lifecycle = await session.scalar(
            select(ClientProject.lifecycle).where(ClientProject.id == invoice.client_project_id)
        )
        if lifecycle != ProjectLifecycle.CANCELLED.value:
            return False
        await session.execute(
            select(ClientProject.id)
            .where(ClientProject.id == invoice.client_project_id)
            .with_for_update(key_share=True)
        )
        left = await refundable(session, invoice.client_project_id, without_payment=payment.id)
        if left < 0:
            raise exceeds_paid(left)
        return True

    # ------------------------------------------------------------------ withholding slip
    async def add_withholding_ref(
        self,
        uow: UnitOfWork,
        principal: Principal,
        payment_id: uuid.UUID,
        *,
        withholding_ref: str,
        withholding_proof_file_id: uuid.UUID | None,
    ) -> PaymentView:
        """Permission (403) → withholding, status, once (409) → slip number (400) → proof (400/409)."""
        action = "client.payment.withholding_ref"
        session = uow.session
        invoice, payment = await self._locked(session, principal, payment_id, action)
        if payment.withholding_amount == 0:
            raise Conflict("Nothing was withheld from this payment.", code="NO_WITHHOLDING")
        if payment.status not in (PaymentState.PENDING_VERIFICATION.value, PaymentState.VERIFIED.value):
            raise Conflict("The payment was rejected or reversed.", code="PAYMENT_NOT_OPEN")
        # The slip number decides "once": a slip file recorded with the payment still takes its number later.
        if payment.withholding_ref is not None:
            raise Conflict("The withholding slip is already recorded.", code="WITHHOLDING_REF_SET")
        reference = clean_line(withholding_ref, field="withholding_ref", max_length=REFERENCE_MAX)
        if withholding_proof_file_id is not None and payment.withholding_proof_file_id is not None:
            raise Conflict("The withholding slip file is already recorded.", code="WITHHOLDING_PROOF_SET")
        await self._own_proof(
            session,
            principal,
            invoice,
            withholding_proof_file_id,
            ProofPurpose.WITHHOLDING_PROOF,
            "withholding_proof_file_id",
        )
        now = self._clock.now()
        payment.withholding_ref = reference
        if withholding_proof_file_id is not None:
            payment.withholding_proof_file_id = withholding_proof_file_id
        payment.withholding_ref_added_by = principal.user_id
        payment.withholding_ref_added_at = now
        self._bump(payment, now)
        await session.flush()
        uow.record(
            payment_event(
                principal,
                payment,
                "client.payment.withholding_ref_added",
                {"with_proof": withholding_proof_file_id is not None},
            )
        )
        return (await payment_views(session, [payment]))[0]

    # ------------------------------------------------------------------ read
    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        invoice_id: uuid.UUID | None,
        client_project_id: uuid.UUID | None,
        status: PaymentState | None,
        limit: int,
        cursor: str | None,
        withholding_ref_missing: bool = False,
    ) -> PaymentPage:
        """Newest first (``recorded_at``, then id). ``withholding_ref_missing`` keeps the entries with tax
        withheld and no slip number yet (the office card counts the verified ones)."""
        units = await self._authorizer.units_for(
            principal, Permission.CLIENTS_INVOICES_READ, business_unit_id, action="client.payment.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(ClientPayment).where(ClientPayment.business_unit_id.in_(units))
        if invoice_id is not None:
            statement = statement.where(ClientPayment.invoice_id == invoice_id)
        if client_project_id is not None:
            statement = statement.where(
                ClientPayment.invoice_id.in_(
                    select(ClientInvoice.id).where(ClientInvoice.client_project_id == client_project_id)
                )
            )
        if status is not None:
            statement = statement.where(ClientPayment.status == status.value)
        if withholding_ref_missing:
            statement = statement.where(
                ClientPayment.withholding_amount > 0, ClientPayment.withholding_ref.is_(None)
            )
        if cursor:
            recorded_at, last_id = decode_cursor(cursor)
            statement = statement.where(
                tuple_(ClientPayment.recorded_at, ClientPayment.id) < tuple_(recorded_at, last_id)
            )
        statement = statement.order_by(ClientPayment.recorded_at.desc(), ClientPayment.id.desc())
        payments = builtins.list((await uow.session.execute(statement.limit(limit + 1))).scalars())
        page = payments[:limit]
        next_cursor = encode_cursor(page[-1].recorded_at, page[-1].id) if len(payments) > limit else None
        return PaymentPage(items=await payment_views(uow.session, page), next_cursor=next_cursor)

    async def get(self, uow: UnitOfWork, principal: Principal, payment_id: uuid.UUID) -> PaymentView:
        payment = await self._visible(uow.session, principal, payment_id, "client.payment.get")
        return (await payment_views(uow.session, [payment]))[0]

    # ------------------------------------------------------------------ helpers
    def _clean_input(self, data: PaymentInput) -> tuple[str | None, str | None]:
        errors = []
        if applied(data.cash_amount, data.withholding_amount) <= 0:
            errors.append(FieldError(field="cash_amount", code="nothing_paid"))
        if data.withholding_amount == 0:
            if data.withholding_ref is not None:
                errors.append(FieldError(field="withholding_ref", code="no_withholding"))
            if data.withholding_proof_file_id is not None:
                errors.append(FieldError(field="withholding_proof_file_id", code="no_withholding"))
        if data.received_on > jakarta_today(self._clock):
            errors.append(FieldError(field="received_on", code="in_future"))
        if errors:
            raise ValidationFailed(field_errors=errors)
        withholding_ref = (
            None
            if data.withholding_ref is None or not data.withholding_ref.strip()
            else clean_line(data.withholding_ref, field="withholding_ref", max_length=REFERENCE_MAX)
        )
        return withholding_ref, clean_note(data.note, max_length=CLIENT_NOTE_MAX)

    async def _visible(
        self,
        session: AsyncSession,
        principal: Principal,
        payment_id: uuid.UUID,
        action: str,
    ) -> ClientPayment:
        return await visible(
            session,
            principal,
            ClientPayment,
            payment_id,
            Permission.CLIENTS_INVOICES_READ,
            authorizer=self._authorizer,
            action=action,
        )

    async def _locked(
        self, session: AsyncSession, principal: Principal, payment_id: uuid.UUID, action: str
    ) -> tuple[ClientInvoice, ClientPayment]:
        """A payment a verifier acts on: permission checked, then its invoice locked and then the payment."""
        payment = await self._visible(session, principal, payment_id, action)
        await require_permission(
            principal,
            payment,
            Permission.CLIENTS_PAYMENTS_VERIFY,
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )
        invoice = (
            await session.execute(
                select(ClientInvoice)
                .where(ClientInvoice.id == payment.invoice_id)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        locked = (
            await session.execute(
                select(ClientPayment)
                .where(ClientPayment.id == payment.id)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        return invoice, locked

    @staticmethod
    async def _own_proof(
        session: AsyncSession,
        principal: Principal,
        invoice: ClientInvoice,
        file_id: uuid.UUID | None,
        purpose: ProofPurpose,
        field: str,
    ) -> None:
        """A proof the acting person sent in for this unit, of ``purpose``, not found infected or refused."""
        if file_id is None:
            return
        file = (
            await session.execute(
                select(ClientDocumentFile)
                .where(
                    ClientDocumentFile.id == file_id,
                    ClientDocumentFile.business_unit_id == invoice.business_unit_id,
                    ClientDocumentFile.uploaded_by == principal.user_id,
                )
                .with_for_update(read=True, key_share=True)  # or the purge removes it meanwhile
            )
        ).scalar_one_or_none()
        if file is None:
            raise ValidationFailed(field_errors=[FieldError(field=field, code="not_found")])
        if file.purpose != purpose.value:
            raise ValidationFailed(field_errors=[FieldError(field=field, code="wrong_purpose")])
        if file.scan_status in (ScanStatus.INFECTED, ScanStatus.REJECTED, ScanStatus.PURGED):
            raise Conflict("The proof was refused by the malware scan, or removed.", code="PROOF_NOT_CLEAN")

    @staticmethod
    async def _remaining(session: AsyncSession, invoice_id: uuid.UUID) -> Decimal:
        remaining = (await session.execute(_REMAINING, {"invoice_id": invoice_id})).scalar_one()
        return Decimal(remaining)

    @staticmethod
    def _bump(payment: ClientPayment, now: datetime) -> None:
        payment.updated_at = now
        payment.version += 1

    @staticmethod
    def _transition(
        session: AsyncSession,
        principal: Principal,
        payment: ClientPayment,
        from_status: PaymentState | None,
        now: datetime,
    ) -> None:
        session.add(
            ClientPaymentTransition(
                id=uuid.uuid4(),
                business_unit_id=payment.business_unit_id,
                payment_id=payment.id,
                from_status=None if from_status is None else from_status.value,
                to_status=payment.status,
                actor_id=principal.user_id,
                note=None,
                created_at=now,
            )
        )

    @staticmethod
    async def _replay(
        session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> PaymentView | None:
        existing = (
            await session.execute(
                select(ClientPayment)
                .where(
                    ClientPayment.recorded_by == principal.user_id,
                    ClientPayment.idempotency_key == idempotency_key,
                )
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if existing is None:
            return None
        if existing.request_fingerprint != fingerprint:
            raise _key_reused()
        return (await payment_views(session, [existing]))[0]


__all__ = [
    "PaymentInput",
    "PaymentMethod",
    "PaymentPage",
    "PaymentService",
    "PaymentState",
    "PaymentView",
    "ProofRef",
    "ReceiptRef",
    "WithholdingFigures",
    "payment_views",
    "withholding_figures",
]
