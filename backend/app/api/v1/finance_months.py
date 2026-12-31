"""Locking a month of costs (docs/phase-9/DESIGN.md section 4). A locked month stays locked."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Path
from pydantic import BaseModel, Field

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.publications import user_ref
from app.api.v1.schemas import UserRef
from app.domains.finance.months import MonthView, month_text

router = APIRouter(prefix="/finance/months", tags=["finance"])

MONTH_PATTERN = r"^20[2-9][0-9]-(0[1-9]|1[0-2])$"
Month = Annotated[str, Path(pattern=MONTH_PATTERN, min_length=7, max_length=7, description="YYYY-MM")]


class MonthOut(BaseModel):
    month: str = Field(description="YYYY-MM")
    over: bool
    waits: bool | None = Field(
        description="A cost dated in it waits for a decision; null for who sees only some of the units."
    )
    locked_by: UserRef | None
    locked_at: datetime | None


class MonthListOut(BaseModel):
    items: list[MonthOut]


def month_out(view: MonthView) -> MonthOut:
    return MonthOut(
        month=month_text(view.month),
        over=view.over,
        waits=view.waits,
        locked_by=None if view.locked_by is None else user_ref(view.locked_by),
        locked_at=view.locked_at,
    )


@router.get("", response_model=MonthListOut)
async def list_months(principal: PrincipalDep, services: ServicesDep, uow: UowDep) -> MonthListOut:
    """The running month and the 23 before it, with ``finance.read``."""
    return MonthListOut(
        items=[month_out(view) for view in await services.finance_months.list(uow, principal)]
    )


@router.post("/{month}/lock", response_model=MonthOut)
async def lock_month(month: Month, principal: PrincipalDep, services: ServicesDep, uow: UowDep) -> MonthOut:
    """``finance.periods.close`` (the Owner) with step-up, for a month that is over (409 ``MONTH_NOT_OVER``)
    and in which nothing waits (409 ``MONTH_WAITS``). Nobody opens it again: later corrections count in the
    running month."""
    year, number = month.split("-")
    view = await services.finance_months.lock(uow, principal, date(int(year), int(number), 1))
    await uow.commit()
    return month_out(view)
