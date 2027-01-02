"""Client Services reports and dashboard cards (docs/phase-4/DESIGN.md section 5.14; IMPLEMENTATION_PLAN.md
Task 14).

* **Receivables:** every ``ISSUED`` invoice of the unit that still asks for money (amount less cash and PPh 23
  of its ``VERIFIED`` payments), aged from its due date to ``as_of`` (Jakarta days): ``NOT_DUE`` until the due
  day itself, then ``D1_30``, ``D31_60``, ``D61_90`` and ``D90_PLUS``. ``VOID`` and ``CLOSED`` invoices are
  not receivables. ``as_of`` defaults to today in Jakarta and may be later, never earlier (400 ``as_of``
  ``BEFORE_TODAY``): balances are today's, so an earlier day would pass them off as that day's. Totals per
  age, per client and overall are SQL ``SUM``s.
* **Cash flow:** per month from ``from`` to ``to`` (at most 36, every month listed): cash and PPh 23 of
  ``VERIFIED`` payments by ``received_on`` (withholding without a bukti potong number apart), refunds
  ``COMPLETED`` by ``paid_on``, and net = cash in - refunds. Withheld tax is not cash and is not in net.
* **Quote pipeline:** the number of quotes and the sum of their current version's total per month of creation
  (Jakarta) and status; only groups that have quotes.
* **CSV:** UTF-8 with a BOM, every cell quoted; a text cell a spreadsheet would read as a formula (``= + - @``
  TAB or CR, after any leading spaces) gets a leading ``'``; money is whole rupiah. Each export is audited
  ``client.report.exported`` with the report, its range and row count, never the content.
* Reading needs ``clients.reports.read`` in the unit (``client.report.<report>`` on a denial) and the unit is
  Client Services (409 ``NOT_A_CLIENT_UNIT``).
* **Dashboard cards** (office overview): six counts, each shown only to holders of the permission that acts on
  it in the unit and ``None`` to everyone else.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import FieldError, ValidationFailed
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.numbering import jakarta_today
from app.domains.clients.pricing import rupiah_text
from app.domains.clients.quote_status import QuoteStatus
from app.domains.clients.units import require_client_unit
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal

MAX_MONTHS = 36
REPORT_RESOURCE = "client_report"
RECEIVABLES_HEADER = ("Klien", "Invoice", "Jatuh tempo", "Hari lewat", "Umur", "Sisa tagihan")
CASH_FLOW_HEADER = ("Bulan", "Uang masuk", "PPh 23 dipotong", "PPh 23 tanpa bukti potong", "Refund", "Neto")
PIPELINE_HEADER = ("Bulan", "Status", "Jumlah", "Nilai")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_BOM = "\ufeff"


@dataclass(frozen=True)
class Exact:
    """A number that is written as it is, such as an amount in another currency with its decimals."""

    text: str


Cell = str | Decimal | int | date | Exact | None


class AgeBucket(StrEnum):
    NOT_DUE = "NOT_DUE"
    D1_30 = "D1_30"
    D31_60 = "D31_60"
    D61_90 = "D61_90"
    D90_PLUS = "D90_PLUS"


class ReportName(StrEnum):
    RECEIVABLES = "receivables"
    CASH_FLOW = "cash_flow"
    QUOTE_PIPELINE = "quote_pipeline"


@dataclass(frozen=True)
class ReceivableRow:
    client_id: uuid.UUID
    client_name: str
    invoice_id: uuid.UUID
    number: str
    due_on: date
    days_overdue: int
    bucket: AgeBucket
    outstanding: str


@dataclass(frozen=True)
class ClientReceivable:
    client_id: uuid.UUID
    client_name: str
    outstanding: str


@dataclass(frozen=True)
class Receivables:
    as_of: date
    rows: list[ReceivableRow]
    totals: dict[str, str]  # per AgeBucket value, and "ALL"
    clients: list[ClientReceivable]


@dataclass(frozen=True)
class CashFlowRow:
    month: str
    cash_in: str
    withholding: str
    withholding_without_ref: str
    refunds: str
    net: str


@dataclass(frozen=True)
class CashFlow:
    from_month: str
    to_month: str
    rows: list[CashFlowRow]
    totals: CashFlowRow  # ``month`` is ""


@dataclass(frozen=True)
class PipelineRow:
    month: str
    status: QuoteStatus
    count: int
    total: str


@dataclass(frozen=True)
class Pipeline:
    from_month: str
    to_month: str
    rows: list[PipelineRow]


@dataclass(frozen=True)
class ReportCsv:
    filename: str
    content: bytes
    rows: int


@dataclass(frozen=True)
class ClientCards:
    """Counts for the office overview; ``None`` where the reader lacks the permission that acts on them."""

    quotes_pending_approval: int | None
    payments_pending_verification: int | None
    refunds_pending_approval: int | None
    withholding_refs_missing: int | None
    receivables_overdue: int | None
    milestones_overdue: int | None


# ---------------------------------------------------------------------- months
def month_label(month: date) -> str:
    return f"{month:%Y-%m}"


def _months_between(start: date, end: date) -> int:
    """The months from ``start`` to ``end``, both included."""
    return (end.year - start.year) * 12 + end.month - start.month + 1


def _next_month(month: date) -> date:
    return date(month.year + month.month // 12, month.month % 12 + 1, 1)


def _check_range(start: date, end: date) -> None:
    if end < start:
        raise ValidationFailed(field_errors=[FieldError(field="to", code="BEFORE_FROM")])
    if _months_between(start, end) > MAX_MONTHS:
        raise ValidationFailed(field_errors=[FieldError(field="to", code="RANGE_TOO_LONG")])


# ---------------------------------------------------------------------- SQL
# What an ISSUED invoice still asks for: its amount less cash and PPh 23 of its VERIFIED payments.
_RECEIVABLES = text(
    """
    WITH open_invoices AS (
        SELECT i.id, i.number, i.due_on, c.id AS client_id, c.display_name AS client_name,
               i.amount - COALESCE((
                   SELECT sum(p.cash_amount + p.withholding_amount) FROM app.client_payments p
                   WHERE p.invoice_id = i.id AND p.status = 'VERIFIED'
               ), 0) AS outstanding,
               greatest(CAST(:as_of AS date) - i.due_on, 0) AS days_overdue
        FROM app.client_invoices i
        JOIN app.client_projects pr ON pr.id = i.client_project_id
        JOIN app.clients c ON c.id = pr.client_id
        WHERE i.business_unit_id = :unit AND i.state = 'ISSUED'
    ), aged AS (
        SELECT *, CASE
                      WHEN days_overdue = 0 THEN 'NOT_DUE'
                      WHEN days_overdue <= 30 THEN 'D1_30'
                      WHEN days_overdue <= 60 THEN 'D31_60'
                      WHEN days_overdue <= 90 THEN 'D61_90'
                      ELSE 'D90_PLUS'
                  END AS bucket
        FROM open_invoices WHERE outstanding > 0
    )
    SELECT id, number, due_on, client_id, client_name, outstanding, days_overdue, bucket,
           sum(outstanding) OVER (PARTITION BY client_id) AS client_total,
           sum(outstanding) FILTER (WHERE bucket = 'NOT_DUE') OVER () AS not_due,
           sum(outstanding) FILTER (WHERE bucket = 'D1_30') OVER () AS d1_30,
           sum(outstanding) FILTER (WHERE bucket = 'D31_60') OVER () AS d31_60,
           sum(outstanding) FILTER (WHERE bucket = 'D61_90') OVER () AS d61_90,
           sum(outstanding) FILTER (WHERE bucket = 'D90_PLUS') OVER () AS d90_plus,
           sum(outstanding) OVER () AS everything
    FROM aged
    ORDER BY client_name, client_id, due_on, number
    """
)

_CASH_FLOW = text(
    """
    WITH months AS (
        SELECT CAST(m AS date) AS month
        FROM generate_series(CAST(:start AS date), CAST(:end AS date), interval '1 month') AS m
    ), paid AS (
        SELECT CAST(date_trunc('month', p.received_on) AS date) AS month,
               sum(p.cash_amount) AS cash_in,
               sum(p.withholding_amount) AS withholding,
               COALESCE(sum(p.withholding_amount) FILTER (WHERE p.withholding_ref IS NULL), 0) AS without_ref
        FROM app.client_payments p
        WHERE p.business_unit_id = :unit AND p.status = 'VERIFIED'
          AND p.received_on >= CAST(:start AS date) AND p.received_on < CAST(:after AS date)
        GROUP BY 1
    ), refunded AS (
        SELECT CAST(date_trunc('month', r.paid_on) AS date) AS month, sum(r.amount) AS refunds
        FROM app.client_refunds r
        WHERE r.business_unit_id = :unit AND r.status = 'COMPLETED'
          AND r.paid_on >= CAST(:start AS date) AND r.paid_on < CAST(:after AS date)
        GROUP BY 1
    ), flow AS (
        SELECT m.month,
               COALESCE(paid.cash_in, 0) AS cash_in,
               COALESCE(paid.withholding, 0) AS withholding,
               COALESCE(paid.without_ref, 0) AS without_ref,
               COALESCE(refunded.refunds, 0) AS refunds
        FROM months m
        LEFT JOIN paid ON paid.month = m.month
        LEFT JOIN refunded ON refunded.month = m.month
    )
    SELECT month, cash_in, withholding, without_ref, refunds, cash_in - refunds AS net,
           sum(cash_in) OVER () AS total_cash_in,
           sum(withholding) OVER () AS total_withholding,
           sum(without_ref) OVER () AS total_without_ref,
           sum(refunds) OVER () AS total_refunds,
           sum(cash_in - refunds) OVER () AS total_net
    FROM flow
    ORDER BY month
    """
)

_PIPELINE = text(
    """
    SELECT to_char(timezone('Asia/Jakarta', q.created_at), 'YYYY-MM') AS month, q.status,
           count(*) AS quotes, COALESCE(sum(v.total), 0) AS total
    FROM app.client_quotes q
    LEFT JOIN app.client_quote_versions v ON v.id = q.current_version_id
    WHERE q.business_unit_id = :unit
      AND timezone('Asia/Jakarta', q.created_at) >= CAST(CAST(:start AS date) AS timestamp)
      AND timezone('Asia/Jakarta', q.created_at) < CAST(CAST(:after AS date) AS timestamp)
    GROUP BY 1, 2
    ORDER BY 1, array_position(CAST(:order AS varchar[]), CAST(q.status AS varchar))
    """
)

_CARDS = text(
    """
    SELECT
        (SELECT count(*) FROM app.client_quotes
         WHERE business_unit_id = :unit AND status = 'PENDING_APPROVAL') AS quotes_pending_approval,
        (SELECT count(*) FROM app.client_payments
         WHERE business_unit_id = :unit AND status = 'PENDING_VERIFICATION') AS payments_pending_verification,
        (SELECT count(*) FROM app.client_refunds
         WHERE business_unit_id = :unit AND status = 'REQUESTED') AS refunds_pending_approval,
        (SELECT count(*) FROM app.client_payments
         WHERE business_unit_id = :unit AND status = 'VERIFIED' AND withholding_amount > 0
           AND withholding_ref IS NULL) AS withholding_refs_missing,
        (SELECT count(*) FROM app.client_invoices i
         WHERE i.business_unit_id = :unit AND i.state = 'ISSUED' AND i.due_on < CAST(:today AS date)
           AND i.amount > COALESCE((
               SELECT sum(p.cash_amount + p.withholding_amount) FROM app.client_payments p
               WHERE p.invoice_id = i.id AND p.status = 'VERIFIED'
           ), 0)) AS receivables_overdue,
        (SELECT count(*) FROM app.client_project_milestones m
         JOIN app.client_projects pr ON pr.id = m.client_project_id
         WHERE m.business_unit_id = :unit AND pr.lifecycle = 'OPEN' AND m.done_at IS NULL
           AND m.due_on < CAST(:today AS date)) AS milestones_overdue
    """
)

# Each card and the permission that acts on what it counts.
CARD_PERMISSIONS: dict[str, Permission] = {
    "quotes_pending_approval": Permission.CLIENTS_QUOTES_APPROVE,
    "payments_pending_verification": Permission.CLIENTS_PAYMENTS_VERIFY,
    "refunds_pending_approval": Permission.CLIENTS_REFUNDS_APPROVE,
    "withholding_refs_missing": Permission.CLIENTS_PAYMENTS_VERIFY,
    "receivables_overdue": Permission.CLIENTS_REPORTS_READ,
    "milestones_overdue": Permission.CLIENTS_SUMMARY_READ,
}


def _money(value: Decimal | None) -> str:
    return rupiah_text(Decimal(value or 0))


async def receivable_rows(session: AsyncSession, unit: uuid.UUID, as_of: date) -> Receivables:
    result = (await session.execute(_RECEIVABLES, {"unit": unit, "as_of": as_of})).all()
    rows = [
        ReceivableRow(
            client_id=row.client_id,
            client_name=row.client_name,
            invoice_id=row.id,
            number=row.number,
            due_on=row.due_on,
            days_overdue=int(row.days_overdue),
            bucket=AgeBucket(row.bucket),
            outstanding=_money(row.outstanding),
        )
        for row in result
    ]
    first = result[0] if result else None
    totals = {
        AgeBucket.NOT_DUE.value: _money(first.not_due if first else None),
        AgeBucket.D1_30.value: _money(first.d1_30 if first else None),
        AgeBucket.D31_60.value: _money(first.d31_60 if first else None),
        AgeBucket.D61_90.value: _money(first.d61_90 if first else None),
        AgeBucket.D90_PLUS.value: _money(first.d90_plus if first else None),
        "ALL": _money(first.everything if first else None),
    }
    clients: dict[uuid.UUID, ClientReceivable] = {}
    for row in result:
        clients.setdefault(
            row.client_id, ClientReceivable(row.client_id, row.client_name, _money(row.client_total))
        )
    return Receivables(as_of=as_of, rows=rows, totals=totals, clients=list(clients.values()))


async def cash_flow_rows(session: AsyncSession, unit: uuid.UUID, start: date, end: date) -> CashFlow:
    result = (
        await session.execute(
            _CASH_FLOW, {"unit": unit, "start": start, "end": end, "after": _next_month(end)}
        )
    ).all()
    rows = [
        CashFlowRow(
            month=month_label(row.month),
            cash_in=_money(row.cash_in),
            withholding=_money(row.withholding),
            withholding_without_ref=_money(row.without_ref),
            refunds=_money(row.refunds),
            net=_money(row.net),
        )
        for row in result
    ]
    last = result[-1]  # the range is never empty: every month from start to end is a row
    totals = CashFlowRow(
        month="",
        cash_in=_money(last.total_cash_in),
        withholding=_money(last.total_withholding),
        withholding_without_ref=_money(last.total_without_ref),
        refunds=_money(last.total_refunds),
        net=_money(last.total_net),
    )
    return CashFlow(from_month=month_label(start), to_month=month_label(end), rows=rows, totals=totals)


async def pipeline_rows(session: AsyncSession, unit: uuid.UUID, start: date, end: date) -> Pipeline:
    result = await session.execute(
        _PIPELINE,
        {
            "unit": unit,
            "start": start,
            "after": _next_month(end),
            "order": [status.value for status in QuoteStatus],
        },
    )
    rows = [
        PipelineRow(
            month=row.month, status=QuoteStatus(row.status), count=int(row.quotes), total=_money(row.total)
        )
        for row in result
    ]
    return Pipeline(from_month=month_label(start), to_month=month_label(end), rows=rows)


async def client_cards(
    session: AsyncSession, principal: Principal, unit: uuid.UUID, today: date
) -> ClientCards | None:
    """The cards of a Client Services ``unit`` for ``principal``, or ``None`` when no card is theirs."""
    shown = {
        card: principal.can_in_business_unit(permission, unit)
        for card, permission in CARD_PERMISSIONS.items()
    }
    if not any(shown.values()):
        return None
    counts = (await session.execute(_CARDS, {"unit": unit, "today": today})).one()._mapping
    values = {card: int(counts[card]) if visible else None for card, visible in shown.items()}
    return ClientCards(**values)


# ---------------------------------------------------------------------- CSV
def _cell(value: Cell) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return f"'{value}" if value.lstrip(" ").startswith(_FORMULA_PREFIXES) else value
    if isinstance(value, Exact):
        return value.text
    if isinstance(value, Decimal):
        return rupiah_text(value)
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def report_csv(header: Sequence[str], rows: Iterable[Sequence[Cell]]) -> bytes:
    buffer = io.StringIO(newline="")
    buffer.write(_BOM)
    writer = csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow([_cell(name) for name in header])
    for row in rows:
        writer.writerow([_cell(value) for value in row])
    return buffer.getvalue().encode("utf-8")


# ---------------------------------------------------------------------- service
class ReportService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def _scope(
        self, uow: UnitOfWork, principal: Principal, unit: uuid.UUID, report: ReportName
    ) -> None:
        await self._authorizer.units_for(
            principal, Permission.CLIENTS_REPORTS_READ, unit, action=f"client.report.{report.value}"
        )
        await require_client_unit(uow.session, unit)

    async def receivables(
        self, uow: UnitOfWork, principal: Principal, *, business_unit_id: uuid.UUID, as_of: date | None
    ) -> Receivables:
        await self._scope(uow, principal, business_unit_id, ReportName.RECEIVABLES)
        today = jakarta_today(self._clock)
        if as_of is not None and as_of < today:
            raise ValidationFailed(field_errors=[FieldError(field="as_of", code="BEFORE_TODAY")])
        return await receivable_rows(uow.session, business_unit_id, as_of or today)

    async def cash_flow(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID,
        from_month: date,
        to_month: date,
    ) -> CashFlow:
        await self._scope(uow, principal, business_unit_id, ReportName.CASH_FLOW)
        _check_range(from_month, to_month)
        return await cash_flow_rows(uow.session, business_unit_id, from_month, to_month)

    async def quote_pipeline(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID,
        from_month: date,
        to_month: date,
    ) -> Pipeline:
        await self._scope(uow, principal, business_unit_id, ReportName.QUOTE_PIPELINE)
        _check_range(from_month, to_month)
        return await pipeline_rows(uow.session, business_unit_id, from_month, to_month)

    # ------------------------------------------------------------------ exports
    async def export_receivables(
        self, uow: UnitOfWork, principal: Principal, *, business_unit_id: uuid.UUID, as_of: date | None
    ) -> ReportCsv:
        report = await self.receivables(uow, principal, business_unit_id=business_unit_id, as_of=as_of)
        content = report_csv(
            RECEIVABLES_HEADER,
            (
                (
                    row.client_name,
                    row.number,
                    row.due_on,
                    row.days_overdue,
                    row.bucket.value,
                    Decimal(row.outstanding),
                )
                for row in report.rows
            ),
        )
        day = report.as_of.isoformat()
        self._exported(
            uow, principal, business_unit_id, ReportName.RECEIVABLES, {"as_of": day}, len(report.rows)
        )
        return ReportCsv(filename=f"piutang-{day}.csv", content=content, rows=len(report.rows))

    async def export_cash_flow(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID,
        from_month: date,
        to_month: date,
    ) -> ReportCsv:
        report = await self.cash_flow(
            uow, principal, business_unit_id=business_unit_id, from_month=from_month, to_month=to_month
        )
        content = report_csv(
            CASH_FLOW_HEADER,
            (
                (
                    row.month,
                    Decimal(row.cash_in),
                    Decimal(row.withholding),
                    Decimal(row.withholding_without_ref),
                    Decimal(row.refunds),
                    Decimal(row.net),
                )
                for row in report.rows
            ),
        )
        span = {"from": report.from_month, "to": report.to_month}
        self._exported(uow, principal, business_unit_id, ReportName.CASH_FLOW, span, len(report.rows))
        return ReportCsv(
            filename=f"arus-kas-{report.from_month}-{report.to_month}.csv",
            content=content,
            rows=len(report.rows),
        )

    async def export_pipeline(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID,
        from_month: date,
        to_month: date,
    ) -> ReportCsv:
        report = await self.quote_pipeline(
            uow, principal, business_unit_id=business_unit_id, from_month=from_month, to_month=to_month
        )
        content = report_csv(
            PIPELINE_HEADER,
            ((row.month, row.status.value, row.count, Decimal(row.total)) for row in report.rows),
        )
        span = {"from": report.from_month, "to": report.to_month}
        self._exported(uow, principal, business_unit_id, ReportName.QUOTE_PIPELINE, span, len(report.rows))
        return ReportCsv(
            filename=f"pipeline-{report.from_month}-{report.to_month}.csv",
            content=content,
            rows=len(report.rows),
        )

    @staticmethod
    def _exported(
        uow: UnitOfWork,
        principal: Principal,
        unit: uuid.UUID,
        report: ReportName,
        span: dict[str, str],
        rows: int,
    ) -> None:
        uow.record(
            AuditEvent(
                action="client.report.exported",
                resource_type=REPORT_RESOURCE,
                resource_id=str(unit),
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                business_unit_id=unit,
                metadata={"report": report.value, **span, "rows": rows},
            )
        )
