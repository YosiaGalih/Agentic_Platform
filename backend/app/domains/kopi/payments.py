"""Payments of kopi orders (docs/phase-5/DESIGN.md section 5.4; IMPLEMENTATION_PLAN.md Task 10).

* Recorded with ``kopi.orders.manage`` (Sales/CS, the Owner) on a ``DIKONFIRMASI`` or ``SELESAI`` order (409
  ``ORDER_NOT_PAYABLE``), one or more rows per order: ``TUNAI``, ``QRIS``, ``TRANSFER`` or ``MARKETPLACE``.
  ``QRIS`` and ``TRANSFER`` name a reference (at most 64 characters). ``MARKETPLACE`` is the only method of a
  marketplace order and is refused at the counter (409 ``METHOD_NOT_FOR_CHANNEL``).
* Under the order's row lock, money received plus the new amount never exceeds the total (409 ``OVERPAYMENT``,
  whose details say what is left), so two payments at once are judged one after the other. An
  ``Idempotency-Key`` (per person) makes a retry return the order as it is now, without a second payment; the
  same key for a different payment is a 409 ``IDEMPOTENCY_KEY_REUSED``.
* A payment carries the business day it was recorded on, not the order's (the cash of that day).
* A mistake is reversed (``DIBALIK``, with a reason), never edited; a reversed payment is not reversed again
  (409 ``PAYMENT_NOT_REVERSIBLE``), nor is one whose reversal would leave less money than the order's refunds
  hold (the same code, ``details.reason`` ``REFUNDS``).
* Read with ``kopi.orders.read``. Audit ``kopi.payment.recorded|reversed``: the order, method and amount;
  never the reference or the reason.
"""

from __future__ import annotations

import builtins
import uuid
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, ValidationFailed
from app.domains.agents.canonical import payload_hash
from app.domains.audit.service import AuditEvent
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.pricing import rupiah_text
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.business_day import current_business_date
from app.domains.kopi.channels import ChannelKind
from app.domains.kopi.day_close import ensure_open
from app.domains.kopi.money import PAYABLE, PaymentView, money_of, order_payments
from app.domains.kopi.order_status import OrderStatus
from app.domains.kopi.orders import OrderView, order_view
from app.domains.kopi.records import check_idempotency_key, event, key_reused
from app.domains.kopi.text import clean_reason, clean_reference
from app.domains.kopi.units import changeable, require_permission, visible
from app.infrastructure.models import KopiChannel, KopiOrder, KopiPayment

RESOURCE_TYPE = "kopi_payment"
ORDER_RESOURCE_TYPE = "kopi_order"
CURRENCY = "IDR"


class PaymentMethod(StrEnum):
    TUNAI = "TUNAI"
    QRIS = "QRIS"
    TRANSFER = "TRANSFER"
    MARKETPLACE = "MARKETPLACE"


REFERENCE_METHODS = frozenset({PaymentMethod.QRIS, PaymentMethod.TRANSFER})


class PaymentStatusName(StrEnum):
    TERCATAT = "TERCATAT"
    DIBALIK = "DIBALIK"


@dataclass(frozen=True)
class PaymentInput:
    method: PaymentMethod
    amount: Decimal
    reference: str | None = None


def clean_payment_reference(method: PaymentMethod, reference: str | None) -> str | None:
    """A reference is kept for any method; ``QRIS`` and ``TRANSFER`` need one (400 ``reference`` required)."""
    cleaned = clean_reference(reference) if reference is not None and reference.strip() else None
    if cleaned is None and method in REFERENCE_METHODS:
        raise ValidationFailed(field_errors=[FieldError(field="reference", code="required")])
    return cleaned


async def check_method_for_channel(session: AsyncSession, order: KopiOrder, method: PaymentMethod) -> None:
    """``MARKETPLACE`` money is the only money of a marketplace order, and only of one."""
    kind = (
        await session.execute(select(KopiChannel.kind).where(KopiChannel.id == order.channel_id))
    ).scalar_one()
    if (method is PaymentMethod.MARKETPLACE) != (kind == ChannelKind.MARKETPLACE):
        raise Conflict("This method does not fit the order's channel.", code="METHOD_NOT_FOR_CHANNEL")


def _fingerprint(order_id: uuid.UUID, data: PaymentInput, reference: str | None) -> str:
    return payload_hash(
        {
            "order_id": str(order_id),
            "method": data.method.value,
            "amount": rupiah_text(data.amount),
            "reference": reference,
        }
    )


