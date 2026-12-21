"""Refunds of cancelled client projects (docs/phase-4/DESIGN.md sections 5.13, 6 and 13;
IMPLEMENTATION_PLAN.md Task 13).

* Asked for by a holder of ``clients.refunds.request`` (Finance, the Owner), only for a ``CANCELLED`` project
  (409 ``PROJECT_NOT_CANCELLED``), with an amount and a reason. The amount is at most the cash received on the
  project's ``VERIFIED`` payments less its refunds ``REQUESTED``, ``APPROVED`` or ``COMPLETED`` (409
  ``REFUND_EXCEEDS_PAID``, whose details name what can still be refunded): PPh 23 the client withheld was
  never received and is not refunded as cash. Computed in SQL under the project row's lock, so two requests at
  once are judged one after the other. An ``Idempotency-Key`` makes a retry return the same refund.
* Approved or rejected by a holder of ``clients.refunds.approve`` (the Owner) with a step-up, **before** the
  money leaves (CLAUDE.md rule 4). The requester does not decide their own refund; the global Owner may, and
  the event says so (``own_request``).
* The transfer is made by hand outside the application; Finance then records it (``complete``: the day it was
  paid, not in the future nor before the approval, and the bank's reference) or, when it was not made after
  all, cancels the approved refund with a reason. A rejected or cancelled refund frees its amount.
* Read with ``clients.invoices.read``. States move only ``REQUESTED → APPROVED → COMPLETED`` with the branches
  ``REJECTED`` and ``CANCELLED`` (the database guard holds the same rule); every move is a transition row.
* Audit ``client.refund.requested|approved|rejected|completed|cancelled``: amounts as decimal strings, never a
  reason or a bank reference.
* Reversing a verified payment of a cancelled project (payments.py) checks ``refundable`` without that payment
  under the same project lock, so refunds never exceed the cash that stays received.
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
from app.domains.clients.numbering import JAKARTA, jakarta_today
from app.domains.clients.pricing import rupiah_text
from app.domains.clients.projects import PROJECT_RESOURCE_TYPE, ProjectLifecycle
from app.domains.clients.text import clean_line, clean_reason
from app.domains.clients.units import require_permission, visible
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission, RoleCode
from app.domains.identity.principal import Principal
from app.infrastructure.models import Client, ClientProject, ClientRefund, ClientRefundTransition

log = get_logger(__name__)

RESOURCE_TYPE = "client_refund"
MAX_PAGE_SIZE = 50
REASON_MAX = 500
REFERENCE_MAX = 100


class RefundStatus(StrEnum):
    REQUESTED = "REQUESTED"
    APPROVED = "APPROVED"
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


# Cash received on the project's verified payments (one of them left out, for a reversal) less its live
# refunds.
_REFUNDABLE = text(
    """
    SELECT COALESCE((
               SELECT sum(p.cash_amount) FROM app.client_payments p
               JOIN app.client_invoices i ON i.id = p.invoice_id
               WHERE i.client_project_id = :project AND p.status = 'VERIFIED'
                 AND p.id IS DISTINCT FROM CAST(:without AS uuid)
           ), 0)
         - COALESCE((
               SELECT sum(r.amount) FROM app.client_refunds r
               WHERE r.client_project_id = :project AND r.status IN ('REQUESTED', 'APPROVED', 'COMPLETED')
           ), 0)
    """
)


async def refundable(
    session: AsyncSession, client_project_id: uuid.UUID, *, without_payment: uuid.UUID | None = None
) -> Decimal:
    """What the project can still refund: cash verified (less ``without_payment``) less live refunds. The
    caller holds the project row's lock."""
    value = await session.scalar(
        _REFUNDABLE,
        {"project": client_project_id, "without": None if without_payment is None else str(without_payment)},
    )
    return Decimal(value or 0)


def exceeds_paid(left: Decimal) -> Conflict:
    return Conflict(
        "The refunds would be more than the cash received on this project.",
        code="REFUND_EXCEEDS_PAID",
        details={"refundable": [rupiah_text(max(left, Decimal(0)))]},
    )


@dataclass(frozen=True, slots=True)
class RefundView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    project_id: uuid.UUID
    project_code: str
    client_id: uuid.UUID
    client_name: str
    amount: Decimal
    currency_code: str
    reason: str
    status: str
    requested_by_id: uuid.UUID
    requested_by_name: str
    requested_at: datetime
    decided_by_id: uuid.UUID | None
    decided_by_name: str | None
    decided_at: datetime | None
    reject_reason: str | None
    completed_by_id: uuid.UUID | None
    completed_by_name: str | None
    completed_at: datetime | None
    paid_on: date | None
    bank_reference: str | None
    cancelled_by_id: uuid.UUID | None
    cancelled_by_name: str | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    updated_at: datetime
    version: int


