"""The pages of finance: who may see which of them, for which month, and their exports (docs/phase-9/DESIGN.md
section 5).

Reading needs ``finance.read``: a role in one unit sees that unit, a role for the whole company also what
belongs to no unit. The rows behind a figure, and the names in the receivables, need the permission of the
unit's own pages as well, so finance opens nothing that is closed there. An export is what its page shows,
with the cells made safe for a spreadsheet, and is audited without its content."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Final

from app.core.clock import Clock
from app.core.errors import FieldError, ValidationFailed
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.business_units.service import BusinessUnitView, units_by_id
from app.domains.clients.numbering import jakarta_today
from app.domains.clients.reports import Cell, Exact, ReportCsv, report_csv
from app.domains.finance import cash_flow as flows
from app.domains.finance import receivables as owed
from app.domains.finance import statement as results
from app.domains.finance.figures import Amounts, Figure, Sources, Span, sources
from app.domains.finance.limits import FIRST_DAY
from app.domains.finance.lines import CASH_FLOW, STATEMENT, LineKey, line_of
from app.domains.finance.months import is_locked, month_of, month_text
from app.domains.finance.scope import Scope, require_on, scope_for
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.stock.royalties.posting import amount_text
from app.domains.stock.units import STOCK_UNIT_CODE

RESOURCE_TYPE: Final = "finance_report"
COMPANY_NAME: Final = "Bersama"
HEADER: Final = ("Bulan", "Unit", "Baris", "Dasar", "Mata uang", "Jumlah", "Bulan sebelumnya")
OWED_HEADER: Final = ("Unit", "Baris", "Nama", "Nomor", "Tanggal", "Hari lewat", "Rupiah")
AGES: Final = {
    "NOT_DUE": "Belum jatuh tempo",
    "D1_30": "Lewat 1-30 hari",
    "D31_60": "Lewat 31-60 hari",
    "D61_90": "Lewat 61-90 hari",
    "D90_PLUS": "Lewat lebih dari 90 hari",
    "ALL": "Semua tagihan klien",
}
_MONTH: Final = re.compile(r"20[0-9]{2}-(0[1-9]|1[0-2])")


@dataclass(frozen=True)
class _Seen:
    scope: Scope
    units: dict[uuid.UUID, BusinessUnitView]  # those with figures, by code
    every_unit: bool


def month_named(value: str | None, today: date) -> date:
    """The first day of ``YYYY-MM``, or of the running month: from the first month costs can have to this
    one."""

    def refuse(code: str) -> ValidationFailed:
        return ValidationFailed(field_errors=[FieldError(field="month", code=code)])

    if value is None:
        return month_of(today)
    if _MONTH.fullmatch(value) is None:
        raise refuse("invalid_month")
    month = date(int(value[:4]), int(value[5:]), 1)
    if month < FIRST_DAY:
        raise refuse("too_early")
    if month > today:
        raise refuse("future")
    return month


class FinanceReportService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def _seen(
        self, uow: UnitOfWork, principal: Principal, business_unit_id: uuid.UUID | None, report: str
    ) -> _Seen:
        scope = await scope_for(
            principal,
            Permission.FINANCE_READ,
            business_unit_id=business_unit_id,
            authorizer=self._authorizer,
            action=f"finance.report.{report}",
        )
        units = await units_by_id(uow, scope.units)
        return _Seen(
            scope=scope,
            units={
                key: unit for key, unit in units.items() if unit.code in STATEMENT and unit.code in CASH_FLOW
            },
            every_unit=scope.company,
        )

    async def statement(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        month: str | None = None,
        business_unit_id: uuid.UUID | None = None,
    ) -> results.Statement:
        seen = await self._seen(uow, principal, business_unit_id, "statement")
        today = jakarta_today(self._clock)
        span = Span(month_named(month, today))
        return await results.statement(
            uow.session,
            principal,
            seen.scope,
            seen.units,
            span,
            running=span.last_day >= today,
            locked=await is_locked(uow.session, span.month),
            every_unit=seen.every_unit,
        )

    async def cash_flow(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        month: str | None = None,
        business_unit_id: uuid.UUID | None = None,
    ) -> flows.CashFlow:
        seen = await self._seen(uow, principal, business_unit_id, "cash_flow")
        today = jakarta_today(self._clock)
        span = Span(month_named(month, today))
        return await flows.cash_flow(
            uow.session,
            principal,
            seen.scope,
            seen.units,
            span,
            running=span.last_day >= today,
            every_unit=seen.every_unit,
        )

    async def receivables(
        self, uow: UnitOfWork, principal: Principal, *, business_unit_id: uuid.UUID | None = None
    ) -> owed.Receivables:
        seen = await self._seen(uow, principal, business_unit_id, "receivables")
        return await owed.receivables(uow.session, principal, seen.units, jakarta_today(self._clock))

    async def sources(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        line: LineKey,
        month: str | None = None,
        business_unit_id: uuid.UUID | None = None,
        company: bool = False,
    ) -> Sources:
        """The rows a figure was added up from. ``company`` or a unit, not neither and not both."""
        action = "finance.report.sources"
        scope = await scope_for(
            principal,
            Permission.FINANCE_READ,
            business_unit_id=business_unit_id,
            company=company,
            authorizer=self._authorizer,
            action=action,
        )
        if company is (business_unit_id is not None):
            raise ValidationFailed(field_errors=[FieldError(field="business_unit_id", code="one_of")])
        units = await units_by_id(uow, scope.units)
        code = None if business_unit_id is None else units[business_unit_id].code
        found = line_of(code, line)
        if found is None:
            raise ValidationFailed(field_errors=[FieldError(field="line", code="not_in_this_unit")])
        await require_on(
            principal,
            business_unit_id,
            found.opens,
            resource_type=RESOURCE_TYPE,
            resource_id=line.value,
            authorizer=self._authorizer,
            action=action,
        )
        return await sources(
            uow.session, found, business_unit_id, month_named(month, jakarta_today(self._clock))
        )

    # ------------------------------------------------------------------ exports
    async def export_statement(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        month: str | None = None,
        business_unit_id: uuid.UUID | None = None,
    ) -> ReportCsv:
        page = await self.statement(uow, principal, month=month, business_unit_id=business_unit_id)
        name = month_text(page.month)
        rows: list[tuple[Cell, ...]] = []
        for unit in page.units:
            rows += [_figure(name, unit.unit.name, figure) for figure in unit.lines]
            basis = "Jumlah baris di atas" if unit.costs.recorded else "Biaya belum dicatat"
            if not unit.costs.previous_recorded:
                basis += "; biaya bulan sebelumnya belum dicatat"
            rows.append(_sum(name, unit.unit.name, "Hasil operasional", basis, unit.result))
            rows += _royalties(name, unit.unit.name, unit.royalties)
            rows += _waiting(name, unit.unit.name, unit.costs.waiting)
        if page.company is not None:
            rows.append(_figure(name, COMPANY_NAME, page.company.figure))
            rows += _waiting(name, COMPANY_NAME, page.company.costs.waiting)
        return self._export(uow, principal, business_unit_id, "statement", f"hasil-{name}", HEADER, rows)

    async def export_cash_flow(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        month: str | None = None,
        business_unit_id: uuid.UUID | None = None,
    ) -> ReportCsv:
        page = await self.cash_flow(uow, principal, month=month, business_unit_id=business_unit_id)
        name = month_text(page.month)
        rows: list[tuple[Cell, ...]] = []
        for unit in page.units:
            rows += [_figure(name, unit.unit.name, figure) for figure in unit.lines]
            rows += _flow(name, unit.unit.name, unit.flow)
            rows += _not_counted(name, unit.unit.name, unit.not_counted)
            if unit.unit.code == STOCK_UNIT_CODE:
                rows += _royalties(name, unit.unit.name, page.royalties_left_out)
        if page.company is not None:
            rows.append(_figure(name, COMPANY_NAME, page.company.figure))
            rows += _not_counted(name, COMPANY_NAME, page.company.not_counted)
        rows += _flow(name, "Semua" if page.every_unit else "Unit yang terlihat", page.total)
        return self._export(uow, principal, business_unit_id, "cash_flow", f"arus-kas-{name}", HEADER, rows)

    async def export_receivables(
        self, uow: UnitOfWork, principal: Principal, *, business_unit_id: uuid.UUID | None = None
    ) -> ReportCsv:
        page = await self.receivables(uow, principal, business_unit_id=business_unit_id)
        rows: list[tuple[Cell, ...]] = []
        if page.clients is not None:
            unit = page.clients.unit.name
            rows += [
                (unit, title, None, None, None, None, Decimal(page.clients.totals[age]))
                for age, title in AGES.items()
            ]
            rows += [
                (
                    unit,
                    AGES[row.bucket.value],
                    row.client_name,
                    row.number,
                    row.due_on,
                    row.days_overdue,
                    Decimal(row.outstanding),
                )
                for row in page.clients.rows or ()
            ]
        if page.kopi is not None:
            unit = page.kopi.unit.name
            rows.append((unit, "Semua bayar nanti", None, None, None, None, page.kopi.amount))
            rows += [
                (
                    unit,
                    "Bayar nanti",
                    order.customer_name,
                    order.number,
                    order.business_date,
                    (page.as_of - order.business_date).days,
                    order.owed,
                )
                for order in page.kopi.rows or ()
            ]
        return self._export(
            uow, principal, business_unit_id, "receivables", f"piutang-{page.as_of}", OWED_HEADER, rows
        )

    @staticmethod
    def _export(
        uow: UnitOfWork,
        principal: Principal,
        business_unit_id: uuid.UUID | None,
        report: str,
        name: str,
        header: Iterable[str],
        rows: list[tuple[Cell, ...]],
    ) -> ReportCsv:
        uow.record(
            AuditEvent(
                action="finance.report.exported",
                resource_type=RESOURCE_TYPE,
                resource_id=report,
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                business_unit_id=business_unit_id,
                metadata={"report": name, "rows": len(rows)},
            )
        )
        return ReportCsv(filename=f"{name}.csv", content=report_csv(tuple(header), rows), rows=len(rows))


# ---------------------------------------------------------------------- rows of the exports
def _figure(month: str, unit: str, figure: Figure) -> tuple[Cell, ...]:
    line = figure.line
    return (month, unit, line.title, line.basis, results.RUPIAH, figure.amount, figure.previous)


def _sum(month: str, unit: str, title: str, basis: str, amounts: Amounts) -> tuple[Cell, ...]:
    return (month, unit, title, basis, results.RUPIAH, amounts.amount, amounts.previous)


def _flow(month: str, unit: str, flow: flows.Flow) -> list[tuple[Cell, ...]]:
    return [
        _sum(month, unit, title, "Jumlah baris di atas", amounts)
        for title, amounts in (
            ("Uang masuk", flow.money_in),
            ("Uang keluar", flow.money_out),
            ("Selisih", flow.net),
        )
    ]


def _waiting(
    month: str, unit: str, waiting: results.Waiting, title: str = "Menunggu persetujuan"
) -> list[tuple[Cell, ...]]:
    if not waiting.count:
        return []
    named = f"{title} ({waiting.count} biaya)"
    return [(month, unit, named, "Belum dihitung", results.RUPIAH, waiting.amount, None)]


def _not_counted(month: str, unit: str, paid: flows.PaidNotCounted) -> list[tuple[Cell, ...]]:
    return [
        *_waiting(month, unit, paid.waiting, "Sudah dibayar, menunggu persetujuan"),
        *_waiting(month, unit, paid.declined, "Sudah dibayar, ditolak"),
    ]


def _royalties(month: str, unit: str, royalties: results.Royalties) -> list[tuple[Cell, ...]]:
    def exact(amount: Decimal | None) -> Cell:
        text = amount_text(amount)
        return None if text is None else Exact(text)

    return [
        *(
            (
                month,
                unit,
                "Royalti",
                "Tidak dijumlahkan",
                row.currency,
                exact(row.amount),
                exact(row.previous),
            )
            for row in royalties.amounts
        ),
        *(
            (
                month,
                unit,
                f"Royalti tanpa nilai bersih ({row.lines} baris)",
                "Nilai kotor, belum dihitung",
                row.currency,
                exact(row.gross),
                None,
            )
            for row in royalties.without_net
        ),
    ]
