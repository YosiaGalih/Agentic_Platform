"""The Owner's month over the three units, and the recommendations: list, snooze or dismiss, rule settings."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.insight_schemas import (
    AiMonthOut,
    ClientMonthOut,
    DismissedOut,
    DismissIn,
    KopiBeforeOut,
    KopiMonthOut,
    MoneyMonthOut,
    OverviewOut,
    RecommendationListOut,
    RecommendationOut,
    RoyaltyMonthOut,
    RuleIn,
    RuleListOut,
    RuleOut,
    StockMonthOut,
)
from app.api.v1.kopi_reports import report_summary
from app.domains.clients.pricing import rupiah_text
from app.domains.clients.reports import CashFlowRow
from app.domains.insights.catalog import RULES
from app.domains.insights.overview import AiMonth, ClientMonth, KopiMonth, StockMonth
from app.domains.insights.service import RuleView
from app.domains.stock.reports import ReportRow

router = APIRouter(prefix="/insights", tags=["insights"])

_MONTH = r"^20[0-9]{2}-(0[1-9]|1[0-2])$"  # a month of the years 2000-2099, as YYYY-MM


def _kopi(column: KopiMonth) -> KopiMonthOut:
    before = column.previous
    return KopiMonthOut(
        business_unit_id=column.business_unit_id,
        start=column.start,
        end=column.end,
        summary=report_summary(column.summary),
        open_days=column.open_days,
        running=column.running,
        previous=None
        if before is None
        else KopiBeforeOut(start=before.start, end=before.end, net=rupiah_text(before.net)),
        change_percent=column.change_percent,
        caveat=column.caveat,
    )


def _money(row: CashFlowRow) -> MoneyMonthOut:
    return MoneyMonthOut(
        month=row.month, cash_in=row.cash_in, withholding=row.withholding, refunds=row.refunds, net=row.net
    )


def _clients(column: ClientMonth) -> ClientMonthOut:
    return ClientMonthOut(
        business_unit_id=column.business_unit_id,
        end=column.end,
        current=_money(column.current),
        previous=_money(column.previous),
        receivables=column.receivables,
        receivables_as_of=column.receivables_as_of,
    )


def _royalties(rows: list[ReportRow]) -> list[RoyaltyMonthOut]:
    return [
        RoyaltyMonthOut(
            currency=row.currency, gross=row.gross, withholding=row.withholding, net=row.net, units=row.units
        )
        for row in rows
    ]


def _stock(column: StockMonth) -> StockMonthOut:
    return StockMonthOut(
        business_unit_id=column.business_unit_id,
        current=_royalties(column.current),
        previous=_royalties(column.previous),
        previous_month=f"{column.previous_month:%Y-%m}",
        last_posted_at=column.last_posted_at,
    )


def _ai(column: AiMonth) -> AiMonthOut:
    return AiMonthOut(
        runs_usd=column.runs_usd,
        evals_usd=column.evals_usd,
        videos_usd=column.videos_usd,
        drafts_days=column.drafts.days,
        drafts_rated=column.drafts.rated,
        drafts_used=column.drafts.used,
        drafts_used_percent=column.drafts.used_percent,
    )


@router.get("/overview", response_model=OverviewOut)
async def overview(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    month: Annotated[str | None, Query(pattern=_MONTH, min_length=7, max_length=7)] = None,
) -> OverviewOut:
    """One month (YYYY-MM, the running one by default) of the three units side by side, every figure from the
    unit's own report. 400 ``month`` ``in_future`` for a month that has not begun."""
    first = None if month is None else date(int(month[:4]), int(month[5:]), 1)
    found = await services.insights_overview.month(uow, principal, first)
    return OverviewOut(
        month=f"{found.month:%Y-%m}",
        kopi=None if found.kopi is None else _kopi(found.kopi),
        clients=None if found.clients is None else _clients(found.clients),
        stock=None if found.stock is None else _stock(found.stock),
        ai=_ai(found.ai),
    )


@router.get("/recommendations", response_model=RecommendationListOut)
async def recommendations(
    principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RecommendationListOut:
    """What needs a person, computed now from the units' own records."""
    found = await services.insights.list(uow, principal)
    codes = {item.business_unit_id: RULES[item.rule].unit_code for item in found.items}
    return RecommendationListOut(
        items=[
            RecommendationOut(
                rule=item.rule,
                level=item.level,
                business_unit_id=item.business_unit_id,
                business_unit_code=codes[item.business_unit_id],
                subject_id=item.subject_id,
                title=item.title,
                detail=item.detail,
                amount=None if item.amount is None else f"{item.amount:.0f}",
                age_days=item.age_days,
                link=item.link,
            )
            for item in found.items
        ],
        truncated_unit_codes=[codes[unit] for unit in found.truncated_units],
    )


@router.post("/recommendations/dismiss", response_model=DismissedOut)
async def dismiss(
    body: DismissIn, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> DismissedOut:
    """Hide one recommendation that is shown now, for every Owner, until ``until``."""
    until = await services.insights.dismiss(
        uow, principal, rule=body.rule, subject_id=body.subject_id, kind=body.kind, reason=body.reason
    )
    await uow.commit()
    return DismissedOut(until=until)


def _rule(view: RuleView) -> RuleOut:
    return RuleOut(
        rule=view.rule,
        business_unit_code=view.unit_code,
        level=view.level,
        enabled=view.enabled,
        threshold=view.threshold,
        default=view.default,
        minimum=view.minimum,
        maximum=view.maximum,
        version=view.version,
    )


@router.get("/rules", response_model=RuleListOut)
async def rules(principal: PrincipalDep, services: ServicesDep, uow: UowDep) -> RuleListOut:
    return RuleListOut(items=[_rule(view) for view in await services.insights.rules(uow, principal)])


@router.put("/rules", response_model=RuleOut)
async def set_rule(body: RuleIn, principal: PrincipalDep, services: ServicesDep, uow: UowDep) -> RuleOut:
    """Switch a rule on or off, or move its threshold inside the bounds."""
    view = await services.insights.set_rule(
        uow,
        principal,
        rule=body.rule,
        enabled=body.enabled,
        threshold=body.threshold,
        expected_version=body.version,
    )
    await uow.commit()
    return _rule(view)
