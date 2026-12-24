"""The Owner's decision on a manual discount above the policy (docs/phase-5/DESIGN.md section 7; plan Task 9).

* Only an order waiting for it (``MENUNGGU_DISKON``) is decided, by ``kopi.discounts.approve`` in its unit,
  with a fresh MFA (step-up), and never by the person who took the order unless that is the global Owner
  (audited ``own_request``).
* The decision is bound to the order as it stands: the request names the ``payload_hash`` the decider
  saw, which must still be the order's (409 ``ORDER_CHANGED``). Any later change to the order gives it
  another hash, so an approval lapses by itself; one hash is decided once (409 ``DISCOUNT_ALREADY_DECIDED``).
* A rejection carries its reason. Deciding does not change the order: the cashier confirms an approved order
  (``orders.py``) or changes a rejected one.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import select

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, StepUpRequired, ValidationFailed
from app.core.logging import get_logger
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.pricing import rupiah_text
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission, RoleCode
from app.domains.identity.principal import Principal
from app.domains.kopi.order_status import DRAFT_STATUSES, OrderStatus
from app.domains.kopi.orders import (
    RESOURCE_TYPE,
    OrderView,
    invalid_transition,
    order_view,
    price_order,
    record_transition,
    stored_input,
)
from app.domains.kopi.records import event
from app.domains.kopi.text import clean_reason
from app.domains.kopi.units import require_permission, visible
from app.infrastructure.models import KopiDiscountApproval, KopiOrder

log = get_logger(__name__)
ACTION = "kopi.discount.decide"


class Decision(StrEnum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class DiscountService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    async def decide(
        self,
        uow: UnitOfWork,
        principal: Principal,
        order_id: uuid.UUID,
        *,
        decision: Decision,
        payload_hash: str,
        reason: str | None = None,
    ) -> OrderView:
        session = uow.session
        order = await visible(
            session,
            principal,
            KopiOrder,
            order_id,
            Permission.KOPI_ORDERS_READ,
            authorizer=self._authorizer,
            action=ACTION,
            for_update=True,
        )
        await require_permission(
            principal,
            order,
            Permission.KOPI_DISCOUNTS_APPROVE,
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=ACTION,
        )
        if decision is Decision.REJECTED and reason is None:
            raise ValidationFailed(field_errors=[FieldError(field="reason", code="required")])
        cleaned = clean_reason(reason) if reason is not None else None
        # A draft saved within the policy can come to need an approval when a price, a promo or the policy
        # changes (confirmation then refuses it): the decision is on the order as it stands.
        if OrderStatus(order.status) not in DRAFT_STATUSES:
            raise invalid_transition()
        own = order.created_by == principal.user_id
        if own and not principal.holds_global_role(RoleCode.OWNER):
            raise await self._authorizer.deny(
                principal,
                action=ACTION,
                reason="self_approval_forbidden",
                error=Conflict(
                    "Someone other than the person who took the order decides its discount.",
                    code="SELF_APPROVAL",
                ),
                business_unit_id=order.business_unit_id,
                resource_type=RESOURCE_TYPE,
                resource_id=str(order.id),
            )
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=ACTION)
            raise StepUpRequired()
        pricing = await price_order(
            session, order.business_unit_id, await stored_input(session, order), on=order.business_date
        )
        if pricing.payload_hash != payload_hash:
            raise Conflict(
                "The order has changed since it was shown. Reload it and decide again.", code="ORDER_CHANGED"
            )
        before = OrderStatus(order.status)
        if before is OrderStatus.DRAFT and not pricing.needs_approval:
            raise invalid_transition()
        now = self._clock.now()
        decided = (
            await session.execute(
                select(KopiDiscountApproval.id).where(
                    KopiDiscountApproval.order_id == order.id,
                    KopiDiscountApproval.payload_hash == payload_hash,
                )
            )
        ).first()
        if decided is not None:
            raise Conflict("The discount on this order is already decided.", code="DISCOUNT_ALREADY_DECIDED")
        session.add(
            KopiDiscountApproval(
                id=uuid.uuid4(),
                business_unit_id=order.business_unit_id,
                order_id=order.id,
                payload_hash=payload_hash,
                decision=decision.value,
                reason=cleaned,
                decided_by=principal.user_id,
                decided_at=now,
                step_up_at=principal.session.auth_time,
                own_request=own,
            )
        )
        if before is OrderStatus.DRAFT:
            order.status = OrderStatus.MENUNGGU_DISKON.value
            order.updated_at = now
            order.version += 1
            record_transition(session, principal, order, before, OrderStatus.MENUNGGU_DISKON, now)
        await session.flush()
        discount_value = order.discount_value if order.discount_value is not None else Decimal(0)
        uow.record(
            event(
                principal,
                action=f"kopi.discount.{decision.value.lower()}",
                resource_type=RESOURCE_TYPE,
                resource_id=order.id,
                business_unit_id=order.business_unit_id,
                metadata={
                    "order_id": str(order.id),
                    "discount_kind": order.discount_kind,
                    "discount_value": rupiah_text(discount_value),
                    "discount": rupiah_text(pricing.totals.discount),
                    "total": rupiah_text(pricing.totals.total),
                    "step_up": True,
                    "own_request": own,
                },
            )
        )
        return await order_view(session, principal, order)
