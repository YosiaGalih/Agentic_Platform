"""Day close and closed business days (docs/phase-5/DESIGN.md section 5.6; IMPLEMENTATION_PLAN.md Task 12).

A business date of a unit is closed once, by someone with ``kopi.dayclose.manage`` (Finance, the Owner) with
step-up, never ahead of the unit's current business date. It waits for every ``DIKONFIRMASI`` order of the
date to be finished or cancelled and for every finished counter order of the date to be paid or marked
pay-later. The backend computes what each method should hold from the rows dated that business date:

* cash = opening float + cash payments - cash refunds completed - cash paid out + Owner deposits - Owner
  drawings (``costing.expected_cash``; reversed payments and entries do not count);
* QRIS and transfer = payments - refunds completed by that method.

The closer enters what they counted; a difference on any method needs a note. ``closed_by_recorder`` says
the closer also recorded a payment or a cash entry of the date (a one-person shop may close its own day).

A closed date takes nothing new and nothing changed: orders, payments, completed refunds, cash entries and
stock movements of the date are refused by the ``guard_kopi_day_open`` trigger for every role, and every
service asks ``ensure_open`` first, so the person gets a 409 ``DAY_CLOSED`` that is audited on its own.

Locking: every writer takes the date's advisory lock shared (``ensure_open``, and the trigger again); the
close takes it alone and no row lock, so it counts only committed work and nothing joins the date after it.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, StepUpRequired, ValidationFailed
from app.core.logging import get_logger
from app.domains.agents.canonical import payload_hash
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.pricing import rupiah_text
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.business_day import current_business_date
from app.domains.kopi.costing import difference, expected_cash
from app.domains.kopi.records import check_idempotency_key, check_period, event, key_reused
from app.domains.kopi.text import clean_note
from app.domains.kopi.units import require_kopi_unit
from app.infrastructure.models import KopiDayClose

log = get_logger("kbt.kopi.day_close")

RESOURCE_TYPE = "kopi_day_close"
DAY_RESOURCE_TYPE = "kopi_business_day"
DENIED_ACTION = "kopi.day.denied"
EARLIER_DATES_LIMIT = 31
ORDERS_LIMIT = 200
METHODS = ("cash", "qris", "transfer")

_LOCK_SHARED = text("SELECT pg_advisory_xact_lock_shared(app.kopi_day_lock_key(:unit, :day))")
_LOCK_ALONE = text("SELECT pg_advisory_xact_lock(app.kopi_day_lock_key(:unit, :day))")
_IS_CLOSED = text("SELECT app.kopi_day_is_closed(:unit, :day)")


# ---------------------------------------------------------------------- closed days
def day_closed(business_date: date) -> Conflict:
    return Conflict(
        "This business day is closed. Record the correction on the current business day.",
        code="DAY_CLOSED",
        details={"business_date": [business_date.isoformat()]},
    )


async def ensure_open(
    uow: UnitOfWork, principal: Principal, unit_id: uuid.UUID, business_date: date, *, action: str
) -> None:
    """Hold ``business_date`` of the unit open until this transaction ends (the advisory lock, shared), or
    refuse with 409 ``DAY_CLOSED``, audited in its own transaction as ``kopi.day.denied``."""
    session = uow.session
    params = {"unit": unit_id, "day": business_date}
    await session.execute(_LOCK_SHARED, params)
    if not (await session.execute(_IS_CLOSED, params)).scalar_one():
        return
    error = day_closed(business_date)
    await uow.record_independent(
        AuditEvent(
            action=DENIED_ACTION,
            resource_type=DAY_RESOURCE_TYPE,
            resource_id=business_date.isoformat(),
            outcome=Outcome.DENIED,
            actor_type=ActorType.USER,
            actor_user_id=principal.user_id,
            actor_session_id=principal.session.id,
            business_unit_id=unit_id,
            reason_code=error.code,
            metadata={"attempted_action": action, "business_date": business_date.isoformat()},
        )
    )
    log.info("kopi_day_closed_refused", action=action)
    raise error


# ---------------------------------------------------------------------- views
@dataclass(frozen=True, slots=True)
class Amounts:
    cash: Decimal
    qris: Decimal
    transfer: Decimal

    def as_text(self) -> dict[str, str]:
        return {method: rupiah_text(getattr(self, method)) for method in METHODS}

    def any_nonzero(self) -> bool:
        return any(getattr(self, method) != 0 for method in METHODS)


@dataclass(frozen=True, slots=True)
class Parts:
    modal_awal: Decimal
    cash_payments: Decimal
    cash_refunds: Decimal
    cash_out: Decimal
    owner_in: Decimal
    owner_out: Decimal
    qris_payments: Decimal
    qris_refunds: Decimal
    transfer_payments: Decimal
    transfer_refunds: Decimal

    def expected(self) -> Amounts:
        return Amounts(
            cash=expected_cash(
                self.modal_awal,
                self.cash_payments,
                self.cash_refunds,
                self.cash_out,
                self.owner_in,
                self.owner_out,
            ),
            qris=self.qris_payments - self.qris_refunds,
            transfer=self.transfer_payments - self.transfer_refunds,
        )


@dataclass(frozen=True, slots=True)
class OrderRef:
    id: uuid.UUID
    number: str | None


@dataclass(frozen=True, slots=True)
class UnpaidOrder:
    id: uuid.UUID
    number: str | None
    remaining: Decimal


@dataclass(frozen=True, slots=True)
class DayCloseView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    business_date: date
    expected: Amounts
    counted: Amounts
    difference: Amounts
    note: str | None
    closed_by: uuid.UUID
    closed_at: datetime
    closed_by_recorder: bool


@dataclass(frozen=True, slots=True)
class DayClosePreview:
    business_unit_id: uuid.UUID
    business_date: date
    close: DayCloseView | None
    expected: Amounts
    parts: Parts
    counted: dict[str, Decimal | None] | None
    differences: dict[str, Decimal | None] | None
    note_required: bool
    open_orders: tuple[OrderRef, ...]
    unpaid_direct_orders: tuple[UnpaidOrder, ...]
    closer_recorded: bool
    unclosed_earlier_dates: tuple[date, ...]

    @property
    def closed(self) -> bool:
        return self.close is not None


@dataclass(frozen=True, slots=True)
class DayCloseInput:
    business_unit_id: uuid.UUID
    business_date: date
    counted: Amounts
    note: str | None


def close_view(row: KopiDayClose) -> DayCloseView:
    expected = Amounts(row.expected_cash, row.expected_qris, row.expected_transfer)
    counted = Amounts(row.counted_cash, row.counted_qris, row.counted_transfer)
    return DayCloseView(
        id=row.id,
        business_unit_id=row.business_unit_id,
        business_date=row.business_date,
        expected=expected,
        counted=counted,
        difference=_difference(expected, counted),
        note=row.note,
        closed_by=row.closed_by,
        closed_at=row.closed_at,
        closed_by_recorder=row.closed_by_recorder,
    )


def _difference(expected: Amounts, counted: Amounts) -> Amounts:
    return Amounts(
        cash=difference(expected.cash, counted.cash),
        qris=difference(expected.qris, counted.qris),
        transfer=difference(expected.transfer, counted.transfer),
    )


# ---------------------------------------------------------------------- the figures (SQL)
_PARTS = text(
    """
    WITH cash AS (
        SELECT kind, sum(amount) AS amount FROM app.kopi_cash_movements
        WHERE business_unit_id = :unit AND business_date = :day AND status = 'TERCATAT'
        GROUP BY kind
    ), paid AS (
        SELECT method, sum(amount) AS amount FROM app.kopi_payments
        WHERE business_unit_id = :unit AND business_date = :day AND status = 'TERCATAT'
        GROUP BY method
    ), refunded AS (
        SELECT method, sum(amount) AS amount FROM app.kopi_refunds
        WHERE business_unit_id = :unit AND completed_business_date = :day AND status = 'COMPLETED'
        GROUP BY method
    )
    SELECT
        coalesce((SELECT amount FROM cash WHERE kind = 'MODAL_AWAL'), 0) AS modal_awal,
        coalesce((SELECT amount FROM paid WHERE method = 'TUNAI'), 0) AS cash_payments,
        coalesce((SELECT amount FROM refunded WHERE method = 'TUNAI'), 0) AS cash_refunds,
        coalesce((SELECT amount FROM cash WHERE kind = 'KAS_KELUAR'), 0) AS cash_out,
        coalesce((SELECT amount FROM cash WHERE kind = 'SETORAN_OWNER'), 0) AS owner_in,
        coalesce((SELECT amount FROM cash WHERE kind = 'PENGAMBILAN_OWNER'), 0) AS owner_out,
        coalesce((SELECT amount FROM paid WHERE method = 'QRIS'), 0) AS qris_payments,
        coalesce((SELECT amount FROM refunded WHERE method = 'QRIS'), 0) AS qris_refunds,
        coalesce((SELECT amount FROM paid WHERE method = 'TRANSFER'), 0) AS transfer_payments,
        coalesce((SELECT amount FROM refunded WHERE method = 'TRANSFER'), 0) AS transfer_refunds
    """
)

_OPEN_ORDERS = text(
    """
    SELECT id, number FROM app.kopi_orders
    WHERE business_unit_id = :unit AND business_date = :day AND status = 'DIKONFIRMASI'
    ORDER BY number, id
    LIMIT :limit
    """
)

_UNPAID_DIRECT = text(
    """
    WITH orders AS (
        SELECT o.id, o.number, o.total FROM app.kopi_orders o
        JOIN app.kopi_channels c ON c.id = o.channel_id
        WHERE o.business_unit_id = :unit AND o.business_date = :day AND o.status = 'SELESAI'
          AND c.kind = 'LANGSUNG' AND NOT o.pay_later
    ), received AS (
        SELECT p.order_id, sum(p.amount) AS amount FROM app.kopi_payments p
        JOIN orders ON orders.id = p.order_id
        WHERE p.status = 'TERCATAT'
        GROUP BY p.order_id
    )
    SELECT orders.id, orders.number, orders.total - coalesce(received.amount, 0) AS remaining
    FROM orders LEFT JOIN received ON received.order_id = orders.id
    WHERE coalesce(received.amount, 0) < orders.total
    ORDER BY orders.number, orders.id
    LIMIT :limit
    """
)

_RECORDED_BY = text(
    """
    SELECT EXISTS (
        SELECT 1 FROM app.kopi_payments
        WHERE business_unit_id = :unit AND business_date = :day AND recorded_by = :user
    ) OR EXISTS (
        SELECT 1 FROM app.kopi_cash_movements
        WHERE business_unit_id = :unit AND business_date = :day AND recorded_by = :user
    )
    """
)

# Dates with money or a confirmed sale before :day that no close covers, newest first.
_UNCLOSED_EARLIER = text(
    """
    SELECT day FROM (
        SELECT business_date AS day FROM app.kopi_payments
        WHERE business_unit_id = :unit AND business_date < :day
        UNION
        SELECT business_date FROM app.kopi_cash_movements
        WHERE business_unit_id = :unit AND business_date < :day
        UNION
        SELECT business_date FROM app.kopi_orders
        WHERE business_unit_id = :unit AND business_date < :day AND confirmed_at IS NOT NULL
        UNION
        SELECT completed_business_date FROM app.kopi_refunds
        WHERE business_unit_id = :unit AND completed_business_date < :day
    ) active
    WHERE NOT EXISTS (
        SELECT 1 FROM app.kopi_day_closes c WHERE c.business_unit_id = :unit AND c.business_date = active.day
    )
    ORDER BY day DESC
    LIMIT :limit
    """
)


async def day_parts(session: AsyncSession, unit: uuid.UUID, day: date) -> Parts:
    row = (await session.execute(_PARTS, {"unit": unit, "day": day})).one()
    return Parts(**{name: Decimal(value) for name, value in row._mapping.items()})


async def _open_orders(session: AsyncSession, unit: uuid.UUID, day: date) -> tuple[OrderRef, ...]:
    rows = await session.execute(_OPEN_ORDERS, {"unit": unit, "day": day, "limit": ORDERS_LIMIT})
    return tuple(OrderRef(id=row.id, number=row.number) for row in rows)


async def _unpaid_direct(session: AsyncSession, unit: uuid.UUID, day: date) -> tuple[UnpaidOrder, ...]:
    rows = await session.execute(_UNPAID_DIRECT, {"unit": unit, "day": day, "limit": ORDERS_LIMIT})
    return tuple(UnpaidOrder(id=row.id, number=row.number, remaining=Decimal(row.remaining)) for row in rows)


async def _recorded_by(session: AsyncSession, unit: uuid.UUID, day: date, user: uuid.UUID) -> bool:
    return bool((await session.execute(_RECORDED_BY, {"unit": unit, "day": day, "user": user})).scalar_one())


async def _unclosed_earlier(session: AsyncSession, unit: uuid.UUID, day: date) -> tuple[date, ...]:
    rows = await session.execute(_UNCLOSED_EARLIER, {"unit": unit, "day": day, "limit": EARLIER_DATES_LIMIT})
    return tuple(row.day for row in rows)


async def _stored(session: AsyncSession, unit: uuid.UUID, day: date) -> KopiDayClose | None:
    return (
        await session.execute(
            select(KopiDayClose).where(
                KopiDayClose.business_unit_id == unit, KopiDayClose.business_date == day
            )
        )
    ).scalar_one_or_none()


def _not_started() -> Conflict:
    return Conflict("This business day has not started yet.", code="DAY_NOT_STARTED")


def _orders_waiting(code: str, message: str, orders: tuple[Any, ...]) -> Conflict:
    return Conflict(
        message, code=code, details={"orders": [order.number or str(order.id) for order in orders]}
    )


# ---------------------------------------------------------------------- the service
class DayCloseService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    async def preview(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID,
        business_date: date,
        counted: dict[str, Decimal | None] | None = None,
    ) -> DayClosePreview:
        """What the close of ``business_date`` would hold and wait for; a closed date shows its close."""
        await self._authorizer.units_for(
            principal, Permission.KOPI_DAYCLOSE_MANAGE, business_unit_id, action="kopi.day.preview"
        )
        session = uow.session
        await require_kopi_unit(session, business_unit_id)
        if business_date > await current_business_date(session, business_unit_id, self._clock):
            raise _not_started()
        stored = await _stored(session, business_unit_id, business_date)
        parts = await day_parts(session, business_unit_id, business_date)
        expected = parts.expected()
        given = {method: value for method, value in (counted or {}).items() if value is not None}
        differences: dict[str, Decimal | None] | None = None
        if given:
            differences = {
                method: difference(getattr(expected, method), given[method]) if method in given else None
                for method in METHODS
            }
        return DayClosePreview(
            business_unit_id=business_unit_id,
            business_date=business_date,
            close=None if stored is None else close_view(stored),
            expected=expected,
            parts=parts,
            counted=None if not given else {method: given.get(method) for method in METHODS},
            differences=differences,
            note_required=differences is not None and any(value for value in differences.values()),
            open_orders=await _open_orders(session, business_unit_id, business_date),
            unpaid_direct_orders=await _unpaid_direct(session, business_unit_id, business_date),
            closer_recorded=await _recorded_by(session, business_unit_id, business_date, principal.user_id),
            unclosed_earlier_dates=await _unclosed_earlier(session, business_unit_id, business_date),
        )

    async def close(
        self, uow: UnitOfWork, principal: Principal, data: DayCloseInput, *, idempotency_key: str
    ) -> DayCloseView:
        """Key (400) → permission (403) → unit (409) → step-up (401) → note (400) → date (409) → the lock
        alone → replay → closed (409) → orders (409) → difference without a note (400)."""
        action = "kopi.day.close"
        check_idempotency_key(idempotency_key)
        session = uow.session
        unit = data.business_unit_id
        day = data.business_date
        await self._authorizer.units_for(principal, Permission.KOPI_DAYCLOSE_MANAGE, unit, action=action)
        await require_kopi_unit(session, unit)
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()
        note = clean_note(data.note)
        fingerprint = payload_hash(
            {
                "business_unit_id": str(unit),
                "business_date": day.isoformat(),
                "counted": data.counted.as_text(),
                "note": note,
            }
        )
        if day > await current_business_date(session, unit, self._clock):
            raise _not_started()
        # Alone on the date: the writers that hold it shared have committed, and none joins it after this.
        await session.execute(_LOCK_ALONE, {"unit": unit, "day": day})
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return close_view(replay)
        if (await session.execute(_IS_CLOSED, {"unit": unit, "day": day})).scalar_one():
            raise Conflict("This business day is closed already.", code="DAY_ALREADY_CLOSED")
        open_orders = await _open_orders(session, unit, day)
        if open_orders:
            raise _orders_waiting(
                "OPEN_ORDERS", "Finish or cancel the confirmed orders of the day first.", open_orders
            )
        unpaid = await _unpaid_direct(session, unit, day)
        if unpaid:
            raise _orders_waiting(
                "UNPAID_DIRECT_ORDERS",
                "Finished counter orders of the day are unpaid: take the payment or mark them pay-later.",
                unpaid,
            )
        expected = (await day_parts(session, unit, day)).expected()
        differences = _difference(expected, data.counted)
        if differences.any_nonzero() and note is None:
            raise ValidationFailed("Explain the difference in a note.", code="NOTE_REQUIRED")
        recorder = await _recorded_by(session, unit, day, principal.user_id)
        now = self._clock.now()
        row = KopiDayClose(
            id=uuid.uuid4(),
            business_unit_id=unit,
            business_date=day,
            expected_cash=expected.cash,
            expected_qris=expected.qris,
            expected_transfer=expected.transfer,
            counted_cash=data.counted.cash,
            counted_qris=data.counted.qris,
            counted_transfer=data.counted.transfer,
            currency_code="IDR",
            note=note,
            closed_by=principal.user_id,
            closed_at=now,
            # When the session last proved MFA: within the step-up window (checked above).
            step_up_at=principal.session.auth_time,
            closed_by_recorder=recorder,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
        )
        try:
            async with session.begin_nested():
                session.add(row)
                await session.flush()
        except IntegrityError:
            # The same key used by the same person for another date meanwhile; the date itself is held above.
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is not None:
                return close_view(replay)
            raise
        uow.record(
            event(
                principal,
                action="kopi.day.closed",
                resource_type=RESOURCE_TYPE,
                resource_id=row.id,
                business_unit_id=unit,
                metadata={
                    "business_date": day.isoformat(),
                    "expected": expected.as_text(),
                    "counted": data.counted.as_text(),
                    "difference": differences.as_text(),
                    "closed_by_recorder": recorder,
                },
            )
        )
        return close_view(row)

    async def list(
        self, uow: UnitOfWork, principal: Principal, *, business_unit_id: uuid.UUID, start: date, end: date
    ) -> tuple[DayCloseView, ...]:
        """The closes of the unit from ``start`` to ``end`` (at most 366 days), newest first."""
        await self._authorizer.units_for(
            principal, Permission.KOPI_DAYCLOSE_MANAGE, business_unit_id, action="kopi.day.list"
        )
        check_period(start, end)
        rows = (
            await uow.session.execute(
                select(KopiDayClose)
                .where(
                    KopiDayClose.business_unit_id == business_unit_id,
                    KopiDayClose.business_date >= start,
                    KopiDayClose.business_date <= end,
                )
                .order_by(KopiDayClose.business_date.desc())
            )
        ).scalars()
        return tuple(close_view(row) for row in rows)

    @staticmethod
    async def _replay(
        session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> KopiDayClose | None:
        existing = (
            await session.execute(
                select(KopiDayClose).where(
                    KopiDayClose.closed_by == principal.user_id,
                    KopiDayClose.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            return None
        if existing.request_fingerprint != fingerprint:
            raise key_reused()
        return existing


__all__ = [
    "DENIED_ACTION",
    "EARLIER_DATES_LIMIT",
    "RESOURCE_TYPE",
    "Amounts",
    "DayCloseInput",
    "DayClosePreview",
    "DayCloseService",
    "DayCloseView",
    "OrderRef",
    "Parts",
    "UnpaidOrder",
    "close_view",
    "day_closed",
    "ensure_open",
]
