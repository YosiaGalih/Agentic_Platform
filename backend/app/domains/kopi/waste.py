"""Stock thrown away (docs/phase-5/DESIGN.md section 5.2; IMPLEMENTATION_PLAN.md Task 5).

Sales/CS (``kopi.inventory.record``) records an item, a quantity in its base unit and why. The entry becomes a
``WASTE`` movement on the current business date, valued at the moving average of that moment; stock may go
below zero. An archived item's leftover stock can still be thrown away. The value is seen only with
``kopi.costs.read``. ``Idempotency-Key`` as for receipts: the same key and body return the same entry.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import FieldError, ValidationFailed
from app.domains.agents.canonical import payload_hash
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi import costing, inventory
from app.domains.kopi.business_day import current_business_date
from app.domains.kopi.day_close import ensure_open
from app.domains.kopi.quantities import quantity_text
from app.domains.kopi.records import check_idempotency_key, check_period, event, key_reused
from app.domains.kopi.text import clean_reason
from app.domains.kopi.units import require_permission, visible
from app.infrastructure.models import KopiItem, KopiWasteEntry

MAX_QUANTITY = Decimal(10_000_000)
LIST_LIMIT = 200


@dataclass(frozen=True)
class WasteView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    item_id: uuid.UUID
    item_code: str
    item_name: str
    quantity: Decimal
    reason: str
    value: Decimal | None  # kopi.costs.read only
    business_date: date
    recorded_by: uuid.UUID
    recorded_at: datetime


@dataclass(frozen=True)
class WastePage:
    entries: tuple[WasteView, ...]
    truncated: bool


def _view(principal: Principal, entry: KopiWasteEntry, item: KopiItem) -> WasteView:
    costs = principal.can_in_business_unit(Permission.KOPI_COSTS_READ, entry.business_unit_id)
    return WasteView(
        id=entry.id,
        business_unit_id=entry.business_unit_id,
        item_id=entry.item_id,
        item_code=item.code,
        item_name=item.name,
        quantity=entry.quantity,
        reason=entry.reason,
        value=entry.value if costs else None,
        business_date=entry.business_date,
        recorded_by=entry.recorded_by,
        recorded_at=entry.recorded_at,
    )


class WasteService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def record(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        item_id: uuid.UUID,
        quantity: Decimal,
        reason: str,
        idempotency_key: str,
    ) -> WasteView:
        """Key (400) → the item, seen with ``kopi.catalog.read`` (404) → ``kopi.inventory.record`` (403) →
        quantity and reason (400) → replay → the ``WASTE`` movement."""
        action = "kopi.waste.record"
        check_idempotency_key(idempotency_key)
        session = uow.session
        item = await visible(
            session,
            principal,
            KopiItem,
            item_id,
            Permission.KOPI_CATALOG_READ,
            authorizer=self._authorizer,
            action=action,
        )
        await require_permission(
            principal,
            item,
            Permission.KOPI_INVENTORY_RECORD,
            resource_type="kopi_item",
            authorizer=self._authorizer,
            action=action,
        )
        errors: list[FieldError] = []
        if not quantity.is_finite() or quantity <= 0 or quantity > MAX_QUANTITY:
            errors.append(FieldError(field="quantity", code="out_of_range"))
        try:
            reason = clean_reason(reason)
        except ValidationFailed as exc:
            errors.extend(exc.field_errors or ())
        if errors:
            raise ValidationFailed(field_errors=errors)
        fingerprint = payload_hash(
            {"item_id": str(item.id), "quantity": quantity_text(quantity), "reason": reason}
        )
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        unit = item.business_unit_id
        today = await current_business_date(session, unit, self._clock)
        await ensure_open(uow, principal, unit, today, action="kopi.waste.record")
        now = self._clock.now()
        # The entry is insert-only, so its value is known before it is written: the balance stays locked from
        # here to the end of the transaction, and the movement below is valued at the same average.
        current = (await inventory.balances(session, [item.id], lock=True))[item.id]
        _, value = costing.issue(current, quantity)
        entry = KopiWasteEntry(
            id=uuid.uuid4(),
            business_unit_id=unit,
            item_id=item.id,
            quantity=quantity,
            reason=reason,
            value=-value,
            business_date=today,
            recorded_by=principal.user_id,
            recorded_at=now,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
        )
        try:
            async with session.begin_nested():
                session.add(entry)
                await session.flush()
        except IntegrityError:
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            raise
        [posted] = await inventory.post(
            session,
            unit_id=unit,
            business_date=today,
            source_type=inventory.SourceType.WASTE,
            source_id=entry.id,
            recorded_by=principal.user_id,
            moves=[
                inventory.MovementInput(
                    item_id=item.id, kind=inventory.MovementKind.WASTE, quantity=-quantity
                )
            ],
            now=now,
        )
        if posted.value != value:  # the lock above makes this impossible; never record two different values
            raise RuntimeError("the waste value changed while the balance was locked")
        uow.record(
            event(
                principal,
                action="kopi.waste.recorded",
                resource_type="kopi_waste_entry",
                resource_id=entry.id,
                business_unit_id=unit,
                metadata={"item_id": str(item.id), "quantity": quantity_text(quantity)},
            )
        )
        return _view(principal, entry, item)

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        start: date | None = None,
        end: date | None = None,
    ) -> WastePage:
        """Newest first, at most 200 (``truncated`` when there are more)."""
        units = await self._authorizer.units_for(
            principal, Permission.KOPI_INVENTORY_RECORD, business_unit_id, action="kopi.waste.list"
        )
        if start is not None and end is not None:
            check_period(start, end)
        statement = (
            select(KopiWasteEntry, KopiItem)
            .join(KopiItem, KopiItem.id == KopiWasteEntry.item_id)
            .where(KopiWasteEntry.business_unit_id.in_(units))
        )
        if start is not None:
            statement = statement.where(KopiWasteEntry.business_date >= start)
        if end is not None:
            statement = statement.where(KopiWasteEntry.business_date <= end)
        statement = statement.order_by(
            KopiWasteEntry.business_date.desc(), KopiWasteEntry.recorded_at.desc(), KopiWasteEntry.id
        ).limit(LIST_LIMIT + 1)
        rows = (await uow.session.execute(statement)).all()
        return WastePage(
            entries=tuple(_view(principal, entry, item) for entry, item in rows[:LIST_LIMIT]),
            truncated=len(rows) > LIST_LIMIT,
        )

    @staticmethod
    async def _replay(
        session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> WasteView | None:
        found = (
            await session.execute(
                select(KopiWasteEntry, KopiItem)
                .join(KopiItem, KopiItem.id == KopiWasteEntry.item_id)
                .where(
                    KopiWasteEntry.recorded_by == principal.user_id,
                    KopiWasteEntry.idempotency_key == idempotency_key,
                )
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if found is None:
            return None
        entry, item = found
        if entry.request_fingerprint != fingerprint:
            raise key_reused()
        return _view(principal, entry, item)


__all__ = ["WastePage", "WasteService", "WasteView"]
