"""Result, cash flow and receivables (docs/phase-9/DESIGN.md sections 3 and 5), for ``finance.read``.

Amounts are whole rupiah, below zero where money leaves or a result falls, and what stands below the lines is
their sum. A role in one unit sees that unit; costs of the whole company are null for it."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Query
from fastapi import Response as RawResponse
from pydantic import BaseModel, Field

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.domains.clients.pricing import rupiah_text
from app.domains.clients.reports import ReportCsv
from app.domains.finance.cash_flow import Flow
from app.domains.finance.figures import Figure
from app.domains.finance.ledger import ExpenseKind
from app.domains.finance.lines import LineKey, SourceType
from app.domains.finance.months import month_text
from app.domains.finance.statement import CostFacts, CurrencyAmounts, Waiting, WithoutNet
from app.domains.stock.royalties.posting import amount_text

router = APIRouter(prefix="/finance", tags=["finance"])

_CSV: dict[int | str, dict[str, Any]] = {
    200: {"content": {"text/csv": {}}, "description": "The page as an attachment, safe for a spreadsheet."}
}
Month = Annotated[str | None, Query(max_length=20, description="YYYY-MM; the running month when left out.")]
Unit = Annotated[uuid.UUID | None, Query(description="Only this unit; else everything the reader sees.")]


class LineOut(BaseModel):
    key: LineKey
    title: str
    basis: str = Field(description="What is counted and by which day.")
    amount: str
    previous: str = Field(description="The whole month before.")
    sources: bool = Field(description="Whether the reader may ask for the rows behind it.")


class WaitingOut(BaseModel):
    amount: str
    count: int


class KindAmountOut(BaseModel):
    kind: ExpenseKind
    amount: str


class CurrencyOut(BaseModel):
    currency: str
    amount: str | None = Field(
        description="With its decimals; never added to rupiah. Null: no line says what is left after tax."
    )
    previous: str | None


class GrossOnlyOut(BaseModel):
    currency: str
    lines: int
    gross: str


class UnitStatementOut(BaseModel):
    business_unit_id: uuid.UUID
    code: str
    name: str
    lines: list[LineOut]
    result: str
    previous_result: str
    costs_recorded: bool = Field(description="False: no cost counts, so the result looks too good.")
    previous_costs_recorded: bool
    waiting: WaitingOut = Field(description="Costs that wait for a decision. They are not in the result.")
    costs: list[KindAmountOut]
    other_currencies: list[CurrencyOut]
    royalties_without_net: list[GrossOnlyOut] = Field(
        description="Lines with a gross amount only, in any currency. They are in no figure."
    )


class CompanyCostsOut(BaseModel):
    amount: str
    previous: str
    waiting: WaitingOut
    costs: list[KindAmountOut]
    sources: bool


class StatementOut(BaseModel):
    month: str
    running: bool = Field(description="The month is not over.")
    locked: bool
    units: list[UnitStatementOut]
    company: CompanyCostsOut | None = Field(
        description="Costs that belong to no unit and are in no unit's result; null when not shown."
    )
    every_unit: bool


class UnitFlowOut(BaseModel):
    business_unit_id: uuid.UUID
    code: str
    name: str
    lines: list[LineOut]
    money_in: str
    money_out: str
    net: str
    previous_in: str
    previous_out: str
    previous_net: str
    waiting: WaitingOut = Field(description="Paid in the month and waiting for a decision: in no sum.")
    declined: WaitingOut = Field(description="Paid in the month and declined: in no sum either.")


class FlowOut(BaseModel):
    money_in: str
    money_out: str
    net: str
    previous_in: str
    previous_out: str
    previous_net: str


class CompanyPaidOut(BaseModel):
    amount: str
    previous: str
    waiting: WaitingOut
    declined: WaitingOut
    sources: bool


class MoneyFlowOut(BaseModel):
    month: str
    running: bool
    units: list[UnitFlowOut]
    company: CompanyPaidOut | None
    total: FlowOut
    royalties_left_out: list[CurrencyOut] = Field(
        description="Royalties of posted statements. Nobody records when that money arrives."
    )
    royalties_without_net: list[GrossOnlyOut]
    every_unit: bool = Field(description="False: the sum is only of what the reader sees.")


class SourceOut(BaseModel):
    day: date
    type: SourceType
    id: uuid.UUID
    label: str
    detail: str | None
    amount: str = Field(description="As recorded, with fractions of a rupiah where stock has them.")


class SourcesOut(BaseModel):
    line: LineKey
    title: str
    basis: str
    amount: str = Field(description="The sum of all rows, also of those beyond the list.")
    items: list[SourceOut]
    truncated: bool


class ClientInvoiceOwedOut(BaseModel):
    invoice_id: uuid.UUID
    client_name: str
    number: str
    due_on: date
    days_overdue: int
    age: str
    outstanding: str


class ClientsOweOut(BaseModel):
    business_unit_id: uuid.UUID
    totals: dict[str, str] = Field(description="For each age, and ALL.")
    rows: list[ClientInvoiceOwedOut] | None = Field(
        description="Null for who may not read the names in the unit's own pages."
    )


class OrderOwedOut(BaseModel):
    order_id: uuid.UUID
    number: str | None
    business_date: date
    customer_name: str | None
    total: str
    outstanding: str


class GuestsOweOut(BaseModel):
    business_unit_id: uuid.UUID
    amount: str
    orders: int
    rows: list[OrderOwedOut] | None = Field(description="The oldest first, at most 200; null as above.")
    truncated: bool


class ReceivablesPageOut(BaseModel):
    as_of: date
    amount: str
    clients: ClientsOweOut | None
    kopi: GuestsOweOut | None


# ---------------------------------------------------------------------- shapes
def _line(figure: Figure) -> LineOut:
    return LineOut(
        key=figure.line.key,
        title=figure.line.title,
        basis=figure.line.basis,
        amount=rupiah_text(figure.amount),
        previous=rupiah_text(figure.previous),
        sources=figure.sources,
    )


def _waiting(waiting: Waiting) -> WaitingOut:
    return WaitingOut(amount=rupiah_text(waiting.amount), count=waiting.count)


def _kinds(costs: CostFacts) -> list[KindAmountOut]:
    return [KindAmountOut(kind=ExpenseKind(row.kind), amount=rupiah_text(row.amount)) for row in costs.kinds]


def _currencies(rows: list[CurrencyAmounts]) -> list[CurrencyOut]:
    return [
        CurrencyOut(
            currency=row.currency,
            amount=amount_text(row.amount),
            previous=amount_text(row.previous),
        )
        for row in rows
    ]


def _gross_only(rows: list[WithoutNet]) -> list[GrossOnlyOut]:
    return [
        GrossOnlyOut(currency=row.currency, lines=row.lines, gross=amount_text(row.gross) or "")
        for row in rows
    ]


def _flow(flow: Flow) -> dict[str, str]:
    return {
        "money_in": rupiah_text(flow.money_in.amount),
        "money_out": rupiah_text(flow.money_out.amount),
        "net": rupiah_text(flow.net.amount),
        "previous_in": rupiah_text(flow.money_in.previous),
        "previous_out": rupiah_text(flow.money_out.previous),
        "previous_net": rupiah_text(flow.net.previous),
    }


def _plain(value: Decimal) -> str:
    """Without zeros after the last figure: ``-8600.0000`` as ``-8600``, ``-0.600000`` as ``-0.6``."""
    text = f"{value:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _attachment(exported: ReportCsv) -> RawResponse:
    return RawResponse(
        content=exported.content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{exported.filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


# ---------------------------------------------------------------------- the pages
@router.get("/statement", response_model=StatementOut)
async def statement(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    month: Month = None,
    business_unit_id: Unit = None,
) -> StatementOut:
    """The result of each unit in a month beside the month before. There is no sum over the units: they count
    a sale at different moments. 400: ``month`` ``invalid_month``, ``too_early`` or ``future``."""
    page = await services.finance_reports.statement(
        uow, principal, month=month, business_unit_id=business_unit_id
    )
    company = page.company
    return StatementOut(
        month=month_text(page.month),
        running=page.running,
        locked=page.locked,
        units=[
            UnitStatementOut(
                business_unit_id=unit.unit.id,
                code=unit.unit.code,
                name=unit.unit.name,
                lines=[_line(figure) for figure in unit.lines],
                result=rupiah_text(unit.result.amount),
                previous_result=rupiah_text(unit.result.previous),
                costs_recorded=unit.costs.recorded,
                previous_costs_recorded=unit.costs.previous_recorded,
                waiting=_waiting(unit.costs.waiting),
                costs=_kinds(unit.costs),
                other_currencies=_currencies(unit.royalties.amounts),
                royalties_without_net=_gross_only(unit.royalties.without_net),
            )
            for unit in page.units
        ],
        company=None
        if company is None
        else CompanyCostsOut(
            amount=rupiah_text(company.figure.amount),
            previous=rupiah_text(company.figure.previous),
            waiting=_waiting(company.costs.waiting),
            costs=_kinds(company.costs),
            sources=company.figure.sources,
        ),
        every_unit=page.every_unit,
    )


@router.get("/statement.csv", response_class=RawResponse, responses=_CSV)
async def statement_csv(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    month: Month = None,
    business_unit_id: Unit = None,
) -> RawResponse:
    exported = await services.finance_reports.export_statement(
        uow, principal, month=month, business_unit_id=business_unit_id
    )
    await uow.commit()
    return _attachment(exported)


@router.get("/cash-flow", response_model=MoneyFlowOut)
async def cash_flow(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    month: Month = None,
    business_unit_id: Unit = None,
) -> MoneyFlowOut:
    """Rupiah that came in and went out, for each unit and together. Royalties are named beside it and are not
    in it, as is money the Owner puts in or takes out of the drawer."""
    page = await services.finance_reports.cash_flow(
        uow, principal, month=month, business_unit_id=business_unit_id
    )
    return MoneyFlowOut(
        month=month_text(page.month),
        running=page.running,
        units=[
            UnitFlowOut(
                business_unit_id=unit.unit.id,
                code=unit.unit.code,
                name=unit.unit.name,
                lines=[_line(figure) for figure in unit.lines],
                waiting=_waiting(unit.not_counted.waiting),
                declined=_waiting(unit.not_counted.declined),
                **_flow(unit.flow),
            )
            for unit in page.units
        ],
        company=None
        if page.company is None
        else CompanyPaidOut(
            amount=rupiah_text(page.company.figure.amount),
            previous=rupiah_text(page.company.figure.previous),
            waiting=_waiting(page.company.not_counted.waiting),
            declined=_waiting(page.company.not_counted.declined),
            sources=page.company.figure.sources,
        ),
        total=FlowOut(**_flow(page.total)),
        royalties_left_out=_currencies(page.royalties_left_out.amounts),
        royalties_without_net=_gross_only(page.royalties_left_out.without_net),
        every_unit=page.every_unit,
    )


@router.get("/cash-flow.csv", response_class=RawResponse, responses=_CSV)
async def cash_flow_csv(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    month: Month = None,
    business_unit_id: Unit = None,
) -> RawResponse:
    exported = await services.finance_reports.export_cash_flow(
        uow, principal, month=month, business_unit_id=business_unit_id
    )
    await uow.commit()
    return _attachment(exported)


@router.get("/sources", response_model=SourcesOut)
async def figure_sources(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    line: LineKey,
    month: Month = None,
    business_unit_id: uuid.UUID | None = None,
    company: Annotated[bool, Query(description="Costs of the whole company instead of a unit.")] = False,
) -> SourcesOut:
    """The rows one figure of a month was added up from, the newest first, at most 500. Besides
    ``finance.read`` it needs the permission of the unit's own reports. 400: ``business_unit_id`` ``one_of``
    (a unit or the company) or ``line`` ``not_in_this_unit``."""
    found = await services.finance_reports.sources(
        uow, principal, line=line, month=month, business_unit_id=business_unit_id, company=company
    )
    return SourcesOut(
        line=found.line.key,
        title=found.line.title,
        basis=found.line.basis,
        amount=rupiah_text(found.amount),
        items=[
            SourceOut(
                day=row.day,
                type=SourceType(row.type),
                id=row.id,
                label=row.label,
                detail=row.detail,
                amount=_plain(row.amount),
            )
            for row in found.items
        ],
        truncated=found.truncated,
    )


@router.get("/receivables", response_model=ReceivablesPageOut)
async def receivables(
    principal: PrincipalDep, services: ServicesDep, uow: UowDep, business_unit_id: Unit = None
) -> ReceivablesPageOut:
    """What clients and guests of the shop owe today."""
    page = await services.finance_reports.receivables(uow, principal, business_unit_id=business_unit_id)
    clients, kopi = page.clients, page.kopi
    return ReceivablesPageOut(
        as_of=page.as_of,
        amount=rupiah_text(page.amount),
        clients=None
        if clients is None
        else ClientsOweOut(
            business_unit_id=clients.unit.id,
            totals=clients.totals,
            rows=None
            if clients.rows is None
            else [
                ClientInvoiceOwedOut(
                    invoice_id=row.invoice_id,
                    client_name=row.client_name,
                    number=row.number,
                    due_on=row.due_on,
                    days_overdue=row.days_overdue,
                    age=row.bucket.value,
                    outstanding=row.outstanding,
                )
                for row in clients.rows
            ],
        ),
        kopi=None
        if kopi is None
        else GuestsOweOut(
            business_unit_id=kopi.unit.id,
            amount=rupiah_text(kopi.amount),
            orders=kopi.orders,
            rows=None
            if kopi.rows is None
            else [
                OrderOwedOut(
                    order_id=row.order_id,
                    number=row.number,
                    business_date=row.business_date,
                    customer_name=row.customer_name,
                    total=rupiah_text(row.total),
                    outstanding=rupiah_text(row.owed),
                )
                for row in kopi.rows
            ],
            truncated=kopi.truncated,
        ),
    )


@router.get("/receivables.csv", response_class=RawResponse, responses=_CSV)
async def receivables_csv(
    principal: PrincipalDep, services: ServicesDep, uow: UowDep, business_unit_id: Unit = None
) -> RawResponse:
    exported = await services.finance_reports.export_receivables(
        uow, principal, business_unit_id=business_unit_id
    )
    await uow.commit()
    return _attachment(exported)
