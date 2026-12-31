"""Rupiah that came in and went out in a month (docs/phase-9/DESIGN.md section 3): the only figures that are
added up over the units, because they all say the same thing. Royalties are not among them, as nobody records
the day that money arrives; how much was left out stands beside the sum."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.business_units.service import BusinessUnitView
from app.domains.finance.figures import Amounts, Figure, Span, add_up
from app.domains.finance.lines import CASH_FLOW, COSTS_PAID
from app.domains.finance.scope import Scope
from app.domains.finance.statement import CurrencyAmounts, company_figure, figures_of, royalties
from app.domains.identity.principal import Principal
from app.domains.stock.units import STOCK_UNIT_CODE


@dataclass(frozen=True)
class Flow:
    money_in: Amounts
    money_out: Amounts  # below zero
    net: Amounts


@dataclass(frozen=True)
class UnitFlow:
    unit: BusinessUnitView
    lines: list[Figure]
    flow: Flow


@dataclass(frozen=True)
class CashFlow:
    month: date
    running: bool
    units: list[UnitFlow]
    company: Figure | None  # costs of the whole company that were paid; None for who does not see them
    total: Flow
    royalties_left_out: list[CurrencyAmounts]
    every_unit: bool


def flow_of(figures: Sequence[Figure]) -> Flow:
    return Flow(
        money_in=add_up([figure for figure in figures if figure.line.money_in]),
        money_out=add_up([figure for figure in figures if not figure.line.money_in]),
        net=add_up(figures),
    )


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
    shown, left_out = [], []
    for unit in units.values():
        lines = await figures_of(session, principal, CASH_FLOW[unit.code], unit.id, span)
        shown.append(UnitFlow(unit=unit, lines=lines, flow=flow_of(lines)))
        if unit.code == STOCK_UNIT_CODE:
            left_out = await royalties(session, unit.id, span, rupiah=True)
    company = await company_figure(session, COSTS_PAID, span) if scope.company else None
    everything = [figure for unit_flow in shown for figure in unit_flow.lines]
    return CashFlow(
        month=span.month,
        running=running,
        units=shown,
        company=company,
        total=flow_of(everything if company is None else [*everything, company]),
        royalties_left_out=left_out,
        every_unit=every_unit,
    )
