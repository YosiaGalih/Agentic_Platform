"""AI spend control (ADR-011): every model call is reserved in the usage ledger *before* it is made.

The reservation is the worst case for the call. Workspace-wide reservations serialise on an advisory
lock, so two workers can never both pass the daily-budget check with the last dollar. The ledger is
then settled with the provider-reported usage (per attempt when a refusal fallback ran).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.agents.pricing import TokenUsage, cost_of, price_for
from app.domains.agents.providers.base import PlanResponse

BUDGET_LOCK_KEY = 0x6B62_7442_7564_6774  # "kbtBudgt"


class LedgerStatus:
    RESERVED = "RESERVED"
    SETTLED = "SETTLED"
    RELEASED = "RELEASED"


class BudgetExceeded(Exception):
    def __init__(self, scope: str) -> None:
        # "daily", "run" or "automation"; "eval" or "eval_daily"; "video" or "video_daily"
        self.scope = scope
        super().__init__(scope)


@dataclass(frozen=True)
class Reservation:
    ledger_id: uuid.UUID
    amount: Decimal


def budget_day(now: datetime, offset_minutes: int) -> tuple[datetime, datetime]:
    """The budget day containing ``now`` in the configured fixed offset (UTC+7 / WIB by default)."""
    shift = timedelta(minutes=offset_minutes)
    local = now + shift
    start = local.replace(hour=0, minute=0, second=0, microsecond=0) - shift
    return start, start + timedelta(days=1)


async def day_spend(session: AsyncSession, *, now: datetime, offset_minutes: int) -> Decimal:
    """Workspace-wide spend of the current budget day (reservations count at their reserved amount)."""
    start, end = budget_day(now, offset_minutes)
    value = (
        await session.execute(
            text("SELECT app.model_usage_total(:start, :end)"), {"start": start, "end": end}
        )
    ).scalar_one()
    return Decimal(value)


async def eval_day_spend(session: AsyncSession, *, now: datetime, offset_minutes: int) -> Decimal:
    """What every evaluation together spent in the current budget day (``day_spend`` leaves it out)."""
    start, end = budget_day(now, offset_minutes)
    value = (
        await session.execute(text("SELECT app.eval_usage_total(:start, :end)"), {"start": start, "end": end})
    ).scalar_one()
    return Decimal(value)


async def automation_day_spend(
    session: AsyncSession, automation_key: str, *, now: datetime, offset_minutes: int
) -> Decimal:
    """What the runs of one automation spent in the current budget day, reservations at their full amount."""
    start, end = budget_day(now, offset_minutes)
    value = (
        await session.execute(
            text(
                "SELECT COALESCE(SUM(CASE WHEN usage.status = 'RESERVED' THEN usage.reserved_usd "
                "ELSE usage.cost_usd END), 0) FROM app.model_usage_ledger usage "
                "JOIN app.agent_runs run ON run.id = usage.run_id "
                "JOIN app.automation_firings firing ON firing.id = run.automation_firing_id "
                "WHERE firing.automation_key = :key "
                "AND usage.created_at >= :start AND usage.created_at < :end"
            ),
            {"key": automation_key, "start": start, "end": end},
        )
    ).scalar_one()
    return Decimal(value)


async def video_day_spend(session: AsyncSession, *, now: datetime, offset_minutes: int) -> Decimal:
    """What every automatic video together spent in the current budget day, running calls at their full amount
    (``day_spend`` leaves it out)."""
    start, end = budget_day(now, offset_minutes)
    value = (
        await session.execute(
            text("SELECT spent + held FROM app.video_usage_total(:start, :end)"), {"start": start, "end": end}
        )
    ).scalar_one()
    return Decimal(value)


@dataclass(frozen=True)
class MonthSpend:
    """Three budgets that never mix, so nothing adds them up."""

    runs: Decimal
    evaluations: Decimal
    videos: Decimal


async def month_spend(session: AsyncSession, month: date, *, offset_minutes: int) -> MonthSpend:
    """What a calendar month of the budget's fixed offset cost."""
    following = date(month.year + month.month // 12, month.month % 12 + 1, 1)
    zone = timezone(timedelta(minutes=offset_minutes))
    span = {
        "start": datetime.combine(month.replace(day=1), time(), zone),
        "end": datetime.combine(following, time(), zone),
    }
    row = (
        await session.execute(
            text(
                "SELECT app.model_usage_total(:start, :end), app.eval_usage_total(:start, :end), "
                "(SELECT spent + held FROM app.video_usage_total(:start, :end))"
            ),
            span,
        )
    ).one()
    return MonthSpend(runs=Decimal(row[0]), evaluations=Decimal(row[1]), videos=Decimal(row[2]))


async def run_spend(session: AsyncSession, run_id: uuid.UUID) -> Decimal:
    value = (
        await session.execute(
            text(
                "SELECT COALESCE(SUM(CASE WHEN status = 'RESERVED' THEN reserved_usd ELSE cost_usd END), 0) "
                "FROM app.model_usage_ledger WHERE run_id = :run_id"
            ),
            {"run_id": run_id},
        )
    ).scalar_one()
    return Decimal(value)


async def model_calls(session: AsyncSession, run_id: uuid.UUID) -> int:
    """Model calls attempted for a run, crashed ones included (each was reserved first)."""
    value = (
        await session.execute(
            text("SELECT count(*) FROM app.model_usage_ledger WHERE run_id = :run_id"), {"run_id": run_id}
        )
    ).scalar_one()
    return int(value)


async def reserve(
    session: AsyncSession,
    *,
    run_id: uuid.UUID,
    business_unit_id: uuid.UUID,
    agent_key: str,
    requested_by: uuid.UUID,
    model_alias: str,
    model_id: str,
    amount: Decimal,
    now: datetime,
    daily_budget: Decimal,
    run_budget: Decimal,
    offset_minutes: int,
    automation: tuple[str, Decimal] | None = None,
) -> Reservation:
    """``automation``: the key and daily limit of the automation the run belongs to, checked together with the
    others, so two runs cannot both pass with its last cent."""
    await lock(session)
    if await day_spend(session, now=now, offset_minutes=offset_minutes) + amount > daily_budget:
        raise BudgetExceeded("daily")
    if await run_spend(session, run_id) + amount > run_budget:
        raise BudgetExceeded("run")
    if automation is not None:
        key, cap = automation
        spent = await automation_day_spend(session, key, now=now, offset_minutes=offset_minutes)
        if spent + amount > cap:
            raise BudgetExceeded("automation")
    return await book(
        session,
        run_id=run_id,
        business_unit_id=business_unit_id,
        agent_key=agent_key,
        requested_by=requested_by,
        model_alias=model_alias,
        model_id=model_id,
        amount=amount,
        now=now,
    )


async def lock(session: AsyncSession) -> None:
    """Until the transaction ends nobody else reserves, or starts an evaluation."""
    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": BUDGET_LOCK_KEY})


async def eval_spend(session: AsyncSession, eval_run_id: uuid.UUID) -> Decimal:
    value = (
        await session.execute(text("SELECT app.eval_run_usage(:eval_run_id)"), {"eval_run_id": eval_run_id})
    ).scalar_one()
    return Decimal(value)


async def reserve_eval(
    session: AsyncSession,
    *,
    eval_run_id: uuid.UUID,
    business_unit_id: uuid.UUID,
    agent_key: str,
    requested_by: uuid.UUID,
    model_alias: str,
    model_id: str,
    amount: Decimal,
    now: datetime,
    cap: Decimal,
    daily_cap: Decimal,
    offset_minutes: int,
) -> Reservation:
    """Reserve one call of an evaluation: within its own limit and within the day's limit of all evaluations.
    ``business_unit_id`` is the unit the case plays in; the ledger needs one. A call that costs nothing (the
    simulator) exceeds no limit, whatever real evaluations spent before."""
    await lock(session)
    if amount > 0:
        if await eval_spend(session, eval_run_id) + amount > cap:
            raise BudgetExceeded("eval")
        if await eval_day_spend(session, now=now, offset_minutes=offset_minutes) + amount > daily_cap:
            raise BudgetExceeded("eval_daily")
    return await book(
        session,
        eval_run_id=eval_run_id,
        business_unit_id=business_unit_id,
        agent_key=agent_key,
        requested_by=requested_by,
        model_alias=model_alias,
        model_id=model_id,
        amount=amount,
        now=now,
    )


async def book(
    session: AsyncSession,
    *,
    run_id: uuid.UUID | None = None,
    eval_run_id: uuid.UUID | None = None,
    video_version_id: uuid.UUID | None = None,
    business_unit_id: uuid.UUID,
    agent_key: str,
    requested_by: uuid.UUID,
    model_alias: str,
    model_id: str,
    amount: Decimal,
    now: datetime,
) -> Reservation:
    """Write a reservation for one run, evaluation or video version. The caller holds the lock and has checked
    the limits."""
    ledger_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO app.model_usage_ledger (id, business_unit_id, run_id, eval_run_id, "
            "video_version_id, agent_key, requested_by, model_alias, model_id, status, reserved_usd, "
            "created_at) VALUES (:id, :unit, :run_id, :eval_run_id, :video_version_id, :agent_key, "
            ":requested_by, :alias, :model_id, 'RESERVED', :amount, :now)"
        ),
        {
            "id": ledger_id,
            "unit": business_unit_id,
            "run_id": run_id,
            "eval_run_id": eval_run_id,
            "video_version_id": video_version_id,
            "agent_key": agent_key,
            "requested_by": requested_by,
            "alias": model_alias,
            "model_id": model_id,
            "amount": amount,
            "now": now,
        },
    )
    return Reservation(ledger_id=ledger_id, amount=amount)