@dataclass(frozen=True, slots=True)
class RefundPage:
    items: builtins.list[RefundView]
    next_cursor: str | None


async def refund_views(session: AsyncSession, refunds: Sequence[ClientRefund]) -> builtins.list[RefundView]:
    """The views of ``refunds``, in their order."""
    if not refunds:
        return []
    projects = {
        row.id: row
        for row in await session.execute(
            select(ClientProject.id, ClientProject.code, Client.id.label("client_id"), Client.display_name)
            .join(Client, Client.id == ClientProject.client_id)
            .where(ClientProject.id.in_({refund.client_project_id for refund in refunds}))
        )
    }
    names = await user_names(
        session,
        {
            person
            for refund in refunds
            for person in (refund.requested_by, refund.decided_by, refund.completed_by, refund.cancelled_by)
            if person is not None
        },
    )

    def name(person: uuid.UUID | None) -> str | None:
        return None if person is None else names.get(person, "")

    views = []
    for refund in refunds:
        project = projects[refund.client_project_id]
        views.append(
            RefundView(
                id=refund.id,
                business_unit_id=refund.business_unit_id,
                project_id=project.id,
                project_code=project.code,
                client_id=project.client_id,
                client_name=project.display_name,
                amount=refund.amount,
                currency_code=refund.currency_code,
                reason=refund.reason,
                status=refund.status,
                requested_by_id=refund.requested_by,
                requested_by_name=names.get(refund.requested_by, ""),
                requested_at=refund.requested_at,
                decided_by_id=refund.decided_by,
                decided_by_name=name(refund.decided_by),
                decided_at=refund.decided_at,
                reject_reason=refund.reject_reason,
                completed_by_id=refund.completed_by,
                completed_by_name=name(refund.completed_by),
                completed_at=refund.completed_at,
                paid_on=refund.paid_on,
                bank_reference=refund.bank_reference,
                cancelled_by_id=refund.cancelled_by,
                cancelled_by_name=name(refund.cancelled_by),
                cancelled_at=refund.cancelled_at,
                cancel_reason=refund.cancel_reason,
                updated_at=refund.updated_at,
                version=refund.version,
            )
        )
    return views


def refund_event(
    principal: Principal, refund: ClientRefund, action: str, metadata: dict[str, Any]
) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type=RESOURCE_TYPE,
        resource_id=str(refund.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=refund.business_unit_id,
        metadata=metadata,
    )


def _key_reused() -> Conflict:
    return Conflict("This Idempotency-Key was used for a different request.", code="IDEMPOTENCY_KEY_REUSED")


def _not_requested() -> Conflict:
    return Conflict("Only a requested refund is approved or rejected.", code="REFUND_NOT_REQUESTED")


def _not_approved() -> Conflict:
    return Conflict("Only an approved refund is recorded as paid or cancelled.", code="REFUND_NOT_APPROVED")


