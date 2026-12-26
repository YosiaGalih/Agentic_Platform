"""Performance of posted royalties (docs/phase-3/DESIGN.md section 5.9).

* Only ``OK`` lines of ``POSTED`` imports of one Stock Video unit count, by the month of the line's date, from
  ``from`` to ``to`` (both months included, at most 36). Each group's totals are SQL ``SUM``s per currency:
  gross, withholding and net stay separate columns, ``null`` when no line of the group carries that column;
  currencies are never added together.
* Groups: ``item`` (the matched submission's item, named by its asset's title), ``platform``, ``category``
  (the first category the submission's pinned metadata version gives its marketplace; a matched item without
  one is key ``""``, "Tanpa kategori") and ``month``. Unmatched lines are key ``null``, "Belum dicocokkan",
  listed last.
* The CSV (UTF-8 with a BOM, every cell quoted) puts ``'`` before a text cell that starts with
  ``= + - @ TAB CR``; amounts are 4-decimal numbers written as they are. Each export is audited
  ``stock.report.exported`` with the grouping, range and row count, never the content.
* An item's detail shows its posted royalties per currency (all months) and the posting and voiding of the
  imports that carry its lines.
* Reading needs ``stock.royalties.read`` in the unit.
"""

from __future__ import annotations

import csv
import io
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Select,
    SQLColumnExpression,
    String,
    case,
    cast,
    func,
    null,
    select,
    true,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import FieldError, ValidationFailed
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.stock.royalties.posting import ImportStatus, ParseStatus, amount_text
from app.domains.stock.rules.base import PlatformKey
from app.domains.stock.units import require_stock_unit
from app.infrastructure.models import (
    Asset,
    RoyaltyImport,
    RoyaltyLine,
    StockItem,
    StockMetadataVersion,
    StockSubmission,
)

MAX_MONTHS = 36
UNMATCHED_LABEL = "Belum dicocokkan"
NO_CATEGORY_LABEL = "Tanpa kategori"
PLATFORM_NAMES = {
    PlatformKey.ADOBE_STOCK.value: "Adobe Stock",
    PlatformKey.SHUTTERSTOCK.value: "Shutterstock",
}
CSV_HEADER = ("Kunci", "Nama", "Mata uang", "Bruto", "Potongan", "Neto", "Unit", "Baris")
REPORT_RESOURCE = "stock_report"
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_AMOUNT = re.compile(r"-?[0-9]+\.[0-9]{4}")
_BOM = "\ufeff"


class GroupBy(StrEnum):
    ITEM = "item"
    PLATFORM = "platform"
    CATEGORY = "category"
    MONTH = "month"


@dataclass(frozen=True)
class ReportRow:
    key: str | None
    label: str
    currency: str
    gross: str | None
    withholding: str | None
    net: str | None
    units: int
    lines: int


@dataclass(frozen=True)
class ItemRoyalty:
    currency: str
    gross: str | None
    withholding: str | None
    net: str | None
    units: int
    lines: int


@dataclass(frozen=True)
class RoyaltyStep:
    """An import that carries the item's lines was posted (or voided) at ``at`` by ``by``."""

    at: datetime
    voided: bool
    by: uuid.UUID
    import_id: uuid.UUID
    platform_key: str
    lines: int


@dataclass(frozen=True)
class ReportCsv:
    filename: str
    content: bytes


# ---------------------------------------------------------------------- months
def month_label(month: date) -> str:
    return f"{month:%Y-%m}"


def months_between(start: date, end: date) -> int:
    """The months from ``start`` to ``end``, both included."""
    return (end.year - start.year) * 12 + end.month - start.month + 1