def billed_usage(response: PlanResponse) -> tuple[Decimal, TokenUsage]:
    """Cost and tokens of a response. Per-attempt usage, when reported, is the source of truth (a refusal
    fallback bills each attempt at its own model's rates); unknown models are priced at the ceiling."""
    if response.attempts:
        total = Decimal(0)
        usage = TokenUsage()
        for model_id, attempt in response.attempts:
            total += cost_of(attempt, price_for(model_id))
            usage = usage + attempt
        return total, usage
    return cost_of(response.usage, price_for(response.model_id)), response.usage


async def settle(
    session: AsyncSession,
    reservation: Reservation,
    *,
    cost: Decimal,
    usage: TokenUsage,
    model_id: str | None,
    request_id: str | None,
    stop_reason: str | None,
    outcome: str,
    now: datetime,
) -> bool:
    """Settle a reservation with the billed usage. False when it was no longer RESERVED (the sweeper settled
    it as abandoned first): the caller must then not count the cost again."""
    result = await session.execute(
        text(
            "UPDATE app.model_usage_ledger SET status = 'SETTLED', cost_usd = :cost, "
            "model_id = COALESCE(:model_id, model_id), input_tokens = :input, output_tokens = :output, "
            "cache_read_tokens = :cache_read, cache_write_tokens = :cache_write, "
            "provider_request_id = :request_id, stop_reason = :stop_reason, outcome = :outcome, "
            "settled_at = :now WHERE id = :id AND status = 'RESERVED'"
        ),
        {
            "id": reservation.ledger_id,
            "cost": cost,
            "model_id": model_id[:100] if model_id else None,
            "input": usage.input_tokens,
            "output": usage.output_tokens,
            "cache_read": usage.cache_read_tokens,
            "cache_write": usage.cache_write_tokens,
            "request_id": request_id[:120] if request_id else None,
            "stop_reason": stop_reason[:40] if stop_reason else None,
            "outcome": outcome[:40],
            "now": now,
        },
    )
    return int(getattr(result, "rowcount", 0) or 0) == 1