class PaymentService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def record(
        self,
        uow: UnitOfWork,
        principal: Principal,
        order_id: uuid.UUID,
        data: PaymentInput,
        *,
        idempotency_key: str,
    ) -> OrderView:
        """Key (400) → order (404/403, locked) → input (400) → replay → status, channel, total (409)."""
        check_idempotency_key(idempotency_key)
        session = uow.session
        order = await changeable(
            session,
            principal,
            KopiOrder,
            order_id,
            Permission.KOPI_ORDERS_MANAGE,
            read=Permission.KOPI_ORDERS_READ,
            resource_type=ORDER_RESOURCE_TYPE,
            authorizer=self._authorizer,
            action="kopi.payment.record",
        )
        reference = clean_payment_reference(data.method, data.reference)
        fingerprint = _fingerprint(order.id, data, reference)
        if await self._replay(session, principal, idempotency_key, fingerprint):
            return await order_view(session, principal, order)
        today = await current_business_date(session, order.business_unit_id, self._clock)
        await ensure_open(uow, principal, order.business_unit_id, today, action="kopi.payment.record")
        if OrderStatus(order.status) not in PAYABLE:
            raise Conflict("Only a confirmed or finished order takes payments.", code="ORDER_NOT_PAYABLE")
        await check_method_for_channel(session, order, data.method)
        money = await money_of(session, order.id)
        if order.total is None or money.received + data.amount > order.total:
            raise Conflict(
                "The payment is more than what is left to pay.",
                code="OVERPAYMENT",
                details={"remaining": [rupiah_text(money.remaining or Decimal(0))]},
            )
        now = self._clock.now()
        payment = KopiPayment(
            id=uuid.uuid4(),
            business_unit_id=order.business_unit_id,
            order_id=order.id,
            business_date=today,
            method=data.method.value,
            amount=data.amount,
            currency_code=CURRENCY,
            reference=reference,
            status=PaymentStatusName.TERCATAT.value,
            recorded_by=principal.user_id,
            recorded_at=now,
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
            # The same key, committed meanwhile by the same person for another order.
            if await self._replay(session, principal, idempotency_key, fingerprint):
                return await order_view(session, principal, order)
            raise
        uow.record(self._event(principal, payment, "kopi.payment.recorded"))
        return await order_view(session, principal, order)

    async def reverse(
        self, uow: UnitOfWork, principal: Principal, payment_id: uuid.UUID, *, reason: str
    ) -> OrderView:
        session = uow.session
        action = "kopi.payment.reverse"
        payment = await visible(
            session,
            principal,
            KopiPayment,
            payment_id,
            Permission.KOPI_ORDERS_READ,
            authorizer=self._authorizer,
            action=action,
        )
        await require_permission(
            principal,
            payment,
            Permission.KOPI_ORDERS_MANAGE,
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )
        cleaned = clean_reason(reason)
        await ensure_open(uow, principal, payment.business_unit_id, payment.business_date, action=action)
        # The order first, then the payment: every money command locks in this order.
        order = (
            await session.execute(
                select(KopiOrder)
                .where(KopiOrder.id == payment.order_id)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        payment = (
            await session.execute(
                select(KopiPayment)
                .where(KopiPayment.id == payment_id)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        if payment.status != PaymentStatusName.TERCATAT:
            raise Conflict("This payment was already reversed.", code="PAYMENT_NOT_REVERSIBLE")
        money = await money_of(session, order.id)
        if money.received - payment.amount < money.reserved:
            raise Conflict(
                "Refunds of the order hold this money; cancel or reject them first.",
                code="PAYMENT_NOT_REVERSIBLE",
                details={"reason": ["REFUNDS"], "reserved": [rupiah_text(money.reserved)]},
            )
        now = self._clock.now()
        payment.status = PaymentStatusName.DIBALIK.value
        payment.reversed_by = principal.user_id
        payment.reversed_at = now
        payment.reverse_reason = cleaned
        payment.updated_at = now
        payment.version += 1
        await session.flush()
        uow.record(self._event(principal, payment, "kopi.payment.reversed"))
        return await order_view(session, principal, order)

    async def list(
        self, uow: UnitOfWork, principal: Principal, order_id: uuid.UUID
    ) -> builtins.list[PaymentView]:
        order = await visible(
            uow.session,
            principal,
            KopiOrder,
            order_id,
            Permission.KOPI_ORDERS_READ,
            authorizer=self._authorizer,
            action="kopi.payment.list",
        )
        return list(await order_payments(uow.session, order.id))

    # ------------------------------------------------------------------ helpers
    @staticmethod
    async def _replay(
        session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> bool:
        existing = (
            await session.execute(
                select(KopiPayment.request_fingerprint).where(
                    KopiPayment.recorded_by == principal.user_id,
                    KopiPayment.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            return False
        if existing != fingerprint:
            raise key_reused()
        return True

    @staticmethod
    def _event(principal: Principal, payment: KopiPayment, action: str) -> AuditEvent:
        return event(
            principal,
            action=action,
            resource_type=RESOURCE_TYPE,
            resource_id=payment.id,
            business_unit_id=payment.business_unit_id,
            metadata={
                "order_id": str(payment.order_id),
                "method": payment.method,
                "amount": rupiah_text(payment.amount),
            },
        )
