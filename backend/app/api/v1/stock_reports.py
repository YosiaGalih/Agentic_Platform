"""The performance report of posted stock royalties and its CSV export (docs/phase-3/DESIGN.md
section 5.9)."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from fastapi.responses import Response as RawResponse

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.stock_schemas import ReportGroupName, StockReportOut, StockReportRowOut
from app.domains.stock.reports import GroupBy, month_label

router = APIRouter(prefix="/stock/reports", tags=["stock"])

# A month of the years 2000-2099, as YYYY-MM.
_MONTH = r"^20[0-9]{2}-(0[1-9]|1[0-2])$"


def _month(value: str) -> date:
    return date(int(value[:4]), int(value[5:7]), 1)


@router.get(
    "/performance",
    response_model=StockReportOut,
    responses={
        200: {"content": {"text/csv": {}}, "description": "With format=csv, the report as an attachment."}
    },
)
async def performance_report(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID,
    group_by: ReportGroupName,
    from_month: Annotated[str, Query(alias="from", pattern=_MONTH, min_length=7, max_length=7)],
    to_month: Annotated[str, Query(alias="to", pattern=_MONTH, min_length=7, max_length=7)],
    output: Annotated[Literal["json", "csv"], Query(alias="format")] = "json",
) -> StockReportOut | RawResponse:
    """Totals of the ``OK`` lines of posted imports of one Stock Video unit per group and currency, from
    ``from`` to ``to`` (YYYY-MM, both included, at most 36 months; ``stock.royalties.read``). Gross,
    withholding and net stay separate; unmatched lines are one group with key ``null``. ``format=csv``
    returns the same rows as a CSV attachment and is audited. 400: ``to`` ``BEFORE_FROM`` or
    ``RANGE_TOO_LONG``; 409: ``NOT_A_STOCK_UNIT``."""
    start, end, grouping = _month(from_month), _month(to_month), GroupBy(group_by)
    if output == "csv":
        exported = await services.stock_reports.export_csv(
            uow,
            principal,
            business_unit_id=business_unit_id,
            from_month=start,
            to_month=end,
            group_by=grouping,
        )
        await uow.commit()
        return RawResponse(
            content=exported.content,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{exported.filename}"',
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )
    rows = await services.stock_reports.performance(
        uow, principal, business_unit_id=business_unit_id, from_month=start, to_month=end, group_by=grouping
    )
    return StockReportOut(
        business_unit_id=business_unit_id,
        group_by=group_by,
        from_month=month_label(start),
        to_month=month_label(end),
        rows=[
            StockReportRowOut(
                key=row.key,
                label=row.label,
                currency=row.currency,
                gross=row.gross,
                withholding=row.withholding,
                net=row.net,
                units=row.units,
                lines=row.lines,
            )
            for row in rows
        ],
    )
