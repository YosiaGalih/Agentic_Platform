"""Refunds of kopi orders (docs/phase-5/DESIGN.md section 5.5; IMPLEMENTATION_PLAN.md Task 10).

* Asked for with ``kopi.refunds.request`` (Sales/CS, Finance, the Owner) on an order of a unit the person
  reads, with an amount, a method that fits the order's channel and a reason. Under the order's row lock a new
  request never takes more than the money received minus every refund that is asked for, approved or paid out
  (409 ``REFUND_EXCEEDS_RECEIVED``, whose details say what is refundable), so two requests at once are judged
  one after the other. An ``Idempotency-Key`` per person makes a retry return the same refund.
* Approved or rejected with ``kopi.refunds.approve`` (the Owner) and a fresh MFA (step-up, 401
  ``STEP_UP_REQUIRED``) before the money leaves; a rejection says why. Someone other than the requester
  decides (409 ``SELF_APPROVAL``), except the global Owner, which the refund and the audit event record
  (``own_request``).
* An approved refund is paid out by hand and recorded with ``kopi.refunds.request`` (``COMPLETED``, on the
  business day of recording; a transfer names its bank reference). A request, or an approval not paid out
  after all, is cancelled with a reason. Every other move is a 409 ``INVALID_REFUND_TRANSITION``.
* Stock never changes. Audit ``kopi.refund.requested|approved|rejected|completed|cancelled``: the order,
  amount and method; never the reasons or the reference.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, StepUpRequired, ValidationFailed
from app.core.logging import get_logger
from app.domains.agents.canonical import payload_hash
from app.domains.audit.service import AuditEvent
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.pricing import rupiah_text
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission, RoleCode
from app.domains.identity.principal import Principal
from app.domains.kopi.business_day import current_business_date
from app.domains.kopi.day_close import ensure_open
from app.domains.kopi.money import money_of
from app.domains.kopi.payments import PaymentMethod, check_method_for_channel
from app.domains.kopi.records import check_idempotency_key, event, key_reused
from app.domains.kopi.refund_status import RefundStatus, can_transition
from app.domains.kopi.text import clean_reason, clean_reference
from app.domains.kopi.units import changeable, require_permission, visible
from app.infrastructure.models import KopiOrder, KopiRefund, KopiRefundTransition

log = get_logger("kbt.kopi.refunds")

RESOURCE_TYPE = "kopi_refund"
ORDER_RESOURCE_TYPE = "kopi_order"
CURRENCY = "IDR"
LIST_LIMIT = 200


def invalid_transition() -> Conflict:
    return Conflict("This refund cannot make that move.", code="INVALID_REFUND_TRANSITION")


@dataclass(frozen=True)
class RefundInput:
    amount: Decimal
    method: PaymentMethod
    reason: str


@dataclass(frozen=True)
class RefundView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    order_id: uuid.UUID
    order_number: str | None
    amount: Decimal
    method: str
    reason: str
    status: str
    requested_by: uuid.UUID
    requested_at: datetime
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    decision_reason: str | None
    own_request: bool
    completed_by: uuid.UUID | None
    completed_at: datetime | None
    completed_business_date: date | None
    reference: str | None
    cancelled_by: uuid.UUID | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    version: int


def _view(row: KopiRefund, order_number: str | None) -> RefundView:
    return RefundView(
        id=row.id,
        business_unit_id=row.business_unit_id,
        order_id=row.order_id,
        order_number=order_number,
        amount=row.amount,
        method=row.method,
        reason=row.reason,
        status=row.status,
        requested_by=row.requested_by,
        requested_at=row.requested_at,
        decided_by=row.decided_by,
        decided_at=row.decided_at,
        decision_reason=row.decision_reason,
        own_request=row.own_request,
        completed_by=row.completed_by,
        completed_at=row.completed_at,
        completed_business_date=row.completed_business_date,
        reference=row.reference,
        cancelled_by=row.cancelled_by,
        cancelled_at=row.cancelled_at,
        cancel_reason=row.cancel_reason,
        version=row.version,
    )


def _fingerprint(order_id: uuid.UUID, data: RefundInput, reason: str) -> str:
    return payload_hash(
        {
            "order_id": str(order_id),
            "amount": rupiah_text(data.amount),
            "method": data.method.value,
            "reason": reason,
        }
    )


class RefundService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    async def request(
        self,
        uow: UnitOfWork,
        principal: Principal,
        order_id: uuid.UUID,
        data: RefundInput,
        *,
        idempotency_key: str,
    ) -> RefundView:
        """Key (400) → order (404/403, locked) → reason (400) → replay → channel, money left (409)."""
        check_idempotency_key(idempotency_key)
        session = uow.session
        order = await changeable(
            session,
            principal,
            KopiOrder,
            order_id,
            Permission.KOPI_REFUNDS_REQUEST,
            read=Permission.KOPI_ORDERS_READ,
            resource_type=ORDER_RESOURCE_TYPE,
            authorizer=self._authorizer,
            action="kopi.refund.request",
        )
        reason = clean_reason(data.reason)
        fingerprint = _fingerprint(order.id, data, reason)
        existing = await self._replay(session, principal, idempotency_key, fingerprint)
        if existing is not None:
            return _view(existing, order.number)
        await check_method_for_channel(session, order, data.method)
        money = await money_of(session, order.id)
        if data.amount > money.refundable:
            raise Conflict(
                "The refund is more than the money received that is not refunded yet.",
                code="REFUND_EXCEEDS_RECEIVED",
                details={"refundable": [rupiah_text(money.refundable)]},
            )
        now = self._clock.now()
        refund = KopiRefund(
            id=uuid.uuid4(),
            business_unit_id=order.business_unit_id,
            order_id=order.id,
            amount=data.amount,
            currency_code=CURRENCY,
            method=data.method.value,
            reason=reason,
            status=RefundStatus.REQUESTED.value,
            requested_by=principal.user_id,
            requested_at=now,
            own_request=False,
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
            # The same key, committed meanwhile by the same person for another order.
            existing = await self._replay(session, principal, idempotency_key, fingerprint)
            if existing is not None:
                return _view(existing, await self._order_number(session, existing.order_id))
            raise
        self._transition(session, principal, refund, None, RefundStatus.REQUESTED, now)
        await session.flush()
        uow.record(self._event(principal, refund, "kopi.refund.requested"))
        return _view(refund, order.number)

    async def approve(self, uow: UnitOfWork, principal: Principal, refund_id: uuid.UUID) -> RefundView:
        return await self._decide(uow, principal, refund_id, RefundStatus.APPROVED, None)

    async def reject(
        self, uow: UnitOfWork, principal: Principal, refund_id: uuid.UUID, *, reason: str | None
    ) -> RefundView:
        return await self._decide(uow, principal, refund_id, RefundStatus.REJECTED, reason)

    async def complete(
        self, uow: UnitOfWork, principal: Principal, refund_id: uuid.UUID, *, reference: str | None
    ) -> RefundView:
        """Permission (403) → reference (400) → status (409); a transfer names its bank reference."""
        session = uow.session
        action = "kopi.refund.complete"
        refund, order = await self._locked(
            session, principal, refund_id, Permission.KOPI_REFUNDS_REQUEST, action
        )
        cleaned = clean_reference(reference) if reference is not None and reference.strip() else None
        if cleaned is None and refund.method == PaymentMethod.TRANSFER:
            raise ValidationFailed(field_errors=[FieldError(field="reference", code="required")])
        before = self._movable(refund, RefundStatus.COMPLETED)
        today = await current_business_date(session, refund.business_unit_id, self._clock)
        await ensure_open(uow, principal, refund.business_unit_id, today, action=action)
        now = self._clock.now()
        refund.status = RefundStatus.COMPLETED.value
        refund.completed_by = principal.user_id
        refund.completed_at = now
        refund.completed_business_date = today
        refund.reference = cleaned
        refund.updated_at = now
        refund.version += 1
        await session.flush()
        self._transition(session, principal, refund, before, RefundStatus.COMPLETED, now)
        await session.flush()
        uow.record(
            self._event(
                principal,
                refund,
                "kopi.refund.completed",
                {"business_date": refund.completed_business_date.isoformat()},
            )
        )
        return _view(refund, order.number)

    async def cancel(
        self, uow: UnitOfWork, principal: Principal, refund_id: uuid.UUID, *, reason: str
    ) -> RefundView:
        """Permission (403) → reason (400) → status (409): a request, or an approval not paid out."""
        session = uow.session
        action = "kopi.refund.cancel"
        refund, order = await self._locked(
            session, principal, refund_id, Permission.KOPI_REFUNDS_REQUEST, action
        )
        cleaned = clean_reason(reason)
        before = self._movable(refund, RefundStatus.CANCELLED)
        now = self._clock.now()
        refund.status = RefundStatus.CANCELLED.value
        refund.cancelled_by = principal.user_id
        refund.cancelled_at = now
        refund.cancel_reason = cleaned
        refund.updated_at = now
        refund.version += 1
        await session.flush()
        self._transition(session, principal, refund, before, RefundStatus.CANCELLED, now, reason=cleaned)
        await session.flush()
        uow.record(self._event(principal, refund, "kopi.refund.cancelled"))
        return _view(refund, order.number)

    async def list_for_order(
        self, uow: UnitOfWork, principal: Principal, order_id: uuid.UUID
    ) -> builtins.list[RefundView]:
        order = await visible(
            uow.session,
            principal,
            KopiOrder,
            order_id,
            Permission.KOPI_ORDERS_READ,
            authorizer=self._authorizer,
            action="kopi.refund.list",
        )
        rows = (
            await uow.session.execute(
                select(KopiRefund)
                .where(KopiRefund.order_id == order.id)
                .order_by(KopiRefund.requested_at, KopiRefund.id)
            )
        ).scalars()
        return [_view(row, order.number) for row in rows]

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        status: RefundStatus | None = None,
    ) -> builtins.list[RefundView]:
        """The refunds of every unit the person reads orders of. The queues of what waits (REQUESTED,
        APPROVED) read oldest first; every other list newest first, so the cap drops the oldest rows."""
        units = await self._authorizer.units_for(
            principal, Permission.KOPI_ORDERS_READ, business_unit_id, action="kopi.refund.list"
        )
        if not units:
            return []
        statement = (
            select(KopiRefund, KopiOrder.number)
            .join(KopiOrder, KopiOrder.id == KopiRefund.order_id)
            .where(KopiRefund.business_unit_id.in_(list(units)))
        )
        if status is not None:
            statement = statement.where(KopiRefund.status == status.value)
        if status in (RefundStatus.REQUESTED, RefundStatus.APPROVED):
            statement = statement.order_by(KopiRefund.requested_at, KopiRefund.id)
        else:
            statement = statement.order_by(KopiRefund.requested_at.desc(), KopiRefund.id.desc())
        rows = (await uow.session.execute(statement.limit(LIST_LIMIT))).all()
        return [_view(refund, number) for refund, number in rows]

    # ------------------------------------------------------------------ helpers
    async def _decide(
        self,
        uow: UnitOfWork,
        principal: Principal,
        refund_id: uuid.UUID,
        target: RefundStatus,
        reason: str | None,
    ) -> RefundView:
        """Permission (403) → reason (400) → status (409) → not the requester (409 ``SELF_APPROVAL``) →
        step-up (401)."""
        session = uow.session
        action = "kopi.refund.approve" if target is RefundStatus.APPROVED else "kopi.refund.reject"
        refund, order = await self._locked(
            session, principal, refund_id, Permission.KOPI_REFUNDS_APPROVE, action
        )
        cleaned: str | None = None
        if target is RefundStatus.REJECTED:
            if reason is None:
                raise ValidationFailed(field_errors=[FieldError(field="reason", code="required")])
            cleaned = clean_reason(reason)
        before = self._movable(refund, target)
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
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()
        now = self._clock.now()
        refund.status = target.value
        refund.decided_by = principal.user_id
        refund.decided_at = now
        refund.decision_reason = cleaned
        # When the session last proved MFA: within the step-up window (checked above).
        refund.step_up_at = principal.session.auth_time
        refund.own_request = own
        refund.updated_at = now
        refund.version += 1
        await session.flush()
        self._transition(session, principal, refund, before, target, now, reason=cleaned)
        await session.flush()
        uow.record(
            self._event(
                principal,
                refund,
                "kopi.refund.approved" if target is RefundStatus.APPROVED else "kopi.refund.rejected",
                {"step_up": True, "own_request": own},
            )
        )
        return _view(refund, order.number)

    async def _locked(
        self,
        session: AsyncSession,
        principal: Principal,
        refund_id: uuid.UUID,
        permission: Permission,
        action: str,
    ) -> tuple[KopiRefund, KopiOrder]:
        """The visible refund (404) the person may act on (403), with its order locked, then the refund."""
        refund = await visible(
            session,
            principal,
            KopiRefund,
            refund_id,
            Permission.KOPI_ORDERS_READ,
            authorizer=self._authorizer,
            action=action,
        )
        await require_permission(
            principal,
            refund,
            permission,
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )
        # The order first, then the refund: every money command locks in this order.
        order = (
            await session.execute(
                select(KopiOrder)
                .where(KopiOrder.id == refund.order_id)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        refund = (
            await session.execute(
                select(KopiRefund)
                .where(KopiRefund.id == refund_id)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        return refund, order

    @staticmethod
    def _movable(refund: KopiRefund, target: RefundStatus) -> RefundStatus:
        current = RefundStatus(refund.status)
        if not can_transition(current, target):
            raise invalid_transition()
        return current

    @staticmethod
    async def _replay(
        session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> KopiRefund | None:
        existing = (
            await session.execute(
                select(KopiRefund)
                .where(
                    KopiRefund.requested_by == principal.user_id,
                    KopiRefund.idempotency_key == idempotency_key,
                )
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if existing is not None and existing.request_fingerprint != fingerprint:
            raise key_reused()
        return existing

    @staticmethod
    async def _order_number(session: AsyncSession, order_id: uuid.UUID) -> str | None:
        return (
            await session.execute(select(KopiOrder.number).where(KopiOrder.id == order_id))
        ).scalar_one_or_none()

    @staticmethod
    def _transition(
        session: AsyncSession,
        principal: Principal,
        refund: KopiRefund,
        before: RefundStatus | None,
        after: RefundStatus,
        now: datetime,
        *,
        reason: str | None = None,
    ) -> None:
        session.add(
            KopiRefundTransition(
                id=uuid.uuid4(),
                business_unit_id=refund.business_unit_id,
                refund_id=refund.id,
                from_status=None if before is None else before.value,
                to_status=after.value,
                actor_id=principal.user_id,
                reason=reason,
                created_at=now,
            )
        )

    @staticmethod
    def _event(
        principal: Principal, refund: KopiRefund, action: str, extra: dict[str, object] | None = None
    ) -> AuditEvent:
        metadata: dict[str, object] = {
            "order_id": str(refund.order_id),
            "amount": rupiah_text(refund.amount),
            "method": refund.method,
        }
        return event(
            principal,
            action=action,
            resource_type=RESOURCE_TYPE,
            resource_id=refund.id,
            business_unit_id=refund.business_unit_id,
            metadata=metadata | (extra or {}),
        )