def _next_month(month: date) -> date:
    return date(month.year + month.month // 12, month.month % 12 + 1, 1)


def check_range(start: date, end: date) -> None:
    if end < start:
        raise ValidationFailed(field_errors=[FieldError(field="to", code="BEFORE_FROM")])
    if months_between(start, end) > MAX_MONTHS:
        raise ValidationFailed(field_errors=[FieldError(field="to", code="RANGE_TOO_LONG")])


# ---------------------------------------------------------------------- SQL
def _counted_lines(unit: uuid.UUID) -> list[ColumnElement[bool]]:
    """``OK`` lines of posted imports of the unit."""
    return [
        RoyaltyLine.business_unit_id == unit,
        RoyaltyImport.business_unit_id == unit,
        RoyaltyImport.status == ImportStatus.POSTED.value,
        RoyaltyLine.parse_status == ParseStatus.OK.value,
    ]


def _category() -> ColumnElement[Any]:
    """The first category the pinned metadata version gives the submission's marketplace, or null."""
    entry = StockMetadataVersion.categories[StockSubmission.platform_key]
    kind = func.jsonb_typeof(entry)
    return case((kind == "string", entry.astext), (kind == "array", entry[0].astext), else_=null())


def _grouping(
    group_by: GroupBy,
) -> tuple[SQLColumnExpression[Any], SQLColumnExpression[Any], SQLColumnExpression[Any]]:
    """(key, matched, title) of a line for ``group_by``; ``matched`` and ``title`` only split the item and
    category groups."""
    matched = RoyaltyLine.submission_id.is_not(None)
    no_title = cast(null(), String)
    if group_by is GroupBy.ITEM:
        return cast(StockSubmission.item_id, String), matched, Asset.title
    if group_by is GroupBy.CATEGORY:
        return _category(), matched, no_title
    if group_by is GroupBy.PLATFORM:
        return RoyaltyImport.platform_key, true(), no_title
    return func.to_char(RoyaltyLine.period_date, "YYYY-MM"), true(), no_title


def _sums(lines: Select[Any], *groups: str) -> Select[Any]:
    """Totals of the subquery ``lines`` per ``groups`` and currency."""
    inner = lines.subquery()
    columns = [inner.c[name] for name in (*groups, "currency")]
    return select(
        *columns,
        func.sum(inner.c.gross),
        func.sum(inner.c.withholding),
        func.sum(inner.c.net),
        func.coalesce(func.sum(inner.c.units), 0),
        func.count(),
    ).group_by(*columns)


def _line_amounts() -> list[ColumnElement[Any]]:
    return [
        RoyaltyLine.currency.label("currency"),
        RoyaltyLine.gross_amount.label("gross"),
        RoyaltyLine.withholding_amount.label("withholding"),
        RoyaltyLine.net_amount.label("net"),
        RoyaltyLine.units.label("units"),
    ]


def _joined(statement: Select[Any]) -> Select[Any]:
    return (
        statement.select_from(RoyaltyLine)
        .join(RoyaltyImport, RoyaltyImport.id == RoyaltyLine.import_id)
        .outerjoin(StockSubmission, StockSubmission.id == RoyaltyLine.submission_id)
        .outerjoin(StockItem, StockItem.id == StockSubmission.item_id)
        .outerjoin(Asset, Asset.id == StockItem.asset_id)
        .outerjoin(StockMetadataVersion, StockMetadataVersion.id == StockSubmission.metadata_version_id)
    )


def _row_label(
    group_by: GroupBy, key: str | None, matched: bool, title: str | None
) -> tuple[str | None, str]:
    if not matched:
        return None, UNMATCHED_LABEL
    if group_by is GroupBy.ITEM:
        return key, title or ""
    if group_by is GroupBy.CATEGORY:
        return (key, key) if key else ("", NO_CATEGORY_LABEL)
    if group_by is GroupBy.PLATFORM:
        return key, PLATFORM_NAMES.get(key or "", key or "")
    return key, key or ""


async def performance_rows(
    session: AsyncSession, unit: uuid.UUID, start: date, end: date, group_by: GroupBy
) -> list[ReportRow]:
    key, matched, title = _grouping(group_by)
    lines = _joined(
        select(key.label("key"), matched.label("matched"), title.label("title"), *_line_amounts())
    ).where(
        *_counted_lines(unit),
        RoyaltyLine.period_date >= start,
        RoyaltyLine.period_date < _next_month(end),
    )
    rows = []
    for key_value, matched_value, title_value, currency, gross, withholding, net, units, count in (
        await session.execute(_sums(lines, "key", "matched", "title"))
    ).all():
        row_key, label = _row_label(group_by, key_value, bool(matched_value), title_value)
        rows.append(
            ReportRow(
                key=row_key,
                label=label,
                currency=str(currency),
                gross=amount_text(gross),
                withholding=amount_text(withholding),
                net=amount_text(net),
                units=int(units),
                lines=int(count),
            )
        )
    return sorted(rows, key=lambda row: (row.key is None, row.label.casefold(), row.key or "", row.currency))


async def item_royalties(session: AsyncSession, item: StockItem) -> list[ItemRoyalty]:
    """The item's posted royalties per currency, all months."""
    lines = _joined(select(*_line_amounts())).where(
        *_counted_lines(item.business_unit_id), StockSubmission.item_id == item.id
    )
    totals = [
        ItemRoyalty(
            currency=str(currency),
            gross=amount_text(gross),
            withholding=amount_text(withholding),
            net=amount_text(net),
            units=int(units),
            lines=int(count),
        )
        for currency, gross, withholding, net, units, count in (await session.execute(_sums(lines))).all()
    ]
    return sorted(totals, key=lambda total: total.currency)


async def item_royalty_steps(session: AsyncSession, item: StockItem) -> list[RoyaltyStep]:
    """The posting, and the voiding, of every import with an ``OK`` line matched to the item."""
    rows = (
        await session.execute(
            select(
                RoyaltyImport.id,
                RoyaltyImport.platform_key,
                RoyaltyImport.approved_by,
                RoyaltyImport.approved_at,
                RoyaltyImport.voided_by,
                RoyaltyImport.voided_at,
                func.count(RoyaltyLine.id),
            )
            .join(RoyaltyLine, RoyaltyLine.import_id == RoyaltyImport.id)
            .join(StockSubmission, StockSubmission.id == RoyaltyLine.submission_id)
            .where(
                RoyaltyImport.business_unit_id == item.business_unit_id,
                RoyaltyImport.status.in_([ImportStatus.POSTED.value, ImportStatus.VOIDED.value]),
                RoyaltyLine.parse_status == ParseStatus.OK.value,
                StockSubmission.item_id == item.id,
            )
            .group_by(RoyaltyImport.id)
        )
    ).all()
    steps = []
    for import_id, platform_key, approved_by, approved_at, voided_by, voided_at, count in rows:
        # Posted and voided imports carry their approver and time (ck_royalty_imports_posted).
        if approved_by is not None and approved_at is not None:
            steps.append(RoyaltyStep(approved_at, False, approved_by, import_id, platform_key, int(count)))
        if voided_by is not None and voided_at is not None:
            steps.append(RoyaltyStep(voided_at, True, voided_by, import_id, platform_key, int(count)))
    return sorted(steps, key=lambda step: (step.at, step.voided, str(step.import_id)))


# ---------------------------------------------------------------------- CSV
def _text_cell(value: str | None) -> str:
    if value is None:
        return ""
    return f"'{value}" if value.startswith(_FORMULA_PREFIXES) else value


def _amount_cell(value: str | None) -> str:
    if value is None:
        return ""
    if not _AMOUNT.fullmatch(value):
        raise ValueError("a report amount is not a 4-decimal number")
    return value


def report_csv(rows: Sequence[ReportRow]) -> bytes:
    buffer = io.StringIO(newline="")
    buffer.write(_BOM)
    writer = csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(CSV_HEADER)
    for row in rows:
        writer.writerow(
            [
                _text_cell(row.key),
                _text_cell(row.label),
                _text_cell(row.currency),
                _amount_cell(row.gross),
                _amount_cell(row.withholding),
                _amount_cell(row.net),
                str(row.units),
                str(row.lines),
            ]
        )
    return buffer.getvalue().encode("utf-8")


# ---------------------------------------------------------------------- service
class ReportService:
    def __init__(self, *, authorizer: Authorizer) -> None:
        self._authorizer = authorizer

    async def performance(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID,
        from_month: date,
        to_month: date,
        group_by: GroupBy,
    ) -> list[ReportRow]:
        await self._authorizer.units_for(
            principal, Permission.STOCK_ROYALTIES_READ, business_unit_id, action="stock.report.performance"
        )
        await require_stock_unit(uow.session, business_unit_id)
        check_range(from_month, to_month)
        return await performance_rows(uow.session, business_unit_id, from_month, to_month, group_by)

    async def last_posted_at(
        self, uow: UnitOfWork, principal: Principal, *, business_unit_id: uuid.UUID
    ) -> datetime | None:
        """When royalties were last posted: the report knows nothing newer. Voided imports do not count."""
        await self._authorizer.units_for(
            principal, Permission.STOCK_ROYALTIES_READ, business_unit_id, action="stock.report.performance"
        )
        await require_stock_unit(uow.session, business_unit_id)
        newest = select(func.max(RoyaltyImport.approved_at)).where(
            RoyaltyImport.business_unit_id == business_unit_id,
            RoyaltyImport.status == ImportStatus.POSTED.value,
        )
        return (await uow.session.execute(newest)).scalar_one()

    async def export_csv(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID,
        from_month: date,
        to_month: date,
        group_by: GroupBy,
    ) -> ReportCsv:
        rows = await self.performance(
            uow,
            principal,
            business_unit_id=business_unit_id,
            from_month=from_month,
            to_month=to_month,
            group_by=group_by,
        )
        content = report_csv(rows)
        start, end = month_label(from_month), month_label(to_month)
        uow.record(
            AuditEvent(
                action="stock.report.exported",
                resource_type=REPORT_RESOURCE,
                resource_id=str(business_unit_id),
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                business_unit_id=business_unit_id,
                metadata={"group_by": group_by.value, "from": start, "to": end, "rows": len(rows)},
            )
        )
        return ReportCsv(filename=f"performa-{group_by.value}-{start}-{end}.csv", content=content)
