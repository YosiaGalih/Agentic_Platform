"""The result of each unit in a month (docs/phase-9/DESIGN.md section 3). There is no result of the company:
the shop counts a sale when it is ordered, client work when the money is there and stock when a statement is
posted, so a sum of the three would answer no question. What waits for a decision and whether any cost was
recorded at all stand beside each result, because without costs every result looks better than it is."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import and_, exists, func, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.domains.business_units.service import BusinessUnitView
from app.domains.finance.figures import Amounts, Figure, Span, add_up, sums
from app.domains.finance.ledger import ExpenseStatus
from app.domains.finance.lines import COSTS, STATEMENT, Line
from app.domains.finance.scope import Scope
from app.domains.identity.principal import Principal
from app.domains.stock.royalties.posting import ImportStatus, ParseStatus
from app.domains.stock.units import STOCK_UNIT_CODE
from app.infrastructure.models import Expense, RoyaltyImport, RoyaltyLine

RUPIAH = "IDR"


@dataclass(frozen=True)
class Waiting:
    amount: Decimal
    count: int


@dataclass(frozen=True)
class KindAmount:
    kind: str
    amount: Decimal


@dataclass(frozen=True)
class CurrencyAmounts:
    currency: str
    amount: Decimal
    previous: Decimal


@dataclass(frozen=True)
class CostFacts:
    """What the costs of a unit, or of the company, say about a month besides their sum."""

    kinds: list[KindAmount]
    waiting: Waiting
    recorded: bool  # at least one cost counts
    previous_recorded: bool


@dataclass(frozen=True)
class UnitStatement:
    unit: BusinessUnitView
    lines: list[Figure]
    result: Amounts
    costs: CostFacts
    other_currencies: list[CurrencyAmounts]  # stock video only


@dataclass(frozen=True)
class CompanyCosts:
    """Costs that belong to no unit. They are in no unit's result."""

    figure: Figure
    costs: CostFacts


@dataclass(frozen=True)
class Statement:
    month: date
    running: bool
    locked: bool
    units: list[UnitStatement]
    company: CompanyCosts | None  # None for who does not see them
    every_unit: bool


_NO_COSTS = CostFacts(kinds=[], waiting=Waiting(Decimal(0), 0), recorded=False, previous_recorded=False)


async def cost_facts(session: AsyncSession, scope: Scope, span: Span) -> dict[uuid.UUID | None, CostFacts]:
    """By unit; the company's own under ``None``."""
    booked = Expense.status == ExpenseStatus.BOOKED.value
    here = scope.rows(Expense.business_unit_id)
    current = Expense.spent_on.between(span.month, span.last_day)
    kinds: dict[uuid.UUID | None, list[KindAmount]] = {}
    for row in await session.execute(
        select(Expense.business_unit_id, Expense.kind, func.sum(Expense.amount).label("amount"))
        .where(here, booked, current)
        .group_by(Expense.business_unit_id, Expense.kind)
        .having(func.sum(Expense.amount) != 0)
        .order_by(Expense.kind)
    ):
        kinds.setdefault(row.business_unit_id, []).append(KindAmount(row.kind, row.amount))
    back = aliased(Expense)
    counts = and_(
        booked, Expense.reverses_id.is_(None), ~exists(select(back.id).where(back.reverses_id == Expense.id))
    )
    waits = and_(Expense.status == ExpenseStatus.WAITING.value, current)
    facts = (
        await session.execute(
            select(
                Expense.business_unit_id,
                func.count().filter(counts, current).label("recorded"),
                func.count().filter(counts, ~current).label("before"),
                func.count().filter(waits).label("waiting"),
                func.coalesce(func.sum(Expense.amount).filter(waits), 0).label("amount"),
            )
            .where(here, Expense.spent_on.between(span.before, span.last_day))
            .group_by(Expense.business_unit_id)
        )
    ).all()
    return {
        row.business_unit_id: CostFacts(
            kinds=kinds.get(row.business_unit_id, []),
            waiting=Waiting(amount=Decimal(row.amount), count=row.waiting),
            recorded=row.recorded > 0,
            previous_recorded=row.before > 0,
        )
        for row in facts
    }


async def royalties(
    session: AsyncSession, unit: uuid.UUID, span: Span, *, rupiah: bool
) -> list[CurrencyAmounts]:
    """Net royalties of posted statements for each currency, by the day in the statement."""
    current = RoyaltyLine.period_date >= span.month
    rows = await session.execute(
        select(
            RoyaltyLine.currency,
            func.coalesce(func.sum(RoyaltyLine.net_amount).filter(current), 0).label("amount"),
            func.coalesce(func.sum(RoyaltyLine.net_amount).filter(~current), 0).label("previous"),
        )
        .join(RoyaltyImport, RoyaltyImport.id == RoyaltyLine.import_id)
        .where(
            RoyaltyLine.business_unit_id == unit,
            RoyaltyLine.period_date.between(span.before, span.last_day),
            RoyaltyLine.parse_status == ParseStatus.OK.value,
            RoyaltyImport.status == ImportStatus.POSTED.value,
            true() if rupiah else RoyaltyLine.currency != RUPIAH,
        )
        .group_by(RoyaltyLine.currency)
        .order_by(RoyaltyLine.currency)
    )
    return [
        CurrencyAmounts(currency=row.currency, amount=Decimal(row.amount), previous=Decimal(row.previous))
        for row in rows
        if row.currency is not None
    ]


async def figures_of(
    session: AsyncSession, principal: Principal, lines: Sequence[Line], unit: uuid.UUID, span: Span
) -> list[Figure]:
    found = await sums(session, lines, unit, span)
    return [
        Figure(
            line=line,
            amount=found[line.key.value].amount,
            previous=found[line.key.value].previous,
            sources=principal.can_in_business_unit(line.opens, unit),
        )
        for line in lines
    ]


async def company_figure(session: AsyncSession, line: Line, span: Span) -> Figure:
    found = (await sums(session, (line,), None, span))[line.key.value]
    return Figure(line=line, amount=found.amount, previous=found.previous, sources=True)


async def statement(
    session: AsyncSession,
    principal: Principal,
    scope: Scope,
    units: Mapping[uuid.UUID, BusinessUnitView],
    span: Span,
    *,
    running: bool,
    locked: bool,
    every_unit: bool,
) -> Statement:
    costs = await cost_facts(session, scope, span)
    shown = []
    for unit in units.values():
        lines = await figures_of(session, principal, STATEMENT[unit.code], unit.id, span)
        shown.append(
            UnitStatement(
                unit=unit,
                lines=lines,
                result=add_up(lines),
                costs=costs.get(unit.id, _NO_COSTS),
                other_currencies=await royalties(session, unit.id, span, rupiah=False)
                if unit.code == STOCK_UNIT_CODE
                else [],
            )
        )
    company = (
        CompanyCosts(await company_figure(session, COSTS, span), costs.get(None, _NO_COSTS))
        if scope.company
        else None
    )
    return Statement(
        month=span.month,
        running=running,
        locked=locked,
        units=shown,
        company=company,
        every_unit=every_unit,
    )
