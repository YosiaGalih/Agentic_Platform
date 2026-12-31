"""One month of the three units side by side for the Owner (docs/phase-6/DESIGN.md section 5.3).

The page has no formula of its own: it asks each unit's report with the reader's own permissions and shows
what comes back. There is no total over the units, because Kopi counts sales, Client Services counts money
received and Stock counts royalties in several currencies.

What a month is compared with depends on the unit:

* Kopi has figures per day, so the running month is compared with the same dates of the month before, over
  whole days only: today counts once it is closed. On the first day of a month nothing is whole yet; that
  day is shown as running and compared with nothing.
* Client Services and Stock report whole months, and royalties arrive with an import. The month before is
  given in full, without a percentage.
* Receivables and how many AI drafts were used are always today's position, also for a past month.

A unit that is switched off has no column, and neither has Kopi in the few hours when the calendar is in a
month its business day has not reached.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from app.core.clock import Clock
from app.core.errors import FieldError, ValidationFailed
from app.domains.agents.controls import AgentControlService
from app.domains.agents.feedback import DraftUsage, FeedbackService
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.numbering import jakarta_today
from app.domains.clients.reports import CashFlowRow
from app.domains.clients.reports import ReportService as ClientReports
from app.domains.clients.units import CLIENT_UNIT_CODE
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.insights.service import active_units
from app.domains.kopi.costing import change_percent
from app.domains.kopi.reports import PROVISIONAL, Summary
from app.domains.kopi.reports import ReportService as KopiReports
from app.domains.kopi.units import KOPI_UNIT_CODE
from app.domains.stock.reports import GroupBy, ReportRow
from app.domains.stock.reports import ReportService as StockReports
from app.domains.stock.units import STOCK_UNIT_CODE

DRAFTS_DAYS = 30


@dataclass(frozen=True)
class KopiBefore:
    start: date
    end: date
    net: Decimal


@dataclass(frozen=True)
class KopiMonth:
    business_unit_id: uuid.UUID
    start: date
    end: date
    summary: Summary
    open_days: int  # days with sales in the period that nobody closed yet
    running: bool  # the only day of the period is still taking sales
    previous: KopiBefore | None
    change_percent: int | None
    caveat: str


@dataclass(frozen=True)
class ClientMonth:
    business_unit_id: uuid.UUID
    end: date
    current: CashFlowRow
    previous: CashFlowRow
    receivables: str
    receivables_as_of: date


@dataclass(frozen=True)
class StockMonth:
    business_unit_id: uuid.UUID
    current: list[ReportRow]  # one row per currency
    previous: list[ReportRow]
    previous_month: date
    last_posted_at: datetime | None


@dataclass(frozen=True)
class AiMonth:
    runs_usd: Decimal
    evals_usd: Decimal
    videos_usd: Decimal
    drafts: DraftUsage  # every kind together, over DRAFTS_DAYS


@dataclass(frozen=True)
class Overview:
    month: date
    kopi: KopiMonth | None
    clients: ClientMonth | None
    stock: StockMonth | None
    ai: AiMonth


def _last_day(month: date) -> date:
    return (month.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def _month_before(month: date) -> date:
    return (month.replace(day=1) - timedelta(days=1)).replace(day=1)


def comparison_period(month: date, today: date) -> tuple[date, date, date, date]:
    """First and last day of ``month`` up to ``today``, and of what it is compared with: the same dates of the
    month before while the month runs, else that whole month."""
    start, last = month.replace(day=1), _last_day(month)
    if today < start:
        raise ValueError("the month has not begun")
    before = _month_before(month)
    if today >= last:
        return start, last, before, _last_day(before)
    return start, today, before, min(before + (today - start), _last_day(before))


class OverviewService:
    def __init__(
        self,
        *,
        authorizer: Authorizer,
        clock: Clock,
        kopi: KopiReports,
        clients: ClientReports,
        stock: StockReports,
        controls: AgentControlService,
        feedback: FeedbackService,
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._kopi_reports = kopi
        self._client_reports = clients
        self._stock_reports = stock
        self._controls = controls
        self._feedback = feedback

    async def month(self, uow: UnitOfWork, principal: Principal, month: date | None) -> Overview:
        """``month`` (its first day; the running one by default), 400 ``in_future`` before it begins."""
        await self._authorizer.require_global(
            principal, Permission.INSIGHTS_READ, action="insights.overview.read"
        )
        today = jakarta_today(self._clock)
        month = (month or today).replace(day=1)
        if month > today:
            raise ValidationFailed(field_errors=[FieldError(field="month", code="in_future")])
        units = await active_units(uow.session)
        kopi, clients, stock = (
            units.get(code) for code in (KOPI_UNIT_CODE, CLIENT_UNIT_CODE, STOCK_UNIT_CODE)
        )
        return Overview(
            month=month,
            kopi=None if kopi is None else await self._kopi(uow, principal, kopi, month),
            clients=None if clients is None else await self._clients(uow, principal, clients, month, today),
            stock=None if stock is None else await self._stock(uow, principal, stock, month),
            ai=await self._ai(uow, principal, month),
        )

    async def _kopi(
        self, uow: UnitOfWork, principal: Principal, unit: uuid.UUID, month: date
    ) -> KopiMonth | None:
        day = await self._kopi_reports.sales_day(uow, principal, business_unit_id=unit)
        if day.today < month:
            return None
        running = day.last_whole < month
        until = day.today if running else day.last_whole
        start, end, before_start, before_end = comparison_period(month, until)
        report = await self._kopi_reports.period(uow, principal, business_unit_id=unit, start=start, end=end)
        previous = None
        if not running:
            earlier = await self._kopi_reports.period(
                uow, principal, business_unit_id=unit, start=before_start, end=before_end
            )
            previous = KopiBefore(before_start, before_end, earlier.summary.figures.net)
        return KopiMonth(
            business_unit_id=unit,
            start=start,
            end=end,
            summary=report.summary,
            open_days=sum(row.status == PROVISIONAL for row in report.by_day),
            running=running,
            previous=previous,
            change_percent=None
            if previous is None
            else change_percent(report.summary.figures.net, previous.net),
            caveat=report.caveat,
        )

    async def _clients(
        self, uow: UnitOfWork, principal: Principal, unit: uuid.UUID, month: date, today: date
    ) -> ClientMonth:
        flow = await self._client_reports.cash_flow(
            uow, principal, business_unit_id=unit, from_month=_month_before(month), to_month=month
        )
        owed = await self._client_reports.receivables(uow, principal, business_unit_id=unit, as_of=None)
        previous, current = flow.rows  # every month of the range is a row
        return ClientMonth(
            business_unit_id=unit,
            end=min(today, _last_day(month)),
            current=current,
            previous=previous,
            receivables=owed.totals["ALL"],
            receivables_as_of=owed.as_of,
        )

    async def _stock(self, uow: UnitOfWork, principal: Principal, unit: uuid.UUID, month: date) -> StockMonth:
        before = _month_before(month)
        rows = await self._stock_reports.performance(
            uow, principal, business_unit_id=unit, from_month=before, to_month=month, group_by=GroupBy.MONTH
        )
        return StockMonth(
            business_unit_id=unit,
            current=[row for row in rows if row.key == f"{month:%Y-%m}"],
            previous=[row for row in rows if row.key == f"{before:%Y-%m}"],
            previous_month=before,
            last_posted_at=await self._stock_reports.last_posted_at(uow, principal, business_unit_id=unit),
        )

    async def _ai(self, uow: UnitOfWork, principal: Principal, month: date) -> AiMonth:
        spent = await self._controls.month_spend(uow, principal, month)
        kinds = [row for row in await self._feedback.usage(uow, principal) if row.days == DRAFTS_DAYS]
        return AiMonth(
            runs_usd=spent.runs,
            evals_usd=spent.evaluations,
            videos_usd=spent.videos,
            drafts=DraftUsage(
                "",
                DRAFTS_DAYS,
                rated=sum(row.rated for row in kinds),
                used=sum(row.used for row in kinds),
                unrated=sum(row.unrated for row in kinds),
            ),
        )
