"""The cash drawer (docs/phase-5/DESIGN.md section 5.6; IMPLEMENTATION_PLAN.md Tasks 5 and 12).

One list per business date and unit, every entry with a reason, on the business date it is recorded:

* ``MODAL_AWAL`` (the opening float) and ``KAS_KELUAR`` (cash paid from the drawer) need
  ``kopi.cash.record``; ``SETORAN_OWNER`` and ``PENGAMBILAN_OWNER`` need ``kopi.dayclose.manage`` (Finance,
  the Owner), to record and to reverse.
* An entry recorded here is 1 to ``AMOUNT_MAX`` (100.000.000) whole rupiah (400 ``amount`` ``out_of_range``).
* An entry is never edited: a wrong one is reversed once (``DIBALIK``, with a reason) before its day closes.
* A goods receipt paid from the drawer writes its own ``KAS_KELUAR`` in the receipt's transaction. It carries
  the receipt as its source (at most one per receipt, ``uq_kopi_cash_movements_source``) and no idempotency
  key; it is not reversed by hand: calling the receipt off does it (:func:`give_back_receipt_cash`).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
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
from app.domains.kopi.day_close import ensure_open
from app.domains.kopi.records import check_idempotency_key, event, key_reused
from app.domains.kopi.text import clean_reason
from app.domains.kopi.units import require_kopi_unit, require_permission, visible
from app.infrastructure.models import KopiCashMovement

RECEIPT_REASON = "Pembelian barang"
RESOURCE_TYPE = "kopi_cash_movement"
LIST_LIMIT = 500
AMOUNT_MAX = Decimal(100_000_000)  # IMPLEMENTATION_PLAN.md Global Constraints: kas laci 1-100.000.000


class CashKind(StrEnum):
    MODAL_AWAL = "MODAL_AWAL"
    KAS_KELUAR = "KAS_KELUAR"
    SETORAN_OWNER = "SETORAN_OWNER"
    PENGAMBILAN_OWNER = "PENGAMBILAN_OWNER"


class CashStatus(StrEnum):
    TERCATAT = "TERCATAT"
    DIBALIK = "DIBALIK"


OWNER_KINDS = frozenset({CashKind.SETORAN_OWNER, CashKind.PENGAMBILAN_OWNER})


def permission_for(kind: CashKind) -> Permission:
    """What recording or reversing an entry of ``kind`` needs."""
    return Permission.KOPI_DAYCLOSE_MANAGE if kind in OWNER_KINDS else Permission.KOPI_CASH_RECORD


@dataclass(frozen=True, slots=True)
class CashInput:
    business_unit_id: uuid.UUID
    kind: CashKind
    amount: Decimal
    reason: str


@dataclass(frozen=True, slots=True)
class CashMovementView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    business_date: date
    kind: str
    amount: Decimal
    reason: str
    status: str
    source_type: str | None
    source_id: uuid.UUID | None
    recorded_by: uuid.UUID
    recorded_at: datetime
    reversed_by: uuid.UUID | None
    reversed_at: datetime | None
    reverse_reason: str | None
    version: int


@dataclass(frozen=True, slots=True)
class DrawerView:
    business_unit_id: uuid.UUID
    business_date: date
    movements: tuple[CashMovementView, ...]
    truncated: bool


def movement_view(row: KopiCashMovement) -> CashMovementView:
    return CashMovementView(
        id=row.id,
        business_unit_id=row.business_unit_id,
        business_date=row.business_date,
        kind=row.kind,
        amount=row.amount,
        reason=row.reason,
        status=row.status,
        source_type=row.source_type,
        source_id=row.source_id,
        recorded_by=row.recorded_by,
        recorded_at=row.recorded_at,
        reversed_by=row.reversed_by,
        reversed_at=row.reversed_at,
        reverse_reason=row.reverse_reason,
        version=row.version,
    )


def _event(principal: Principal, movement: KopiCashMovement, action: str) -> AuditEvent:
    return event(
        principal,
        action=action,
        resource_type=RESOURCE_TYPE,
        resource_id=movement.id,
        business_unit_id=movement.business_unit_id,
        metadata={
            "kind": movement.kind,
            "amount": rupiah_text(movement.amount),
            "source_type": movement.source_type,
        },
    )


async def record_receipt_cash_out(
    uow: UnitOfWork,
    principal: Principal,
    *,
    unit_id: uuid.UUID,
    business_date: date,
    receipt_id: uuid.UUID,
    amount: Decimal,
    now: datetime,
) -> KopiCashMovement:
    """Cash paid from the drawer for a receipt (``amount`` > 0, whole rupiah); audited
    ``kopi.cash.recorded``. The caller has checked ``kopi.cash.record``."""
    movement = KopiCashMovement(
        id=uuid.uuid4(),
        business_unit_id=unit_id,
        business_date=business_date,
        kind=CashKind.KAS_KELUAR.value,
        amount=amount,
        currency_code="IDR",
        reason=RECEIPT_REASON,
        status=CashStatus.TERCATAT.value,
        reversed_by=None,
        reversed_at=None,
        reverse_reason=None,
        source_type="RECEIPT",
        source_id=receipt_id,
        recorded_by=principal.user_id,
        recorded_at=now,
        idempotency_key=None,
        request_fingerprint=None,
        updated_at=now,
        version=1,
    )
    uow.session.add(movement)
    await uow.session.flush()
    uow.record(_event(principal, movement, "kopi.cash.recorded"))
    return movement


def _reverse(movement: KopiCashMovement, principal: Principal, *, reason: str, now: datetime) -> None:
    movement.status = CashStatus.DIBALIK.value
    movement.reversed_by = principal.user_id
    movement.reversed_at = now
    movement.reverse_reason = reason
    movement.updated_at = now
    movement.version += 1


async def give_back_receipt_cash(
    uow: UnitOfWork, principal: Principal, receipt_id: uuid.UUID, *, today: date, reason: str, now: datetime
) -> bool:
    """The receipt is called off: its cash out is reversed on the same business day, which the caller holds
    open. A day that is over keeps its drawer. True when there was one to reverse."""
    movement = (
        await uow.session.execute(
            select(KopiCashMovement)
            .where(
                KopiCashMovement.source_type == "RECEIPT",
                KopiCashMovement.source_id == receipt_id,
                KopiCashMovement.business_date == today,
                KopiCashMovement.status == CashStatus.TERCATAT.value,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if movement is None:
        return False
    _reverse(movement, principal, reason=reason, now=now)
    await uow.session.flush()
    uow.record(_event(principal, movement, "kopi.cash.reversed"))
    return True


class CashService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def record(
        self, uow: UnitOfWork, principal: Principal, data: CashInput, *, idempotency_key: str
    ) -> CashMovementView:
        """Key (400) → permission for the kind (403) → unit (409) → amount and reason (400) → replay."""
        action = "kopi.cash.record"
        check_idempotency_key(idempotency_key)
        session = uow.session
        unit = data.business_unit_id
        await self._authorizer.units_for(principal, permission_for(data.kind), unit, action=action)
        await require_kopi_unit(session, unit)
        if data.amount > AMOUNT_MAX:
            raise ValidationFailed(field_errors=[FieldError(field="amount", code="out_of_range")])
        reason = clean_reason(data.reason)
        fingerprint = payload_hash(
            {
                "business_unit_id": str(unit),
                "kind": data.kind.value,
                "amount": rupiah_text(data.amount),
                "reason": reason,
            }
        )
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return movement_view(replay)
        today = await current_business_date(session, unit, self._clock)
        await ensure_open(uow, principal, unit, today, action="kopi.cash.record")
        now = self._clock.now()
        movement = KopiCashMovement(
            id=uuid.uuid4(),
            business_unit_id=unit,
            business_date=today,
            kind=data.kind.value,
            amount=data.amount,
            currency_code="IDR",
            reason=reason,
            status=CashStatus.TERCATAT.value,
            reversed_by=None,
            reversed_at=None,
            reverse_reason=None,
            source_type=None,
            source_id=None,
            recorded_by=principal.user_id,
            recorded_at=now,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            updated_at=now,
            version=1,
        )
        try:
            async with session.begin_nested():
                session.add(movement)
                await session.flush()
        except IntegrityError:
            # The same key, committed meanwhile by the same person (a double tap).
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is not None:
                return movement_view(replay)
            raise
        uow.record(_event(principal, movement, "kopi.cash.recorded"))
        return movement_view(movement)

    async def reverse(
        self, uow: UnitOfWork, principal: Principal, movement_id: uuid.UUID, *, reason: str
    ) -> CashMovementView:
        """Visible (404) → permission for the kind (403) → reason (400) → status, source (409)."""
        action = "kopi.cash.reverse"
        session = uow.session
        movement = await visible(
            session,
            principal,
            KopiCashMovement,
            movement_id,
            Permission.KOPI_CASH_RECORD,
            authorizer=self._authorizer,
            action=action,
            for_update=True,
        )
        await require_permission(
            principal,
            movement,
            permission_for(CashKind(movement.kind)),
            resource_type=RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )
        cleaned = clean_reason(reason)
        await ensure_open(uow, principal, movement.business_unit_id, movement.business_date, action=action)
        if movement.status != CashStatus.TERCATAT:
            raise Conflict("This entry was already reversed.", code="CASH_NOT_REVERSIBLE")
        if movement.source_type is not None:
            raise Conflict(
                "Cash paid for a goods receipt is given back by calling the receipt off.",
                code="CASH_NOT_REVERSIBLE",
                details={"reason": [movement.source_type]},
            )
        _reverse(movement, principal, reason=cleaned, now=self._clock.now())
        await session.flush()
        uow.record(_event(principal, movement, "kopi.cash.reversed"))
        return movement_view(movement)

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID,
        business_date: date | None = None,
    ) -> DrawerView:
        """The drawer of one unit on one business date (today by default), oldest first."""
        await self._authorizer.units_for(
            principal, Permission.KOPI_CASH_RECORD, business_unit_id, action="kopi.cash.list"
        )
        session = uow.session
        day = business_date or await current_business_date(session, business_unit_id, self._clock)
        rows = list(
            (
                await session.execute(
                    select(KopiCashMovement)
                    .where(
                        KopiCashMovement.business_unit_id == business_unit_id,
                        KopiCashMovement.business_date == day,
                    )
                    .order_by(KopiCashMovement.recorded_at, KopiCashMovement.id)
                    .limit(LIST_LIMIT + 1)
                )
            ).scalars()
        )
        return DrawerView(
            business_unit_id=business_unit_id,
            business_date=day,
            movements=tuple(movement_view(row) for row in rows[:LIST_LIMIT]),
            truncated=len(rows) > LIST_LIMIT,
        )

    @staticmethod
    async def _replay(
        session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> KopiCashMovement | None:
        existing = (
            await session.execute(
                select(KopiCashMovement).where(
                    KopiCashMovement.recorded_by == principal.user_id,
                    KopiCashMovement.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            return None
        if existing.request_fingerprint != fingerprint:
            raise key_reused()
        return existing


__all__ = [
    "LIST_LIMIT",
    "OWNER_KINDS",
    "RECEIPT_REASON",
    "RESOURCE_TYPE",
    "CashInput",
    "CashKind",
    "CashMovementView",
    "CashService",
    "CashStatus",
    "DrawerView",
    "movement_view",
    "permission_for",
    "record_receipt_cash_out",
]
