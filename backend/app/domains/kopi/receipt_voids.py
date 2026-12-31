"""Calling off a goods receipt that was typed wrong (docs/phase-9/BUILD_RULINGS.md, ruling 33; ADR-021
addendum).

* It takes who sees receipts and decides stock counts (``kopi.inventory.record`` and
  ``kopi.inventory.approve``: today the Owner), somebody other than who wrote it (the global Owner is exempt,
  audited ``own_request``), a reason and a fresh MFA. A receipt is called off once (409
  ``RECEIPT_ALREADY_VOIDED``); the right one is then written as any other.
* The receipt stays as it was written. Its goods leave the stock on the current business date, and the average
  is what it would have been without it (``inventory.void_receipt``). What was sold or made meanwhile keeps
  its cost.
* The drawer's cash out of the receipt is reversed while its day is open; a closed day keeps its drawer.
* An item that waits in a stock count holds it back (409 ``ITEM_IN_PENDING_COUNT``): the count would take the
  same goods out a second time.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, StepUpRequired
from app.core.logging import get_logger
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.pricing import rupiah_text
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission, RoleCode
from app.domains.identity.principal import Principal
from app.domains.kopi import inventory
from app.domains.kopi.adjustments import check_not_pending
from app.domains.kopi.business_day import current_business_date
from app.domains.kopi.cash import give_back_receipt_cash
from app.domains.kopi.day_close import ensure_open
from app.domains.kopi.receipts import PaymentSource, ReceiptView, receipt_views
from app.domains.kopi.records import event
from app.domains.kopi.text import clean_reason
from app.domains.kopi.units import require_permission, visible
from app.infrastructure.models import KopiPurchaseReceipt, KopiPurchaseReceiptLine, KopiReceiptVoid

log = get_logger("kbt.kopi.receipts")

ACTION = "kopi.receipt.void"
RESOURCE_TYPE = "kopi_receipt"


async def _called_off(session: AsyncSession, receipt_id: uuid.UUID) -> bool:
    return bool(await session.scalar(select(exists().where(KopiReceiptVoid.receipt_id == receipt_id))))


def _already() -> Conflict:
    return Conflict("This receipt was already called off.", code="RECEIPT_ALREADY_VOIDED")


class ReceiptVoidService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    async def void(
        self, uow: UnitOfWork, principal: Principal, receipt_id: uuid.UUID, *, reason: str
    ) -> ReceiptView:
        """Visible (404) → may decide, and the drawer when it paid (403) → reason (400) → not called off yet,
        by another person (409) → step-up (401) → day open, no count of its goods waits (409)."""
        session = uow.session
        receipt = await visible(
            session,
            principal,
            KopiPurchaseReceipt,
            receipt_id,
            Permission.KOPI_INVENTORY_RECORD,
            authorizer=self._authorizer,
            action=ACTION,
        )
        needed = [Permission.KOPI_INVENTORY_APPROVE]
        if receipt.payment_source == PaymentSource.KAS_LACI:
            needed.append(Permission.KOPI_CASH_RECORD)
        for permission in needed:
            await require_permission(
                principal,
                receipt,
                permission,
                resource_type=RESOURCE_TYPE,
                authorizer=self._authorizer,
                action=ACTION,
            )
        cleaned = clean_reason(reason)
        if await _called_off(session, receipt.id):
            raise _already()
        own = receipt.recorded_by == principal.user_id
        if own and not principal.holds_global_role(RoleCode.OWNER):
            raise await self._authorizer.deny(
                principal,
                action=ACTION,
                reason="self_approval_forbidden",
                error=Conflict(
                    "Someone other than the person who recorded it calls a receipt off.", code="SELF_APPROVAL"
                ),
                business_unit_id=receipt.business_unit_id,
                resource_type=RESOURCE_TYPE,
                resource_id=str(receipt.id),
            )
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=ACTION)
            raise StepUpRequired()

        unit = receipt.business_unit_id
        items = list(
            (
                await session.execute(
                    select(KopiPurchaseReceiptLine.item_id).where(
                        KopiPurchaseReceiptLine.receipt_id == receipt.id
                    )
                )
            ).scalars()
        )
        # The lock of the balances puts this in line with counts, sales and another attempt to call it off.
        await inventory.balances(session, items, lock=True)
        if await _called_off(session, receipt.id):
            raise _already()
        await check_not_pending(session, unit, items)
        today = await current_business_date(session, unit, self._clock)
        await ensure_open(uow, principal, unit, today, action=ACTION)
        now = self._clock.now()
        void = KopiReceiptVoid(
            id=uuid.uuid4(),
            business_unit_id=unit,
            receipt_id=receipt.id,
            business_date=today,
            reason=cleaned,
            voided_by=principal.user_id,
            voided_at=now,
            step_up_at=principal.session.auth_time,
            own_request=own,
        )
        session.add(void)
        await session.flush()
        lines = await inventory.void_receipt(session, void)
        cash = await give_back_receipt_cash(uow, principal, receipt.id, today=today, reason=cleaned, now=now)
        uow.record(
            event(
                principal,
                action="kopi.receipt.voided",
                resource_type=RESOURCE_TYPE,
                resource_id=receipt.id,
                business_unit_id=unit,
                metadata={
                    "lines": lines,
                    "payment_source": receipt.payment_source,
                    "total": rupiah_text(receipt.total),
                    "cash_reversed": cash,
                    "step_up": True,
                    "own_request": own,
                },
            )
        )
        return (await receipt_views(session, [receipt]))[0]


__all__ = ["ReceiptVoidService"]
