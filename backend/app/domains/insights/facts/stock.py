"""Stock video: clips not submitted or not uploaded, submissions without a decision, rejections left open, and
best sellers. ``today`` is the Jakarta date.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import date, datetime
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.clients.numbering import JAKARTA
from app.domains.insights.rules import (
    BEST_SELLERS,
    BestSellerFact,
    ReadyItemFact,
    RejectedFact,
    ReviewFact,
    UnsentFact,
)
from app.domains.stock.best_sellers import best_sellers
from app.domains.stock.reports import PLATFORM_NAMES
from app.domains.stock.rights import AssetRights, GateFacts, Origin, gate

# Attested facts, a person's metadata, and nothing on a marketplace that is switched on. A withdrawn or
# declined request brings the clip back, from that moment.
_UNSUBMITTED = text(
    """
    WITH enabled AS (
        SELECT platform_key FROM app.stock_platforms WHERE business_unit_id = :unit AND is_enabled
    )
    SELECT i.id, i.origin, i.asset_version_id, v.title, a.source, a.rights_status,
           a.archived_at IS NOT NULL AS archived,
           greatest(v.created_at, i.facts_updated_at, a.rights_decided_at, (
               SELECT max(s.updated_at) FROM app.stock_submissions s
               WHERE s.item_id = i.id AND s.status IN ('DECLINED', 'WITHDRAWN')
           )) AS ready_at
    FROM app.stock_items i
    JOIN app.stock_metadata_versions v ON v.id = i.current_metadata_version_id
    JOIN app.assets a ON a.id = i.asset_id
    WHERE i.business_unit_id = :unit AND i.status = 'ACTIVE' AND i.facts_updated_at IS NOT NULL
      AND EXISTS (SELECT 1 FROM enabled)
      AND NOT EXISTS (
          SELECT 1 FROM app.stock_submissions s
          WHERE s.item_id = i.id AND s.platform_key IN (SELECT platform_key FROM enabled)
            AND s.status NOT IN ('DECLINED', 'WITHDRAWN')
      )
    ORDER BY i.id
    """
)

_IDS = bindparam("versions", type_=ARRAY(UUID(as_uuid=True)))
_LAST_DECISIONS = text(
    """
    SELECT DISTINCT ON (version_id) version_id, decision, created_at FROM app.review_decisions
    WHERE business_unit_id = :unit AND version_id = ANY(:versions)
    ORDER BY version_id, created_at DESC, id DESC
    """
).bindparams(_IDS)
_RENDER_INPUTS = text(
    """
    SELECT n.output_version_id, a.id AS asset_id, a.source, a.rights_status,
           a.archived_at IS NOT NULL AS archived, a.rights_decided_at
    FROM app.version_inputs n
    LEFT JOIN app.assets a ON a.id = n.input_asset_id
    WHERE n.business_unit_id = :unit AND n.output_version_id = ANY(:versions)
    """
).bindparams(_IDS)

# Asked for or approved, but nobody uploaded it. A marketplace that is switched off takes no uploads.
_UNSENT = text(
    """
    SELECT s.id, s.item_id, s.platform_key, v.title, s.status = 'APPROVED_TO_SUBMIT' AS approved,
           coalesce(s.approved_at, s.requested_at) AS since
    FROM app.stock_submissions s
    JOIN app.stock_items i ON i.id = s.item_id AND i.status = 'ACTIVE'
    JOIN app.stock_platforms p
      ON p.business_unit_id = :unit AND p.platform_key = s.platform_key AND p.is_enabled
    JOIN app.stock_metadata_versions v ON v.id = s.metadata_version_id
    WHERE s.business_unit_id = :unit AND s.status IN ('READY_FOR_APPROVAL', 'APPROVED_TO_SUBMIT')
    ORDER BY since, s.id
    """
)

_UNDECIDED = text(
    """
    SELECT s.id, s.item_id, s.platform_key, s.submitted_at, v.title
    FROM app.stock_submissions s
    JOIN app.stock_metadata_versions v ON v.id = s.metadata_version_id
    WHERE s.business_unit_id = :unit AND s.status IN ('SUBMITTED', 'UNDER_REVIEW')
      AND s.submitted_at IS NOT NULL
    ORDER BY s.submitted_at, s.id
    """
)

# The last real try per clip and marketplace; a request that was declined or withdrawn is not a new try.
_REJECTED = text(
    """
    SELECT last.id, last.item_id, last.platform_key, v.title, t.created_at AS rejected_at
    FROM (
        SELECT DISTINCT ON (s.item_id, s.platform_key) s.id, s.item_id, s.platform_key, s.status,
               s.metadata_version_id
        FROM app.stock_submissions s
        WHERE s.business_unit_id = :unit AND s.status NOT IN ('DECLINED', 'WITHDRAWN')
        ORDER BY s.item_id, s.platform_key, s.requested_at DESC, s.id DESC
    ) last
    JOIN app.stock_items i ON i.id = last.item_id AND i.status = 'ACTIVE'
    JOIN app.stock_platforms p
      ON p.business_unit_id = :unit AND p.platform_key = last.platform_key AND p.is_enabled
    JOIN app.stock_metadata_versions v ON v.id = last.metadata_version_id
    JOIN app.stock_submission_transitions t ON t.submission_id = last.id AND t.to_status = 'REJECTED'
    WHERE last.status = 'REJECTED'
    ORDER BY t.created_at, last.id
    """
)


def _day(moment: datetime) -> date:
    return moment.astimezone(JAKARTA).date()


def _platform(key: str) -> str:
    return PLATFORM_NAMES.get(key, key)


def _rights(row: Any) -> AssetRights:
    return AssetRights(source=row.source, rights_status=row.rights_status, archived=row.archived)


async def _render_facts(
    session: AsyncSession, unit: uuid.UUID, versions: Sequence[uuid.UUID]
) -> tuple[dict[uuid.UUID, tuple[str, datetime]], dict[uuid.UUID, list[Any]]]:
    """Each render's last review decision and its inputs."""
    if not versions:
        return {}, {}
    found = {"unit": unit, "versions": list(versions)}
    decisions = {
        row.version_id: (row.decision, row.created_at)
        for row in await session.execute(_LAST_DECISIONS, found)
    }
    inputs: dict[uuid.UUID, list[Any]] = defaultdict(list)
    for row in await session.execute(_RENDER_INPUTS, found):
        inputs[row.output_version_id].append(row)
    return decisions, inputs


