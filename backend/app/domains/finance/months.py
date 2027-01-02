"""Months of the company, and locking them (docs/phase-9/DESIGN.md section 4; plan, decision 6).

* A locked month takes no cost and no payment dated in it, from anybody: the services ask here first (409
  ``MONTH_LOCKED``, audited on its own), and ``app.guard_expense`` holds it for every role.
* The Owner locks a month with ``finance.periods.close`` and step-up, once it is over and nothing dated in it
  waits for a decision. Nobody opens it again: a mistake is taken back in the running month.
* Every writer takes the month's advisory lock shared, whoever locks it takes it alone, so nothing joins the
  month afterwards.
* The figures of the units (orders, invoices, royalties) follow their own rules; a lock here does not touch
  them."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, StepUpRequired
from app.core.logging import get_logger
from app.domains.assets.views import user_names
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.numbering import jakarta_today
from app.domains.finance.scope import holds_for_company
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.publishing.views import Person
from app.infrastructure.models import FinancePeriodLock

log = get_logger("kbt.finance.months")

RESOURCE_TYPE: Final = "finance_month"
SHOWN: Final = 24  # months, the running one first

_HOLD = text("SELECT pg_advisory_xact_lock_shared(app.finance_month_lock_key(:month))")
_ALONE = text("SELECT pg_advisory_xact_lock(app.finance_month_lock_key(:month))")
_LOCKED = text("SELECT app.finance_month_is_locked(:month)")
_WAITS = text("SELECT app.finance_month_waits(:month)")


def month_of(day: date) -> date:
    return day.replace(day=1)


def month_text(day: date) -> str:
    return f"{day:%Y-%m}"


def months_before(month: date, count: int) -> list[date]:
    """``count`` months, ``month`` first, then the ones before it."""
    found = [month]
    while len(found) < count:
        found.append(month_of(found[-1] - timedelta(days=1)))
    return found


async def is_locked(session: AsyncSession, day: date) -> bool:
    return bool((await session.execute(_LOCKED, {"month": month_of(day)})).scalar_one())


async def hold_open(session: AsyncSession, days: Iterable[date | None]) -> None:
    """Nobody locks the months of these days until this transaction ends. Always in the same order."""
    for month in sorted({month_of(day) for day in days if day is not None}):
        await session.execute(_HOLD, {"month": month})


def _month_locked(month: date) -> Conflict:
    return Conflict(
        "This month is locked. Record the correction in the running month.",
        code="MONTH_LOCKED",
        details={"month": [month_text(month)]},
    )


async def ensure_open(
    uow: UnitOfWork,
    principal: Principal,
    unit: uuid.UUID | None,
    days: Iterable[date | None],
    *,
    action: str,
) -> None:
    """Hold the months of ``days`` open, or refuse with 409 ``MONTH_LOCKED``, audited as
    ``finance.month.denied``."""
    wanted = [day for day in days if day is not None]
    await hold_open(uow.session, wanted)
    for month in sorted({month_of(day) for day in wanted}):
        if not await is_locked(uow.session, month):
            continue
        error = _month_locked(month)
        await uow.record_independent(
            AuditEvent(
                action="finance.month.denied",
                resource_type=RESOURCE_TYPE,
                resource_id=month_text(month),
                outcome=Outcome.DENIED,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                business_unit_id=unit,
                reason_code=error.code,
                metadata={"attempted_action": action, "month": month_text(month)},
            )
        )
        log.info("finance_month_locked_refused", action=action)
        raise error


@dataclass(frozen=True)
class MonthView:
    month: date
    over: bool
    waits: bool | None  # a cost dated in it waits for a decision; null for who sees only some of the units
    locked_by: Person | None
    locked_at: datetime | None


class MonthService:
    def __init__(
        self, *, authorizer: Authorizer, clock: Clock, has_fresh_mfa: Callable[[Principal], bool]
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._has_fresh_mfa = has_fresh_mfa

    async def list(self, uow: UnitOfWork, principal: Principal) -> Sequence[MonthView]:
        """The running month and the ones before it. Whether a cost of any unit waits is for company roles."""
        await self._authorizer.units_for(
            principal, Permission.FINANCE_READ, None, action="finance.month.list"
        )
        session = uow.session
        sees_all = holds_for_company(principal, Permission.FINANCE_READ)
        running = month_of(jakarta_today(self._clock))
        months = months_before(running, SHOWN)
        locks = {
            lock.month: lock
            for lock in await session.scalars(
                select(FinancePeriodLock).where(FinancePeriodLock.month.in_(months))
            )
        }
        names = await user_names(session, {lock.locked_by for lock in locks.values()})
        return [
            await self._view(session, month, running, locks.get(month), names, sees_all=sees_all)
            for month in months
        ]

    async def lock(self, uow: UnitOfWork, principal: Principal, month: date) -> MonthView:
        """Permission (403) → over (409) → step-up (401) → not locked, nothing waits (409)."""
        action = "finance.month.lock"
        await self._authorizer.require_global(principal, Permission.FINANCE_PERIODS_CLOSE, action=action)
        running = month_of(jakarta_today(self._clock))
        if month >= running:
            raise Conflict("Only a month that is over is locked.", code="MONTH_NOT_OVER")
        if not self._has_fresh_mfa(principal):
            log.info("step_up_required", action=action)
            raise StepUpRequired()
        session = uow.session
        await session.execute(_ALONE, {"month": month})
        taken = Conflict("This month is locked already.", code="MONTH_ALREADY_LOCKED")
        if await is_locked(session, month):
            raise taken
        if (await session.execute(_WAITS, {"month": month})).scalar_one():
            raise Conflict("A cost of this month still waits for a decision.", code="MONTH_WAITS")
        lock = FinancePeriodLock(
            month=month,
            locked_by=principal.user_id,
            locked_at=self._clock.now(),
            step_up_at=principal.session.auth_time,
        )
        try:
            async with session.begin_nested():
                session.add(lock)
                await session.flush()
        except IntegrityError:
            raise taken from None
        uow.record(
            AuditEvent(
                action="finance.month.locked",
                resource_type=RESOURCE_TYPE,
                resource_id=month_text(month),
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                metadata={"month": month_text(month), "step_up": True},
            )
        )
        names = await user_names(session, {lock.locked_by})
        return await self._view(session, month, running, lock, names, sees_all=True)

    @staticmethod
    async def _view(
        session: AsyncSession,
        month: date,
        running: date,
        lock: FinancePeriodLock | None,
        names: dict[uuid.UUID, str],
        *,
        sees_all: bool,
    ) -> MonthView:
        waits = None
        if sees_all:
            waits = lock is None and bool((await session.execute(_WAITS, {"month": month})).scalar_one())
        return MonthView(
            month=month,
            over=month < running,
            waits=waits,
            locked_by=None if lock is None else Person(lock.locked_by, names.get(lock.locked_by, "")),
            locked_at=None if lock is None else lock.locked_at,
        )
