"""Client videos: revision usage (docs/phase-4/DESIGN.md section 5.6).

* ``allowance`` = the revisions of the base quote line the video came from + the ``PER_REVISION`` lines of
  every ``ACCEPTED`` additional quote that target the video (its accepted version).
* ``used`` = client-requested rounds of the linked studio project: ``REQUEST_CHANGES`` decisions and
  reopenings with ``client_requested = true``. Only these count against the allowance.
* ``internal`` = the other rounds (``client_requested`` false, or not recorded because the round came before
  the label existed): never limited, always shown, so a mislabelled round stays visible.

One SQL statement; RLS decides visibility (a video of another unit reads as ``NotFound``).
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFound

_USAGE = text(
    """
    SELECT
        cv.id,
        cv.base_revision_allowance + COALESCE(extra.revisions, 0) AS allowance,
        count(rounds.kind) FILTER (WHERE rounds.client_requested IS TRUE) AS used,
        count(rounds.kind) FILTER (WHERE rounds.client_requested IS NOT TRUE) AS internal
    FROM app.client_project_videos cv
    LEFT JOIN LATERAL (
        SELECT sum(l.quantity) AS revisions
        FROM app.client_quote_lines l
        JOIN app.client_quotes q ON q.current_version_id = l.version_id
        WHERE l.target_video_id = cv.id AND l.unit = 'PER_REVISION'
          AND q.kind = 'ADDITIONAL' AND q.status = 'ACCEPTED'
    ) AS extra ON true
    LEFT JOIN LATERAL (
        SELECT 'DECISION' AS kind, d.client_requested FROM app.review_decisions d
        WHERE d.project_id = cv.creative_project_id AND d.decision = 'REQUEST_CHANGES'
        UNION ALL
        SELECT 'REOPENING', r.client_requested FROM app.project_reopenings r
        WHERE r.project_id = cv.creative_project_id
    ) AS rounds ON true
    WHERE cv.id = ANY(:video_ids)
    GROUP BY cv.id, cv.base_revision_allowance, extra.revisions
    """
).bindparams(bindparam("video_ids", type_=ARRAY(UUID(as_uuid=True))))


@dataclass(frozen=True, slots=True)
class RevisionUsage:
    allowance: int
    used: int
    internal: int


async def revision_usages(
    session: AsyncSession, video_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, RevisionUsage]:
    """The revision usage of every visible video among ``video_ids``, in one statement."""
    if not video_ids:
        return {}
    rows = await session.execute(_USAGE, {"video_ids": list(video_ids)})
    return {
        row.id: RevisionUsage(allowance=int(row.allowance), used=int(row.used), internal=int(row.internal))
        for row in rows
    }


async def revision_usage(session: AsyncSession, video_id: uuid.UUID) -> RevisionUsage:
    usage = (await revision_usages(session, [video_id])).get(video_id)
    if usage is None:
        raise NotFound()
    return usage
