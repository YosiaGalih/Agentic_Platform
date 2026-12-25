"""KOPI BUKA TUTUP reports (docs/phase-5/DESIGN.md sections 5.8 and 11).

Every report needs ``kopi.reports.read`` (Finance, the Owner); Sales/CS gets an audited 403. The daily report
is ``provisional`` until its business date is closed and ``final`` after; a date after today is a 400
``business_date`` ``in_future``. A period covers at most 366 days and never ends after today (400
``PERIOD_TOO_LONG`` or ``to`` ``in_future``). ``period.csv`` is the same period by date, product and channel
as an attachment, audited ``kopi.report.exported``. Every amount is a string summed by the database.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Query
from fastapi.responses import Response as RawResponse

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.kopi_schemas import (
    KopiDailyReportOut,
    KopiPeriodReportOut,
    ReportAdjustmentOut,
    ReportCashOut,
    ReportChannelOut,
    ReportCurrentStockOut,
    ReportDayOut,
    ReportMethodOut,
    ReportPayoutOut,
    ReportProductOut,
    ReportRefundOut,
    ReportStockLevelOut,
    ReportSummaryOut,
    ReportUnpaidOut,
    ReportWasteOut,
)
from app.domains.clients.pricing import rupiah_text
from app.domains.kopi.daily_text import daily_text
from app.domains.kopi.quantities import quantity_text, value_text
from app.domains.kopi.reports import Figures, StockLevel, Summary

router = APIRouter(prefix="/kopi/reports", tags=["kopi"])

_CSV: dict[int | str, dict[str, Any]] = {
    200: {"content": {"text/csv": {}}, "description": "The period report as an attachment."}
}


def _figures(figures: Figures) -> dict[str, str]:
    return {
        "gross": rupiah_text(figures.gross),
        "promo": rupiah_text(figures.promo),
        "discount": rupiah_text(figures.discount),
        "net": rupiah_text(figures.net),
        "platform_fee": rupiah_text(figures.platform_fee),
        "hpp": value_text(figures.hpp),
        "gross_profit": rupiah_text(figures.gross_profit),
    }


def report_summary(summary: Summary) -> ReportSummaryOut:
    return ReportSummaryOut(order_count=summary.order_count, **_figures(summary.figures))


def _optional_rupiah(value: Any) -> str | None:
    return None if value is None else rupiah_text(value)


def _level(level: StockLevel) -> ReportStockLevelOut:
    return ReportStockLevelOut(
        item_code=level.item_code,
        item_name=level.item_name,
        base_unit=level.base_unit,
        on_hand=quantity_text(level.on_hand),
        min_stock=quantity_text(level.min_stock),
    )


@router.get("/daily/{business_date}", response_model=KopiDailyReportOut)
async def daily_report(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_date: date,
    business_unit_id: uuid.UUID,
) -> KopiDailyReportOut:
    """The report of one business date: sales by product and channel, money by method, the drawer, unpaid
    orders, completed refunds, waste and adjustments, and the stock position now."""
    report = await services.kopi_reports.daily(
        uow, principal, business_unit_id=business_unit_id, business_date=business_date
    )
    return KopiDailyReportOut(
        business_unit_id=report.business_unit_id,
        business_date=report.business_date,
        status=report.status,
        summary_text=daily_text(report),
        summary=report_summary(report.summary),
        by_product=[
            ReportProductOut(
                product_code=row.product_code,
                product_name=row.product_name,
                quantity=row.quantity,
                **_figures(row.figures),
            )
            for row in report.by_product
        ],
        by_channel=[
            ReportChannelOut(
                channel_code=row.channel_code,
                channel_name=row.channel_name,
                order_count=row.order_count,
                **_figures(row.figures),
            )
            for row in report.by_channel
        ],
        payments_by_method=[
            ReportMethodOut(
                method=row.method,
                expected=rupiah_text(row.expected),
                counted=_optional_rupiah(row.counted),
                difference=_optional_rupiah(row.difference),
                verified_by_payout=row.verified_by_payout,
            )
            for row in report.payments_by_method
        ],
        cash_movements=[
            ReportCashOut(
                id=row.id,
                kind=row.kind,
                amount=rupiah_text(row.amount),
                reason=row.reason,
                status=row.status,
                recorded_at=row.recorded_at,
            )
            for row in report.cash_movements
        ],
        unpaid_orders=[
            ReportUnpaidOut(
                order_id=row.order_id,
                number=row.number,
                channel_code=row.channel_code,
                total=rupiah_text(row.total),
                received=rupiah_text(row.received),
                pay_later=row.pay_later,
            )
            for row in report.unpaid_orders
        ],
        refunds_completed=[
            ReportRefundOut(
                order_id=row.order_id,
                order_number=row.order_number,
                method=row.method,
                amount=rupiah_text(row.amount),
                reason=row.reason,
            )
            for row in report.refunds_completed
        ],
        waste=[
            ReportWasteOut(
                source=row.source,
                item_code=row.item_code,
                item_name=row.item_name,
                base_unit=row.base_unit,
                quantity=quantity_text(row.quantity),
                value=value_text(row.value),
            )
            for row in report.waste
        ],
        adjustments=[
            ReportAdjustmentOut(
                item_code=row.item_code,
                item_name=row.item_name,
                base_unit=row.base_unit,
                quantity=quantity_text(row.quantity),
                value=value_text(row.value),
            )
            for row in report.adjustments
        ],
        current_stock=ReportCurrentStockOut(
            as_of=report.current_stock.as_of,
            low_stock=[_level(level) for level in report.current_stock.low_stock],
            negative_stock=[_level(level) for level in report.current_stock.negative_stock],
        ),
        truncated=list(report.truncated),  # names fixed in ReportService.daily
        caveat=report.caveat,
    )


@router.get("/period", response_model=KopiPeriodReportOut)
async def period_report(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID,
    start: Annotated[date, Query(alias="from")],
    end: Annotated[date, Query(alias="to")],
) -> KopiPeriodReportOut:
    """Sales of a period by day (each day final or provisional) and by product, with the payouts whose
    period overlaps it."""
    report = await services.kopi_reports.period(
        uow, principal, business_unit_id=business_unit_id, start=start, end=end
    )
    return KopiPeriodReportOut(
        business_unit_id=report.business_unit_id,
        start=report.start,
        end=report.end,
        summary=report_summary(report.summary),
        by_day=[
            ReportDayOut(
                business_date=row.business_date,
                status=row.status,
                order_count=row.order_count,
                **_figures(row.figures),
            )
            for row in report.by_day
        ],
        by_product=[
            ReportProductOut(
                product_code=row.product_code,
                product_name=row.product_name,
                quantity=row.quantity,
                **_figures(row.figures),
            )
            for row in report.by_product
        ],
        payouts=[
            ReportPayoutOut(
                channel_code=payout.channel_code,
                channel_name=payout.channel_name,
                period_start=payout.period_start,
                period_end=payout.period_end,
                expected=rupiah_text(payout.expected),
                amount=rupiah_text(payout.amount),
                difference=rupiah_text(payout.difference),
            )
            for payout in report.payouts
        ],
        caveat=report.caveat,
    )


@router.get("/period.csv", response_class=RawResponse, responses=_CSV)
async def period_report_csv(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID,
    start: Annotated[date, Query(alias="from")],
    end: Annotated[date, Query(alias="to")],
) -> RawResponse:
    """The period by date, product and channel as CSV: every cell quoted, a formula-like name written as text,
    the caveat last. Audited ``kopi.report.exported``."""
    exported = await services.kopi_reports.export_period(
        uow, principal, business_unit_id=business_unit_id, start=start, end=end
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
