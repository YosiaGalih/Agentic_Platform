"""Sums of the lines, one month beside the month before it. Every sum is made and rounded to whole rupiah by
PostgreSQL; what stands below the lines is added up from the rounded lines, so a page adds up."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Final

from sqlalchemy import func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.finance.lines import Line
from app.domains.finance.months import month_of

SOURCES_SHOWN: Final = 500
_NOTHING: Final = Decimal(0)


@dataclass(frozen=True)
class Span:
    """A month and the whole month before it."""

    month: date  # its first day

    @property
    def last_day(self) -> date:
        return month_of(self.month + timedelta(days=31)) - timedelta(days=1)

    @property
    def before(self) -> date:
        """The first day of the month before."""
        return month_of(self.month - timedelta(days=1))


@dataclass(frozen=True)
class Amounts:
    amount: Decimal
    previous: Decimal


@dataclass(frozen=True)
class Figure:
    line: Line
    amount: Decimal
    previous: Decimal
    sources: bool  # the reader may see the rows


@dataclass(frozen=True)
class SourceRow:
    day: date
    type: str
    id: uuid.UUID
    label: str
    detail: str | None
    amount: Decimal  # as recorded: HPP and stock have fractions of a rupiah


@dataclass(frozen=True)
class Sources:
    line: Line
    amount: Decimal
    items: list[SourceRow]
    truncated: bool


def add_up(figures: Sequence[Figure | Amounts]) -> Amounts:
    return Amounts(
        amount=sum((figure.amount for figure in figures), _NOTHING),
        previous=sum((figure.previous for figure in figures), _NOTHING),
    )


async def sums(
    session: AsyncSession, lines: Sequence[Line], unit: uuid.UUID | None, span: Span
) -> dict[str, Amounts]:
    """Each line of ``lines``, by its key. The caller has checked who asks."""
    everything = union_all(
        *(
            select(
                literal(line.key.value).label("key"),
                (line.source.amounts.c.day >= span.month).label("current"),
                line.source.amounts.c.amount,
            )
            for line in lines
        )
    ).subquery()
    rows = await session.execute(
        select(
            everything.c.key, everything.c.current, func.round(func.sum(everything.c.amount)).label("amount")
        ).group_by(everything.c.key, everything.c.current),
        {"unit": unit, "start": span.before, "end": span.last_day},
    )
    found = {(row.key, bool(row.current)): Decimal(row.amount) for row in rows}
    return {
        line.key.value: Amounts(
            amount=found.get((line.key.value, True), _NOTHING),
            previous=found.get((line.key.value, False), _NOTHING),
        )
        for line in lines
    }


async def sources(session: AsyncSession, line: Line, unit: uuid.UUID | None, month: date) -> Sources:
    """The rows of one month a line is added up from, the newest first, and their sum."""
    span = {"unit": unit, "start": month, "end": Span(month).last_day}
    found, amounts = line.source.rows, line.source.amounts
    total = await session.scalar(
        select(func.round(func.coalesce(func.sum(amounts.c.amount), 0))).select_from(amounts), span
    )
    rows = (
        await session.execute(
            select(found)
            .order_by(found.c.day.desc(), found.c.label.desc(), found.c.id)
            .limit(SOURCES_SHOWN + 1),
            span,
        )
    ).all()
    return Sources(
        line=line,
        amount=Decimal(total or 0),
        items=[
            SourceRow(
                day=row.day,
                type=row.type,
                id=row.id,
                label=row.label,
                detail=row.detail,
                amount=Decimal(row.amount),
            )
            for row in rows[:SOURCES_SHOWN]
        ],
        truncated=len(rows) > SOURCES_SHOWN,
    )