async def ready_items(session: AsyncSession, unit: uuid.UUID, today: date) -> list[ReadyItemFact]:
    """Clips the rights gate lets through (``stock/rights.py``, read here for all of them at once). Whether a
    render shows a final video that is not for sale is not asked again: such a render never becomes an item,
    and the scheduler, which reads this too, sees nothing of the videos."""
    rows = (await session.execute(_UNSUBMITTED, {"unit": unit})).all()
    renders = [row.asset_version_id for row in rows if row.origin == Origin.RENDER.value]
    decisions, inputs = await _render_facts(session, unit, renders)
    ready = []
    for row in rows:
        since = row.ready_at
        decision = None
        used = inputs.get(row.asset_version_id, [])
        if row.asset_version_id in decisions:
            decision, decided_at = decisions[row.asset_version_id]
            since = max(since, decided_at, *(i.rights_decided_at for i in used if i.rights_decided_at))
        blocks = gate(
            GateFacts(
                origin=Origin(row.origin),
                asset=_rights(row),
                decision=decision,
                inputs=tuple(None if item.asset_id is None else _rights(item) for item in used),
            )
        )
        if not blocks:
            ready.append(ReadyItemFact(unit, row.id, row.title, _day(since), today))
    return ready


async def unsent_submissions(session: AsyncSession, unit: uuid.UUID, today: date) -> list[UnsentFact]:
    return [
        UnsentFact(
            business_unit_id=unit,
            submission_id=row.id,
            item_id=row.item_id,
            title=row.title,
            platform_name=_platform(row.platform_key),
            approved=row.approved,
            since=_day(row.since),
            today=today,
        )
        for row in await session.execute(_UNSENT, {"unit": unit})
    ]


async def undecided_submissions(session: AsyncSession, unit: uuid.UUID, today: date) -> list[ReviewFact]:
    return [
        ReviewFact(
            business_unit_id=unit,
            submission_id=row.id,
            item_id=row.item_id,
            title=row.title,
            platform_name=_platform(row.platform_key),
            submitted_on=_day(row.submitted_at),
            today=today,
        )
        for row in await session.execute(_UNDECIDED, {"unit": unit})
    ]


async def open_rejections(session: AsyncSession, unit: uuid.UUID, today: date) -> list[RejectedFact]:
    return [
        RejectedFact(
            business_unit_id=unit,
            submission_id=row.id,
            item_id=row.item_id,
            title=row.title,
            platform_name=_platform(row.platform_key),
            rejected_on=_day(row.rejected_at),
            today=today,
        )
        for row in await session.execute(_REJECTED, {"unit": unit})
    ]


async def top_sellers(
    session: AsyncSession, unit: uuid.UUID, today: date, min_units: int
) -> list[BestSellerFact]:
    sold = await best_sellers(session, unit, today=today, min_units=min_units, limit=BEST_SELLERS)
    return [BestSellerFact(unit, clip.item_id, clip.title, clip.units) for clip in sold]
