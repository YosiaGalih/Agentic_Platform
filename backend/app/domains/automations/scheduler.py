"""One round of the scheduler over every automation (docs/phase-6/DESIGN.md section 5.4).

Each step holds the automation in a transaction of its own: an advisory lock keeps a second scheduler away
(it leaves the automation alone and comes back in its next round), the row lock keeps people's commands apart
from it. One automation that breaks does not stop the others; what it could not do is tried again. The
scheduler makes drafts and notices, with a database role that can do nothing else, and calls no model.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from app.core.clock import Clock
from app.core.config import SchedulerSettings
from app.core.logging import get_logger
from app.domains.agents import budget
from app.domains.agents.notifications import NotificationKind
from app.domains.audit.service import AuditWriter
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.automations import firing, notices, settle
from app.domains.automations.registry import AUTOMATIONS, CARRIER_UNIT_CODE, AutomationSpec
from app.domains.automations.schedule import Period
from app.domains.automations.turn import Turn
from app.infrastructure.db import Database, RlsContext
from app.infrastructure.models import Automation, BusinessUnit, SchedulerHeartbeat, SystemNotice

log = get_logger("kbt.scheduler")

SCHEDULER_VERSION = "0.1.0"
BUDGET_WARNING_PERCENT = 80
# A lost connection, one that cannot be opened (asyncpg raises the plain OSError), and none free in the pool.
DATABASE_AWAY = (OperationalError, InterfaceError, PoolTimeout, OSError)


@dataclass(frozen=True)
class SchedulerContext:
    database: Database
    audit: AuditWriter
    clock: Clock
    settings: SchedulerSettings
    scheduler_id: str


@dataclass
class TickReport:
    fired: int = 0
    failed: int = 0  # periods
    errors: int = 0  # steps that broke and are tried again


class Scheduler:
    def __init__(self, ctx: SchedulerContext) -> None:
        self.ctx = ctx
        self._started_at = ctx.clock.now()

    async def tick(self) -> TickReport:
        report = TickReport()
        units = await self._units()
        for spec in AUTOMATIONS.values():
            try:
                await self._round(spec, units, report)
            except Exception as exc:
                report.errors += 1
                log.exception("automation_round_failed", automation=spec.key, error=type(exc).__name__)
        try:
            await self._warn_of_budget(units)
        except Exception as exc:
            report.errors += 1
            log.exception("budget_warning_failed", error=type(exc).__name__)
        await self.heartbeat()
        return report

    # ------------------------------------------------------------------ one automation
    async def _round(self, spec: AutomationSpec, units: Mapping[str, uuid.UUID], report: TickReport) -> None:
        periods: list[Period] = []
        async with self._turn(spec, units) as turn:  # what must be known before anything new fires
            if turn is None:
                return
            report.failed += await settle.settle_runs(turn)
            await settle.check_quality(turn)
            periods = await firing.open_periods(turn)
        for period in periods:
            await self._fire(spec, units, period, report)
        async with self._turn(spec, units) as turn:
            if turn is not None:
                await firing.close_windows(turn)
                await settle.close_tasks(turn)

    async def _fire(
        self, spec: AutomationSpec, units: Mapping[str, uuid.UUID], period: Period, report: TickReport
    ) -> None:
        try:
            async with self._turn(spec, units) as turn:
                fired = turn is not None and await firing.fire(turn, period)
            report.fired += fired
        except DATABASE_AWAY:  # not this period's failure: it is tried again
            raise
        except Exception as exc:
            log.exception(
                "automation_firing_failed",
                automation=spec.key,
                period=period.key,
                error=type(exc).__name__,
            )
            async with self._turn(spec, units) as turn:
                if turn is not None:
                    await firing.fail(turn, period)
                    await settle.check_quality(turn)
            report.failed += 1

    @asynccontextmanager
    async def _turn(self, spec: AutomationSpec, units: Mapping[str, uuid.UUID]) -> AsyncIterator[Turn | None]:
        """The automation, locked, in one transaction that commits when the block ends well. None while
        another scheduler holds it, and for one nobody ever switched on."""
        unit_id = units.get(spec.unit_code)
        if unit_id is None:
            raise LookupError(f"there is no business unit {spec.unit_code}")
        async with self.ctx.database.session(self._all_units(units)) as session:
            lock = func.pg_try_advisory_xact_lock(func.hashtextextended(f"kbt.automation.{spec.key}", 0))
            if not (await session.execute(select(lock))).scalar_one():
                yield None
                return
            row = (
                await session.execute(select(Automation).where(Automation.key == spec.key).with_for_update())
            ).scalar_one_or_none()
            if row is None:
                yield None
                return
            uow = UnitOfWork(session, self.ctx.audit)
            yield Turn(uow, spec, row, unit_id, self.ctx.settings, self.ctx.clock.now())
            await session.flush()
            await uow.commit()

    # ------------------------------------------------------------------ the whole workspace
    async def _units(self) -> dict[str, uuid.UUID]:
        """Every unit, active or not: what belongs to one stays with it when it is switched off."""
        async with self.ctx.database.session() as session:
            rows = await session.execute(select(BusinessUnit.code, BusinessUnit.id))
            return {row.code: row.id for row in rows}

    @staticmethod
    def _all_units(units: Mapping[str, uuid.UUID]) -> RlsContext:
        return RlsContext(user_id=None, business_unit_ids=frozenset(units.values()))

    async def _warn_of_budget(self, units: Mapping[str, uuid.UUID]) -> None:
        """Tell every Owner once a day that the day's AI budget is nearly spent, whoever spent it."""
        settings, now = self.ctx.settings, self.ctx.clock.now()
        offset, limit = settings.agent_budget_utc_offset_minutes, settings.agent_daily_budget_usd
        async with self.ctx.database.session(self._all_units(units)) as session:
            spent = await budget.day_spend(session, now=now, offset_minutes=offset)
            if spent * 100 < limit * BUDGET_WARNING_PERCENT:
                return
            first = await session.execute(
                insert(SystemNotice)
                .values(
                    kind=NotificationKind.BUDGET_WARNING.value,
                    day=(now + timedelta(minutes=offset)).date(),
                    created_at=now,
                )
                .on_conflict_do_nothing()
                .returning(SystemNotice.kind)
            )
            if first.first() is None:
                return
            await notices.tell(
                session,
                notices.budget_nearly_spent(spent, limit, BUDGET_WARNING_PERCENT),
                await notices.owners(session),
                unit_id=units[CARRIER_UNIT_CODE],
                now=now,
            )
            await session.commit()

    async def heartbeat(self) -> datetime:
        now = self.ctx.clock.now()
        beat = {"version": SCHEDULER_VERSION, "started_at": self._started_at, "last_seen_at": now}
        async with self.ctx.database.session() as session:
            await session.execute(
                insert(SchedulerHeartbeat)
                .values(scheduler_id=self.ctx.scheduler_id, **beat)
                .on_conflict_do_update(index_elements=[SchedulerHeartbeat.scheduler_id], set_=beat)
            )
            await session.commit()
        return now
