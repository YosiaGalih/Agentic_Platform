"""Costs and results (docs/phase-9/DESIGN.md section 5). ``unit`` is None for what belongs to no unit; the
scheduler, which counts these too, is granted no payee and no note (migration 0015)."""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.finance.figures import Span, add_up, sums
from app.domains.finance.lines import STATEMENT
from app.domains.finance.months import month_of
from app.domains.insights.rules import BillFact, FinanceMonthFact, WaitingCostFact

# A cost that was taken back is no bill any more, although it still counts together with its opposite.
_BILLS = text(
    """
    SELECT e.id, e.kind, e.amount, e.due_on
    FROM app.expenses e
    WHERE e.business_unit_id IS NOT DISTINCT FROM CAST(:unit AS uuid)
      AND e.status = 'BOOKED' AND e.paid_on IS NULL AND e.due_on IS NOT NULL AND e.reverses_id IS NULL
      AND NOT EXISTS (SELECT 1 FROM app.expenses back WHERE back.reverses_id = e.id)
    ORDER BY e.due_on, e.id
    """
)
_WAITING = text(
    """
    SELECT e.id, e.kind, e.amount, CAST(timezone('Asia/Jakarta', e.recorded_at) AS date) AS recorded_on
    FROM app.expenses e
    WHERE e.business_unit_id IS NOT DISTINCT FROM CAST(:unit AS uuid) AND e.status = 'WAITING'
    ORDER BY e.recorded_at, e.id
    """
)
_RECORDED = text(
    """
    SELECT count(*) FILTER (WHERE e.spent_on >= :start) AS in_month, count(*) AS so_far
    FROM app.expenses e
    WHERE e.business_unit_id = :unit AND e.spent_on <= :end AND e.status IN ('BOOKED', 'WAITING')
      AND e.reverses_id IS NULL
      AND NOT EXISTS (SELECT 1 FROM app.expenses back WHERE back.reverses_id = e.id)
    """
)


async def unpaid_bills(session: AsyncSession, unit: uuid.UUID | None, today: date) -> list[BillFact]:
    rows = await session.execute(_BILLS, {"unit": unit})
    return [BillFact(unit, row.id, row.kind, row.amount, row.due_on, today) for row in rows]


async def waiting_costs(session: AsyncSession, unit: uuid.UUID | None, today: date) -> list[WaitingCostFact]:
    rows = await session.execute(_WAITING, {"unit": unit})
    return [WaitingCostFact(unit, row.id, row.kind, row.amount, row.recorded_on, today) for row in rows]


async def last_month(
    session: AsyncSession, unit: uuid.UUID, unit_code: str, today: date
) -> list[FinanceMonthFact]:
    """The month before ``today``'s. Nothing for a unit that neither earned nor spent in it and never recorded
    a cost: it is not at work yet, and reminding it every month helps nobody."""
    span = Span(Span(month_of(today)).before)
    figures = await sums(session, STATEMENT[unit_code], unit, span)
    recorded = (
        await session.execute(_RECORDED, {"unit": unit, "start": span.month, "end": span.last_day})
    ).one()
    if not recorded.so_far and not any(figure.amount for figure in figures.values()):
        return []
    result = add_up(list(figures.values())).amount
    return [FinanceMonthFact(unit, span.month, result, costs=recorded.in_month > 0)]