class RefundService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    # ------------------------------------------------------------------ request
    async def request(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        client_project_id: uuid.UUID,
        amount: Decimal,
        reason: str,
        idempotency_key: str,
    ) -> RefundView:
        """Input (400) → permission (403) → replay → project state, amount (409)."""
        action = "client.refund.request"
        if not IDEMPOTENCY_KEY.match(idempotency_key):
            raise ValidationFailed(field_errors=[FieldError(field="Idempotency-Key", code="invalid")])
        if amount <= 0:
            raise ValidationFailed(field_errors=[FieldError(field="amount", code="not_positive")])
        cleaned = clean_reason(reason, max_length=REASON_MAX)
        session = uow.session
        project = await visible(
            session,
            principal,
            ClientProject,
            client_project_id,
            Permission.CLIENTS_INVOICES_READ,
            authorizer=self._authorizer,
            action=action,
            for_update=True,  # refunds of one project are judged one after the other
        )
        await require_permission(
            principal,
            project,
            Permission.CLIENTS_REFUNDS_REQUEST,
            resource_type=PROJECT_RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )
        fingerprint = payload_hash(
            {"client_project_id": str(project.id), "amount": rupiah_text(amount), "reason": cleaned}
        )
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        if project.lifecycle != ProjectLifecycle.CANCELLED.value:
            raise Conflict("Only a cancelled client project is refunded.", code="PROJECT_NOT_CANCELLED")
        left = await refundable(session, project.id)
        if amount > left:
            raise exceeds_paid(left)
        now = self._clock.now()
        refund = ClientRefund(
            id=uuid.uuid4(),
            business_unit_id=project.business_unit_id,
            client_project_id=project.id,
            amount=amount,
            currency_code="IDR",
            reason=cleaned,
            status=RefundStatus.REQUESTED.value,
            requested_by=principal.user_id,
            requested_at=now,
            decided_by=None,
            decided_at=None,
            step_up_at=None,
            reject_reason=None,
            completed_by=None,
            completed_at=None,
            paid_on=None,
            bank_reference=None,
            cancelled_by=None,
            cancelled_at=None,
            cancel_reason=None,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            updated_at=now,
            version=1,
        )
        try:
            async with session.begin_nested():
                session.add(refund)
                await session.flush()
        except IntegrityError:
            # The same key committed by a concurrent request of the same person.
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            raise
        self._transition(session, principal, refund, None, now)
        await session.flush()
        uow.record(
            refund_event(
                principal,
                refund,
                "client.refund.requested",
                {"amount": rupiah_text(refund.amount), "project_code": project.code},
            )
        )
        return (await refund_views(session, [refund]))[0]

    # ------------------------------------------------------------------ decision
    async def approve(self, uow: UnitOfWork, principal: Principal, refund_id: uuid.UUID) -> RefundView:
        return await self._decide(uow, principal, refund_id, RefundStatus.APPROVED, reason=None)

    async def reject(
        self, uow: UnitOfWork, principal: Principal, refund_id: uuid.UUID, *, reason: str
    ) -> RefundView:
        return await self._decide(uow, principal, refund_id, RefundStatus.REJECTED, reason=reason)

    async def _decide(
        self,
        uow: UnitOfWork,
        principal: Principal,
        refund_id: uuid.UUID,
        outcome: RefundStatus,
        *,
        reason: str | None,
    ) -> RefundView:
        """Permission (403) → status (409) → not the requester (409 SELF_APPROVAL) → reason (400) → step-up
        (401)."""
        action = "client.refund.approve" if outcome is RefundStatus.APPROVED else "client.refund.reject"
        session = uow.session
        refund = await self._acted_on(
            session, principal, refund_id, action, Permission.CLIENTS_REFUNDS_APPROVE
        )
        if refund.status != RefundStatus.REQUESTED.value:
            raise _not_requested()
        own = refund.requested_by == principal.user_id
        if own and not principal.holds_global_role(RoleCode.OWNER):
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="self_approval_forbidden",
                error=Conflict("Someone other than its requester decides a refund.", code="SELF_APPROVAL"),
                business_unit_id=refund.business_unit_id,
                resource_type=RESOURCE_TYPE,
                resource_id=str(refund.id),
            )
        cleaned = None if reason is None else clean_reason(reason, max_length=REASON_MAX)
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()
        now = self._clock.now()
        refund.status = outcome.value
        refund.decided_by = principal.user_id
        refund.decided_at = now
        # When the session last proved MFA: within the step-up window (checked above).
        refund.step_up_at = principal.session.auth_time
        refund.reject_reason = cleaned
        self._bump(refund, now)
        self._transition(session, principal, refund, RefundStatus.REQUESTED, now)
        await session.flush()
        uow.record(
            refund_event(
                principal,
                refund,
                f"client.refund.{outcome.value.lower()}",
                {"amount": rupiah_text(refund.amount), "step_up": True, "own_request": own},
            )
        )
        return (await refund_views(session, [refund]))[0]

    # ------------------------------------------------------------------ after the approval
    async def complete(
        self,
        uow: UnitOfWork,
        principal: Principal,
        refund_id: uuid.UUID,
        *,
        paid_on: date,
        bank_reference: str,
    ) -> RefundView:
        """Permission (403) → status (409) → day and reference (400)."""
        action = "client.refund.complete"
        session = uow.session
        refund = await self._acted_on(
            session, principal, refund_id, action, Permission.CLIENTS_REFUNDS_REQUEST
        )
        if refund.status != RefundStatus.APPROVED.value or refund.decided_at is None:
            raise _not_approved()
        errors = []
        if paid_on > jakarta_today(self._clock):
            errors.append(FieldError(field="paid_on", code="in_future"))
        elif paid_on < refund.decided_at.astimezone(JAKARTA).date():
            errors.append(FieldError(field="paid_on", code="before_approval"))
        reference: str | None = None
        try:
            reference = clean_line(bank_reference, field="bank_reference", max_length=REFERENCE_MAX)
        except ValidationFailed as failed:
            errors.extend(failed.field_errors or [])
        if errors or reference is None:
            raise ValidationFailed(field_errors=errors)
        now = self._clock.now()
        refund.status = RefundStatus.COMPLETED.value
        refund.completed_by = principal.user_id
        refund.completed_at = now
        refund.paid_on = paid_on
        refund.bank_reference = reference
        self._bump(refund, now)
        self._transition(session, principal, refund, RefundStatus.APPROVED, now)
        await session.flush()
        uow.record(
            refund_event(
                principal,
                refund,
                "client.refund.completed",
                {"amount": rupiah_text(refund.amount), "paid_on": paid_on.isoformat()},
            )
        )
        return (await refund_views(session, [refund]))[0]

    async def cancel(
        self, uow: UnitOfWork, principal: Principal, refund_id: uuid.UUID, *, reason: str
    ) -> RefundView:
        """An approved refund that was not transferred after all. Permission (403) → status (409) → reason
        (400)."""
        action = "client.refund.cancel"
        session = uow.session
        refund = await self._acted_on(
            session, principal, refund_id, action, Permission.CLIENTS_REFUNDS_REQUEST
        )
        if refund.status != RefundStatus.APPROVED.value:
            raise _not_approved()
        cleaned = clean_reason(reason, max_length=REASON_MAX)
        now = self._clock.now()
        refund.status = RefundStatus.CANCELLED.value
        refund.cancelled_by = principal.user_id
        refund.cancelled_at = now
        refund.cancel_reason = cleaned
        self._bump(refund, now)
        self._transition(session, principal, refund, RefundStatus.APPROVED, now)
        await session.flush()
        uow.record(
            refund_event(principal, refund, "client.refund.cancelled", {"amount": rupiah_text(refund.amount)})
        )
        return (await refund_views(session, [refund]))[0]

    # ------------------------------------------------------------------ read
    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        client_project_id: uuid.UUID | None,
        status: RefundStatus | None,
        limit: int,
        cursor: str | None,
    ) -> RefundPage:
        """Newest first (``requested_at``, then id)."""
        units = await self._authorizer.units_for(
            principal, Permission.CLIENTS_INVOICES_READ, business_unit_id, action="client.refund.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(ClientRefund).where(ClientRefund.business_unit_id.in_(units))
        if client_project_id is not None:
            statement = statement.where(ClientRefund.client_project_id == client_project_id)
        if status is not None:
            statement = statement.where(ClientRefund.status == status.value)
        if cursor:
            requested_at, last_id = decode_cursor(cursor)
            statement = statement.where(
                tuple_(ClientRefund.requested_at, ClientRefund.id) < tuple_(requested_at, last_id)
            )
        statement = statement.order_by(ClientRefund.requested_at.desc(), ClientRefund.id.desc())
        refunds = builtins.list((await uow.session.execute(statement.limit(limit + 1))).scalars())
        page = refunds[:limit]
        next_cursor = encode_cursor(page[-1].requested_at, page[-1].id) if len(refunds) > limit else None
        return RefundPage(items=await refund_views(uow.session, page), next_cursor=next_cursor)

    async def get(self, uow: UnitOfWork, principal: Principal, refund_id: uuid.UUID) -> RefundView:
        refund = await visible(
            uow.session,
            principal,
            ClientRefund,
            refund_id,
            Permission.CLIENTS_INVOICES_READ,
            authorizer=self._authorizer,
            action="client.refund.get",
        )
        return (await refund_views(uow.session, [refund]))[0]

    # ------------------------------------------------------------------ helpers
    async def _acted_on(
        self,
        session: AsyncSession,
        principal: Principal,
        refund_id: uuid.UUID,
        action: str,
        permission: Permission,
    ) -> ClientRefund:
        refund = await visible(
            session,
            principal,
            ClientRefund,
            refund_id,
            Permission.CLIENTS_INVOICES_READ,
            authorizer=self._authorizer,
            action=action,
            for_update=True,
        )
        await require_permission(
            principal,
            refund,
            permission,
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )
        return refund

    @staticmethod
    def _bump(refund: ClientRefund, now: datetime) -> None:
        refund.updated_at = now
        refund.version += 1

    @staticmethod
    def _transition(
        session: AsyncSession,
        principal: Principal,
        refund: ClientRefund,
        from_status: RefundStatus | None,
        now: datetime,
    ) -> None:
        session.add(
            ClientRefundTransition(
                id=uuid.uuid4(),
                business_unit_id=refund.business_unit_id,
                refund_id=refund.id,
                from_status=None if from_status is None else from_status.value,
                to_status=refund.status,
                actor_id=principal.user_id,
                note=None,
                created_at=now,
            )
        )

    @staticmethod
    async def _replay(
        session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> RefundView | None:
        existing = (
            await session.execute(
                select(ClientRefund)
                .where(
                    ClientRefund.requested_by == principal.user_id,
                    ClientRefund.idempotency_key == idempotency_key,
                )
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if existing is None:
            return None
        if existing.request_fingerprint != fingerprint:
            raise _key_reused()
        return (await refund_views(session, [existing]))[0]


__all__ = [
    "RefundPage",
    "RefundService",
    "RefundStatus",
    "RefundView",
    "exceeds_paid",
    "refund_views",
    "refundable",
]
