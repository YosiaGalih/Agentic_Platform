"""When a period fires, waits, or is lost, and what it makes (docs/phase-6/DESIGN.md section 5.4).

A period fires once: it has one row, unique in the database, written by whoever holds the automation. Until
the gates let it through it is ``WAITING``, with the reason; when its window closes it is ``SKIPPED``. A
window nobody was there for is ``MISSED``, and is not made up for.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, insert, select, update

from app.core.errors import Conflict
from app.domains.agents.canonical import canonical_json, sha256_hex
from app.domains.agents.engine import current_engine
from app.domains.agents.registry import ORCHESTRATOR
from app.domains.agents.run_creation import Requester, create_run
from app.domains.agents.runs import snapshot_of
from app.domains.agents.states import RunMode
from app.domains.audit.service import ActorType, Outcome
from app.domains.automations import notices
from app.domains.automations.gates import check_gates
from app.domains.automations.registry import (
    IDEAS_TASK_TEXT,
    IDEAS_TASK_TITLE,
    AfterDayClose,
    automation_block,
)
from app.domains.automations.schedule import Period, after_day_close, due_period, latest_period
from app.domains.automations.settle import count_failure
from app.domains.automations.states import FiringStatus, Reason
from app.domains.automations.turn import Turn, suspend
from app.domains.clients.numbering import JAKARTA
from app.domains.identity.policy import Permission
from app.domains.identity.sessions import active_actor
from app.domains.insights.service import active_units, recommendations
from app.domains.stock.drafts import stock_context
from app.infrastructure.models import AutomationFiring, BusinessUnit, KopiDayClose, Task

_WAITS_FOR = {  # what may change between the gates and the start of a run
    "AGENTS_PAUSED": Reason.AGENTS_PAUSED,
    "AGENT_DISABLED": Reason.AGENT_DISABLED,
    "BUDGET_EXHAUSTED": Reason.BUDGET_EXCEEDED,
}
_OPEN = (FiringStatus.WAITING.value, FiringStatus.RUNNING.value)


# ---------------------------------------------------------------------- the periods
async def open_periods(turn: Turn) -> list[Period]:
    """The periods whose window is open now, fired or not, in the order they are to fire."""
    since = turn.row.enabled_since
    if not turn.stage.live or since is None:
        return []
    if not isinstance(turn.spec.schedule, AfterDayClose):
        due = due_period(turn.spec, turn.now, enabled_since=since)
        return [due] if due is not None else []
    closes = await turn.session.execute(
        select(KopiDayClose.business_date, KopiDayClose.closed_at)
        .where(
            KopiDayClose.business_unit_id == turn.unit_id,
            KopiDayClose.closed_at >= since,
            KopiDayClose.closed_at > turn.now - turn.spec.schedule.window,
        )
        .order_by(KopiDayClose.business_date)
    )
    return [after_day_close(turn.spec, row.business_date, row.closed_at) for row in closes]


async def _missed(turn: Turn) -> list[str]:
    """The periods since it was switched on whose window closed without a trace, oldest first."""
    since = turn.row.enabled_since
    if not turn.stage.live or since is None:
        return []
    if isinstance(turn.spec.schedule, AfterDayClose):
        known = (
            select(AutomationFiring.id)
            .where(
                AutomationFiring.automation_key == turn.spec.key,
                AutomationFiring.period_key == func.to_char(KopiDayClose.business_date, "YYYY-MM-DD"),
            )
            .exists()
        )
        closes = await turn.session.execute(
            select(KopiDayClose.business_date)
            .where(
                KopiDayClose.business_unit_id == turn.unit_id,
                KopiDayClose.closed_at >= since,
                KopiDayClose.closed_at <= turn.now - turn.spec.schedule.window,
                ~known,
            )
            .order_by(KopiDayClose.business_date)
        )
        return [day.isoformat() for day in closes.scalars()]
    missed: list[str] = []
    period = latest_period(turn.spec, turn.now)
    while period is not None and period.scheduled_at >= since:
        if turn.now >= period.closes_at:
            if await _row_of(turn, period.key) is not None:
                break  # everything before it was looked at then
            missed.append(period.key)
        period = latest_period(turn.spec, period.scheduled_at - timedelta(microseconds=1))
    return missed[::-1]


async def _row_of(turn: Turn, period_key: str) -> tuple[uuid.UUID, str, str | None] | None:
    row = (
        await turn.session.execute(
            select(AutomationFiring.id, AutomationFiring.status, AutomationFiring.reason_code).where(
                AutomationFiring.automation_key == turn.spec.key, AutomationFiring.period_key == period_key
            )
        )
    ).one_or_none()
    return None if row is None else (row.id, row.status, row.reason_code)


# ---------------------------------------------------------------------- one period
@dataclass(frozen=True)
class Firing:
    """One open period in the hands of the scheduler that holds its automation."""

    turn: Turn
    period: Period
    id: uuid.UUID
    waited_for: str | None  # the reason it is WAITING for; it has no row while there is none

    async def write(self, status: FiringStatus, reason: Reason | None = None, **values: Any) -> None:
        turn = self.turn
        values |= {
            "stage": turn.row.stage,
            "status": status.value,
            "reason_code": reason.value if reason is not None else None,
            "finished_at": None if status.value in _OPEN else turn.now,
        }
        if self.waited_for is not None:
            await turn.session.execute(
                update(AutomationFiring)
                .where(AutomationFiring.id == self.id)
                .values(**values)
                .execution_options(synchronize_session=False)
            )
            return
        await turn.session.execute(
            insert(AutomationFiring).values(
                id=self.id,
                automation_key=turn.spec.key,
                business_unit_id=turn.unit_id,
                period_key=self.period.key,
                created_at=turn.now,
                **values,
            )
        )

    def audit(self, action: str, *, reason: Reason | None = None, **more: Any) -> None:
        self.turn.audit(
            action,
            reason=reason.value if reason is not None else None,
            outcome=Outcome.FAILED if action == "automation.failed" else Outcome.SUCCESS,
            period_key=self.period.key,
            firing_id=str(self.id),
            stage=self.turn.row.stage,
            **more,
        )


async def _take(turn: Turn, period: Period) -> Firing | None:
    """The period to fire; none if it fired before."""
    row = await _row_of(turn, period.key)
    if row is None:
        return Firing(turn, period, uuid.uuid4(), None)
    firing_id, status, reason = row
    return Firing(turn, period, firing_id, reason) if status == FiringStatus.WAITING.value else None


async def fire(turn: Turn, period: Period) -> bool:
    """Whether it fired. What cannot fire yet is noted once per reason."""
    firing = await _take(turn, period)
    if firing is None or not turn.stage.live:
        return False
    verdict = await check_gates(
        turn.session,
        turn.spec,
        turn.row,
        engine=await current_engine(turn.session, turn.now),
        settings=turn.settings,
        now=turn.now,
    )
    if verdict.outcome == "SUSPEND" and verdict.reason is not None:
        await firing.write(FiringStatus.SKIPPED, verdict.reason)
        firing.audit("automation.skipped", reason=verdict.reason)
        await suspend(turn, verdict.reason)
        return False
    waits_for = verdict.reason
    if verdict.outcome == "GO":
        try:
            async with turn.uow.savepoint():  # a run that may not start leaves neither task nor firing
                await CONTENT[turn.spec.key](firing)
        except Conflict as exc:
            waits_for = _WAITS_FOR.get(exc.code)
            if waits_for is None:
                raise
        else:
            firing.audit("automation.fired")
            return True
    if waits_for is not None and waits_for.value != firing.waited_for:
        await firing.write(FiringStatus.WAITING, waits_for)
    return False


async def fail(turn: Turn, period: Period) -> None:
    """The scheduler itself failed at this period."""
    firing = await _take(turn, period)
    if firing is None or not turn.stage.live:
        return
    await firing.write(FiringStatus.FAILED, Reason.INTERNAL_ERROR)
    firing.audit("automation.failed", reason=Reason.INTERNAL_ERROR)
    count_failure(turn)


async def close_windows(turn: Turn) -> None:
    """Give up on what waited too long or waits for an automation that was switched off, and note what nobody
    was there for."""
    open_keys = [period.key for period in await open_periods(turn)]
    waiting = await turn.session.execute(
        select(AutomationFiring.id, AutomationFiring.period_key, AutomationFiring.reason_code)
        .where(
            AutomationFiring.automation_key == turn.spec.key,
            AutomationFiring.status == FiringStatus.WAITING.value,
            AutomationFiring.period_key.not_in(open_keys),
        )
        .order_by(AutomationFiring.period_key)
    )
    for row in waiting.all():
        reason = row.reason_code if turn.stage.live else Reason.NOT_LIVE.value
        await turn.session.execute(
            update(AutomationFiring)
            .where(AutomationFiring.id == row.id)
            .values(status=FiringStatus.SKIPPED.value, reason_code=reason, finished_at=turn.now)
            .execution_options(synchronize_session=False)
        )
        turn.audit("automation.skipped", reason=reason, period_key=row.period_key, firing_id=str(row.id))
    for period_key in await _missed(turn):
        firing_id = uuid.uuid4()
        await turn.session.execute(
            insert(AutomationFiring).values(
                id=firing_id,
                automation_key=turn.spec.key,
                business_unit_id=turn.unit_id,
                period_key=period_key,
                stage=turn.row.stage,
                status=FiringStatus.MISSED.value,
                created_at=turn.now,
                finished_at=turn.now,
            )
        )
        turn.audit(
            "automation.skipped", reason="WINDOW_MISSED", period_key=period_key, firing_id=str(firing_id)
        )


# ---------------------------------------------------------------------- what each makes
async def _kopi_daily_summary(firing: Firing) -> None:
    turn = firing.turn
    await firing.write(FiringStatus.SUCCEEDED)
    turn.row.consecutive_failures = 0
    await _tell(firing, notices.day_closed(turn.stage, date.fromisoformat(firing.period.key)))


async def _morning_recommendations(firing: Firing) -> None:
    turn = firing.turn
    units = await active_units(turn.session)
    found = await recommendations(turn.session, units=units, now=turn.now)
    codes = {unit_id: code for code, unit_id in units.items()}
    counts = dict.fromkeys(units, 0)
    for item in found.items:
        counts[codes[item.business_unit_id]] += 1
    await firing.write(FiringStatus.SUCCEEDED, recommendation_count=len(found.items))
    turn.row.consecutive_failures = 0
    if found.items:
        truncated = [codes[unit_id] for unit_id in found.truncated_units]
        await _tell(firing, notices.morning(turn.stage, counts, truncated))


async def _stock_weekly_ideas(firing: Firing) -> None:
    """A task and a run on it for the Owner who switched the automation on. The task asks what the evaluation
    asked, so the model is shown its title without the trial's label."""
    turn, session = firing.turn, firing.turn.session
    if turn.row.activated_by is None or (actor := await active_actor(session, turn.row.activated_by)) is None:
        raise RuntimeError("the gates let an automation through that nobody answers for")
    unit = (await session.execute(select(BusinessUnit).where(BusinessUnit.id == turn.unit_id))).scalar_one()
    task_id = uuid.uuid4()
    await firing.write(FiringStatus.RUNNING, task_id=task_id)  # names its task before the task exists
    task = Task(
        id=task_id,
        business_unit_id=unit.id,
        title=IDEAS_TASK_TITLE,
        description=IDEAS_TASK_TEXT,
        task_type="GENERAL",
        status="QUEUED",
        priority=3,
        requested_by=actor.user_id,
        created_at=turn.now,
        updated_at=turn.now,
        version=1,
    )
    snapshot = snapshot_of(task, unit) | {"automation": automation_block(turn.spec)}
    task.title = notices.in_stage(turn.stage, task.title)
    session.add(task)
    await session.flush()
    turn.audit(
        "task.create",
        resource=("task", task.id),
        task_type=task.task_type,
        priority=task.priority,
        status=task.status,
    )
    snapshot |= await stock_context(
        session,
        task_id=task.id,
        business_unit_id=unit.id,
        can_edit=actor.can_in_business_unit(Permission.STOCK_EDIT, unit.id),
        can_read=actor.can_in_business_unit(Permission.STOCK_READ, unit.id),
        can_read_royalties=actor.can_in_business_unit(Permission.STOCK_ROYALTIES_READ, unit.id),
        today=turn.now.astimezone(JAKARTA).date(),
    )
    await create_run(
        turn.uow,
        task=task,
        requester=Requester(actor, session_id=None, mfa=True, actor_type=ActorType.SYSTEM),
        spec=ORCHESTRATOR,
        mode=RunMode.PLAN_AND_EXECUTE,
        idempotency_key=f"automation-{firing.id}",
        fingerprint=sha256_hex(canonical_json({"automation": turn.spec.key, "period": firing.period.key})),
        snapshot=snapshot,
        settings=turn.settings,
        now=turn.now,
        automation_firing_id=firing.id,
    )
    await session.flush()


async def _tell(firing: Firing, notice: notices.Notice) -> None:
    turn = firing.turn
    if turn.row.activated_by is None:
        raise RuntimeError("the gates let an automation through that nobody answers for")
    await notices.tell(
        turn.session,
        notice,
        await notices.audience(
            turn.session, turn.spec, turn.stage, activator=turn.row.activated_by, unit_id=turn.unit_id
        ),
        unit_id=turn.unit_id,
        now=turn.now,
    )


CONTENT: dict[str, Callable[[Firing], Awaitable[None]]] = {
    "kopi_daily_summary": _kopi_daily_summary,
    "stock_weekly_ideas": _stock_weekly_ideas,
    "morning_recommendations": _morning_recommendations,
}
