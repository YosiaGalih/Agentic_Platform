"""Royalty import states, the approval hash, duplicates and matching (docs/phase-3/DESIGN.md section 5.8).

Every figure here comes from SQL over the stored lines, never from a model or from the browser:

* ``line_counts`` counts the lines per parse status; ``totals`` sums gross, withholding and net of the ``OK``
  lines per currency (a column with no value in a currency stays ``null``, it is not ``0``).
* A line is a duplicate when an ``OK`` line of another ``POSTED`` import of the same unit and marketplace has
  its transaction reference (when the line has one) or else its line hash.
* The approval hash is the SHA-256 of the canonical JSON of the import id, the file's SHA-256, the counts and
  the totals: what the approver saw is what is posted.
* Postings of one unit and marketplace hold one advisory lock, so two imports carrying the same line cannot
  both post it.
* Once posted, each ``OK`` line is matched to an ``ACCEPTED`` or ``REMOVED`` submission of the same unit and
  marketplace by the marketplace's asset id, or, for a line with only a filename, by the package filename when
  exactly one submission has it; anything else is ``UNMATCHED``.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, and_, case, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.errors import Conflict
from app.domains.agents.canonical import payload_hash
from app.infrastructure.models import RoyaltyImport, RoyaltyLine, StockSubmission


class ImportStatus(StrEnum):
    PREVIEW = "PREVIEW"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    POSTED = "POSTED"
    VOIDED = "VOIDED"
    DISCARDED = "DISCARDED"


class ImportKind(StrEnum):
    CSV = "CSV"
    MANUAL = "MANUAL"


class ParseStatus(StrEnum):
    OK = "OK"
    ERROR = "ERROR"
    DUPLICATE = "DUPLICATE"
    SKIPPED = "SKIPPED"


class MatchStatus(StrEnum):
    MATCHED = "MATCHED"
    UNMATCHED = "UNMATCHED"
    MANUAL = "MANUAL"


# Submissions a royalty can be paid for: on sale now, or on sale before it was taken down.
MATCHABLE_SUBMISSIONS = frozenset({"ACCEPTED", "REMOVED"})

_TRANSITIONS: dict[ImportStatus, frozenset[ImportStatus]] = {
    ImportStatus.PREVIEW: frozenset({ImportStatus.PENDING_APPROVAL, ImportStatus.DISCARDED}),
    ImportStatus.PENDING_APPROVAL: frozenset(
        {ImportStatus.POSTED, ImportStatus.PREVIEW, ImportStatus.DISCARDED}
    ),
    ImportStatus.POSTED: frozenset({ImportStatus.VOIDED}),
}
_SCALE = Decimal("0.0001")


def require_import_transition(current: ImportStatus, target: ImportStatus) -> None:
    if target not in _TRANSITIONS.get(current, frozenset()):
        raise Conflict(
            f"An import that is {current.value} cannot become {target.value}.",
            code="INVALID_IMPORT_TRANSITION",
        )


def posting_lock_key(business_unit_id: uuid.UUID, platform_key: str) -> str:
    """The advisory lock postings of one unit and marketplace take (``hashtextextended(key, 0)``)."""
    return f"royalty-posting:{business_unit_id}:{platform_key}"


async def lock_postings(session: AsyncSession, business_unit_id: uuid.UUID, platform_key: str) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": posting_lock_key(business_unit_id, platform_key)},
    )


def amount_text(value: Decimal | None) -> str | None:
    return None if value is None else str(value.quantize(_SCALE))


def approval_hash(
    import_id: uuid.UUID, file_sha256: str | None, counts: dict[str, int], totals: dict[str, Any]
) -> str:
    return payload_hash(
        {"import_id": str(import_id), "file_sha256": file_sha256, "counts": counts, "totals": totals}
    )


async def line_counts(session: AsyncSession, import_id: uuid.UUID) -> dict[str, int]:
    rows = await session.execute(
        select(RoyaltyLine.parse_status, func.count())
        .where(RoyaltyLine.import_id == import_id)
        .group_by(RoyaltyLine.parse_status)
    )
    counts = dict.fromkeys((status.value for status in ParseStatus), 0)
    for status, count in rows:
        counts[status] = count
    return counts


async def line_totals(session: AsyncSession, import_id: uuid.UUID) -> dict[str, dict[str, str | None]]:
    """Gross, withholding and net of the ``OK`` lines per currency, as 4-decimal strings."""
    rows = await session.execute(
        select(
            RoyaltyLine.currency,
            func.sum(RoyaltyLine.gross_amount),
            func.sum(RoyaltyLine.withholding_amount),
            func.sum(RoyaltyLine.net_amount),
        )
        .where(RoyaltyLine.import_id == import_id, RoyaltyLine.parse_status == ParseStatus.OK.value)
        .group_by(RoyaltyLine.currency)
        .order_by(RoyaltyLine.currency)
    )
    return {
        str(currency): {
            "gross": amount_text(gross),
            "withholding": amount_text(withholding),
            "net": amount_text(net),
        }
        for currency, gross, withholding, net in rows
    }


def _already_posted(platform_key: str) -> ColumnElement[bool]:
    """True for a line (``RoyaltyLine``, correlated) that an ``OK`` line of another posted import carries."""
    other = aliased(RoyaltyLine)
    posted = aliased(RoyaltyImport)
    return (
        select(other.id)
        .join(posted, posted.id == other.import_id)
        .where(
            other.business_unit_id == RoyaltyLine.business_unit_id,
            other.import_id != RoyaltyLine.import_id,
            other.parse_status == ParseStatus.OK.value,
            posted.status == ImportStatus.POSTED.value,
            posted.platform_key == platform_key,
            or_(
                and_(
                    RoyaltyLine.transaction_ref.is_not(None),
                    other.transaction_ref == RoyaltyLine.transaction_ref,
                ),
                and_(RoyaltyLine.transaction_ref.is_(None), other.line_hash == RoyaltyLine.line_hash),
            ),
        )
        .correlate(RoyaltyLine)
        .exists()
    )


async def mark_duplicates(session: AsyncSession, royalty_import: RoyaltyImport) -> None:
    """Re-checks the ``OK``/``DUPLICATE`` lines of an import in preview against the posted imports."""
    duplicate = _already_posted(royalty_import.platform_key)
    await session.execute(
        update(RoyaltyLine)
        .where(
            RoyaltyLine.import_id == royalty_import.id,
            RoyaltyLine.parse_status.in_((ParseStatus.OK.value, ParseStatus.DUPLICATE.value)),
        )
        .values(parse_status=case((duplicate, ParseStatus.DUPLICATE.value), else_=ParseStatus.OK.value))
        .execution_options(synchronize_session=False)
    )


async def duplicates_changed(session: AsyncSession, royalty_import: RoyaltyImport) -> bool:
    """True when a line's duplicate flag no longer matches the posted imports (one posted or was voided since
    the posting was requested)."""
    duplicate = _already_posted(royalty_import.platform_key)
    stale = await session.scalar(
        select(func.count())
        .select_from(RoyaltyLine)
        .where(
            RoyaltyLine.import_id == royalty_import.id,
            or_(
                and_(RoyaltyLine.parse_status == ParseStatus.OK.value, duplicate),
                and_(RoyaltyLine.parse_status == ParseStatus.DUPLICATE.value, ~duplicate),
            ),
        )
    )
    return bool(stale)


async def match_lines(session: AsyncSession, royalty_import: RoyaltyImport) -> dict[str, int]:
    """Matches the ``OK`` lines of a just-posted import; returns the number of lines per match status."""
    ok_lines = (RoyaltyLine.import_id == royalty_import.id, RoyaltyLine.parse_status == ParseStatus.OK.value)
    matchable = (
        StockSubmission.business_unit_id == royalty_import.business_unit_id,
        StockSubmission.platform_key == royalty_import.platform_key,
        StockSubmission.status.in_(MATCHABLE_SUBMISSIONS),
    )
    await session.execute(
        update(RoyaltyLine)
        .where(*ok_lines)
        .values(match_status=MatchStatus.UNMATCHED.value, submission_id=None)
        .execution_options(synchronize_session=False)
    )
    await session.execute(
        update(RoyaltyLine)
        .where(
            *ok_lines,
            *matchable,
            RoyaltyLine.external_asset_id.is_not(None),
            StockSubmission.external_asset_id == RoyaltyLine.external_asset_id,
        )
        .values(submission_id=StockSubmission.id, match_status=MatchStatus.MATCHED.value)
        .execution_options(synchronize_session=False)
    )
    filename = func.lower(StockSubmission.package_filename)
    only_one = (
        select(filename.label("filename"), func.array_agg(StockSubmission.id)[1].label("submission_id"))
        .where(*matchable)
        .group_by(filename)
        .having(func.count() == 1)
        .subquery()
    )
    await session.execute(
        update(RoyaltyLine)
        .where(
            *ok_lines,
            RoyaltyLine.external_asset_id.is_(None),
            func.lower(RoyaltyLine.filename) == only_one.c.filename,
        )
        .values(submission_id=only_one.c.submission_id, match_status=MatchStatus.MATCHED.value)
        .execution_options(synchronize_session=False)
    )
    rows = await session.execute(
        select(RoyaltyLine.match_status, func.count()).where(*ok_lines).group_by(RoyaltyLine.match_status)
    )
    return {str(status): count for status, count in rows}
