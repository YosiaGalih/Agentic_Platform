"""Rupiah that came in and went out in a month (docs/phase-9/DESIGN.md section 3): the only figures that are
added up over the units, because they all say the same thing. What left without being a cost (it waits for the
Owner, or was declined) and royalties, as nobody records the day that money arrives, are not among them; how
much was left out stands beside the sums."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.business_units.service import BusinessUnitView
from app.domains.finance.figures import Amounts, Figure, Span, add_up
from app.domains.finance.ledger import ExpenseStatus
from app.domains.finance.lines import CASH_FLOW, COSTS_PAID
from app.domains.finance.scope import Scope
from app.domains.finance.statement import Royalties, Waiting, company_figure, figures_of, royalties
from app.domains.identity.principal import Principal
from app.domains.stock.units import STOCK_UNIT_CODE
from app.infrastructure.models import Expense


@dataclass(frozen=True)
class Flow:
    money_in: Amounts
    money_out: Amounts  # below zero
    net: Amounts


@dataclass(frozen=True)
class PaidNotCounted:
    """Costs somebody says were paid in the month and that are no cost, or not yet."""

    waiting: Waiting
    declined: Waiting


@dataclass(frozen=True)
class UnitFlow:
    unit: BusinessUnitView
    lines: list[Figure]
    flow: Flow
    not_counted: PaidNotCounted


@dataclass(frozen=True)
class CompanyFlow:
    """Costs of the whole company that were paid."""

    figure: Figure
    not_counted: PaidNotCounted


@dataclass(frozen=True)
class CashFlow:
    month: date
    running: bool
    units: list[UnitFlow]
    company: CompanyFlow | None  # None for who does not see them
    total: Flow
    royalties_left_out: Royalties
    every_unit: bool


def flow_of(figures: Sequence[Figure]) -> Flow:
    return Flow(
        money_in=add_up([figure for figure in figures if figure.line.money_in]),
        money_out=add_up([figure for figure in figures if not figure.line.money_in]),
        net=add_up(figures),
    )


_NOTHING = PaidNotCounted(waiting=Waiting(Decimal(0), 0), declined=Waiting(Decimal(0), 0))


async def paid_not_counted(
    session: AsyncSession, scope: Scope, span: Span
) -> dict[uuid.UUID | None, PaidNotCounted]:
    """By unit; the company's own under ``None``. A withdrawn cost never was one."""

    def sums(status: ExpenseStatus, name: str) -> tuple[Any, Any]:
        mine = Expense.status == status.value
        return (
            func.coalesce(func.sum(Expense.amount).filter(mine), 0).label(name),
            func.count().filter(mine).label(f"{name}_count"),
        )

    rows = await session.execute(
        select(
            Expense.business_unit_id,
            *sums(ExpenseStatus.WAITING, "waiting"),
            *sums(ExpenseStatus.DECLINED, "declined"),
        )
        .where(scope.rows(Expense.business_unit_id), Expense.paid_on.between(span.month, span.last_day))
        .group_by(Expense.business_unit_id)
    )
    return {
        row.business_unit_id: PaidNotCounted(
            waiting=Waiting(Decimal(row.waiting), row.waiting_count),
            declined=Waiting(Decimal(row.declined), row.declined_count),
        )
        for row in rows
    }


async def cash_flow(
    session: AsyncSession,
    principal: Principal,
    scope: Scope,
    units: Mapping[uuid.UUID, BusinessUnitView],
    span: Span,
    *,
    running: bool,
    every_unit: bool,
) -> CashFlow:
    not_counted = await paid_not_counted(session, scope, span)
    shown, left_out = [], Royalties(amounts=[], without_net=[])
    for unit in units.values():
        lines = await figures_of(session, principal, CASH_FLOW[unit.code], unit.id, span)
        shown.append(
            UnitFlow(
                unit=unit,
                lines=lines,
                flow=flow_of(lines),
                not_counted=not_counted.get(unit.id, _NOTHING),
            )
        )
        if unit.code == STOCK_UNIT_CODE:
            left_out = await royalties(session, unit.id, span, rupiah=True)
    company = (
        CompanyFlow(await company_figure(session, COSTS_PAID, span), not_counted.get(None, _NOTHING))
        if scope.company
        else None
    )
    everything = [figure for unit_flow in shown for figure in unit_flow.lines]
    return CashFlow(
        month=span.month,
        running=running,
        units=shown,
        company=company,
        total=flow_of(everything if company is None else [*everything, company.figure]),
        royalties_left_out=left_out,
        every_unit=every_unit,
    )
