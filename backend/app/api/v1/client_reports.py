"""Client Services reports and their CSV exports (docs/phase-4/DESIGN.md section 5.14).

Receivables aged from the due date, money in and out per month, and the quote pipeline of one Client Services
unit (``clients.reports.read``; 409 ``NOT_A_CLIENT_UNIT`` for another unit). Every amount is a whole-rupiah
string summed by the database. ``format=csv`` returns the same rows as an attachment and is audited."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from fastapi.responses import Response as RawResponse

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.client_schemas import (
    CashFlowOut,
    CashFlowRowOut,
    CashFlowTotalsOut,
    ClientRef,
    PipelineOut,
    PipelineRowOut,
    ReceivableClientOut,
    ReceivableRowOut,
    ReceivablesOut,
    ReceivableTotalsOut,
)
from app.domains.clients.reports import ReportCsv

router = APIRouter(prefix="/client-reports", tags=["clients"])

# A month of the years 2000-2099, as YYYY-MM.
_MONTH = r"^20[0-9]{2}-(0[1-9]|1[0-2])$"
_CSV: dict[int | str, dict[str, Any]] = {
    200: {"content": {"text/csv": {}}, "description": "With format=csv, the report as an attachment."}
}

Output = Annotated[Literal["json", "csv"], Query(alias="format")]


def _month(value: str) -> date:
    return date(int(value[:4]), int(value[5:7]), 1)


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


@router.get("/receivables", response_model=ReceivablesOut, responses=_CSV)
async def receivables(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID,
    as_of: date | None = None,
    output: Output = "json",
) -> ReceivablesOut | RawResponse:
    """``ISSUED`` invoices that still ask for money, aged from the due date to ``as_of`` (Jakarta days; today
    by default, never earlier: 400 ``as_of`` ``BEFORE_TODAY``), with totals per age, per client and overall.
    ``VOID`` and ``CLOSED`` invoices are not receivables."""
    if output == "csv":
        exported = await services.client_reports.export_receivables(
            uow, principal, business_unit_id=business_unit_id, as_of=as_of
        )
        await uow.commit()
        return _attachment(exported)
    report = await services.client_reports.receivables(
        uow, principal, business_unit_id=business_unit_id, as_of=as_of
    )
    return ReceivablesOut(
        business_unit_id=business_unit_id,
        as_of=report.as_of,
        rows=[
            ReceivableRowOut(
                invoice_id=row.invoice_id,
                client=ClientRef(id=row.client_id, display_name=row.client_name),
                number=row.number,
                due_on=row.due_on,
                days_overdue=row.days_overdue,
                bucket=row.bucket.value,
                outstanding=row.outstanding,
            )
            for row in report.rows
        ],
        totals=ReceivableTotalsOut.model_validate(report.totals),
        clients=[
            ReceivableClientOut(id=c.client_id, display_name=c.client_name, outstanding=c.outstanding)
            for c in report.clients
        ],
    )


@router.get("/cash-flow", response_model=CashFlowOut, responses=_CSV)
async def cash_flow(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID,
    from_month: Annotated[str, Query(alias="from", pattern=_MONTH, min_length=7, max_length=7)],
    to_month: Annotated[str, Query(alias="to", pattern=_MONTH, min_length=7, max_length=7)],
    output: Output = "json",
) -> CashFlowOut | RawResponse:
    """Per month from ``from`` to ``to`` (YYYY-MM, both included, at most 36; every month listed): cash and
    PPh 23 of ``VERIFIED`` payments by the day received (withholding without a bukti potong number apart),
    ``COMPLETED`` refunds by the day paid, and net = cash - refunds. 400: ``to`` ``BEFORE_FROM`` or
    ``RANGE_TOO_LONG``."""
    start, end = _month(from_month), _month(to_month)
    if output == "csv":
        exported = await services.client_reports.export_cash_flow(
            uow, principal, business_unit_id=business_unit_id, from_month=start, to_month=end
        )
        await uow.commit()
        return _attachment(exported)
    report = await services.client_reports.cash_flow(
        uow, principal, business_unit_id=business_unit_id, from_month=start, to_month=end
    )
    totals = report.totals
    return CashFlowOut(
        business_unit_id=business_unit_id,
        from_month=report.from_month,
        to_month=report.to_month,
        rows=[
            CashFlowRowOut(
                month=row.month,
                cash_in=row.cash_in,
                withholding=row.withholding,
                withholding_without_ref=row.withholding_without_ref,
                refunds=row.refunds,
                net=row.net,
            )
            for row in report.rows
        ],
        totals=CashFlowTotalsOut(
            cash_in=totals.cash_in,
            withholding=totals.withholding,
            withholding_without_ref=totals.withholding_without_ref,
            refunds=totals.refunds,
            net=totals.net,
        ),
    )


@router.get("/quote-pipeline", response_model=PipelineOut, responses=_CSV)
async def quote_pipeline(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID,
    from_month: Annotated[str, Query(alias="from", pattern=_MONTH, min_length=7, max_length=7)],
    to_month: Annotated[str, Query(alias="to", pattern=_MONTH, min_length=7, max_length=7)],
    output: Output = "json",
) -> PipelineOut | RawResponse:
    """The number and total of quotes per month of creation (Jakarta) and status, from ``from`` to ``to``
    (YYYY-MM, at most 36 months); only groups that have quotes. 400: ``to`` ``BEFORE_FROM`` or
    ``RANGE_TOO_LONG``."""
    start, end = _month(from_month), _month(to_month)
    if output == "csv":
        exported = await services.client_reports.export_pipeline(
            uow, principal, business_unit_id=business_unit_id, from_month=start, to_month=end
        )
        await uow.commit()
        return _attachment(exported)
    report = await services.client_reports.quote_pipeline(
        uow, principal, business_unit_id=business_unit_id, from_month=start, to_month=end
    )
    return PipelineOut(
        business_unit_id=business_unit_id,
        from_month=report.from_month,
        to_month=report.to_month,
        rows=[
            PipelineRowOut(month=row.month, status=row.status.value, count=row.count, total=row.total)
            for row in report.rows
        ],
    )