async def close_failed_call(
    session: AsyncSession,
    reservation: Reservation,
    *,
    billable: bool,
    request_id: str | None,
    outcome: str,
    now: datetime,
) -> Decimal:
    """A call that returned no message. An HTTP error response is not billed (RELEASED at 0); a timeout
    or a dropped connection may have been billed, so it is settled at the reserved amount. Returns the cost
    this call added: 0 when the reservation was already closed (by the sweeper)."""
    cost = reservation.amount if billable else Decimal(0)
    result = await session.execute(
        text(
            "UPDATE app.model_usage_ledger SET status = :status, cost_usd = :cost, "
            "provider_request_id = :request_id, outcome = :outcome, settled_at = :now "
            "WHERE id = :id AND status = 'RESERVED'"
        ),
        {
            "id": reservation.ledger_id,
            "status": LedgerStatus.SETTLED if billable else LedgerStatus.RELEASED,
            "cost": cost,
            "request_id": request_id[:120] if request_id else None,
            "outcome": outcome[:40],
            "now": now,
        },
    )
    return cost if int(getattr(result, "rowcount", 0) or 0) == 1 else Decimal(0)


async def runs_with_abandoned_reservations(session: AsyncSession, *, older_than: datetime) -> list[uuid.UUID]:
    rows = (
        await session.execute(
            text(
                "SELECT DISTINCT run_id FROM app.model_usage_ledger "
                "WHERE status = 'RESERVED' AND run_id IS NOT NULL AND created_at < :older_than LIMIT 100"
            ),
            {"older_than": older_than},
        )
    ).all()
    return [row.run_id for row in rows]


async def settle_abandoned(
    session: AsyncSession, run_id: uuid.UUID, *, older_than: datetime, now: datetime
) -> tuple[int, Decimal]:
    """Reservations whose worker died mid-call are settled at the reserved amount (fail safe).
    The caller holds the run lock. Returns how many reservations were settled and their total."""
    rows = (
        await session.execute(
            text(
                "UPDATE app.model_usage_ledger SET status = 'SETTLED', cost_usd = reserved_usd, "
                "outcome = 'abandoned', settled_at = :now "
                "WHERE run_id = :run_id AND status = 'RESERVED' AND created_at < :older_than "
                "RETURNING reserved_usd"
            ),
            {"now": now, "older_than": older_than, "run_id": run_id},
        )
    ).all()
    return len(rows), sum((Decimal(row.reserved_usd) for row in rows), Decimal(0))


async def settle_abandoned_evals(
    session: AsyncSession, *, older_than: datetime, now: datetime, eval_run_id: uuid.UUID | None = None
) -> int:
    """The same for evaluations (of one, or of all): how many reservations were settled. An evaluation has no
    total of its own to correct; its cost is read from the ledger."""
    rows = (
        await session.execute(
            text(
                "UPDATE app.model_usage_ledger SET status = 'SETTLED', cost_usd = reserved_usd, "
                "outcome = 'abandoned', settled_at = :now "
                "WHERE eval_run_id IS NOT NULL AND status = 'RESERVED' AND created_at < :older_than "
                "AND (CAST(:eval_run_id AS uuid) IS NULL OR eval_run_id = :eval_run_id) RETURNING id"
            ),
            {"now": now, "older_than": older_than, "eval_run_id": eval_run_id},
        )
    ).all()
    return len(rows)
