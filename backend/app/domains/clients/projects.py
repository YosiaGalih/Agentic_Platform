"""Client projects made from accepted quotes (docs/phase-4/DESIGN.md section 5.5).

Called inside the transaction that records the client's acceptance, with the quote already locked:
* A base quote makes one project: code = the quote number with ``/`` → ``-`` (``PNW-2026-0001``), the
  version's title, delivery date and total as the contract total, lifecycle ``OPEN``.
* Every unit of a line that makes a video is one ``ClientProjectVideo``: codes ``<project>-V01``, ``-V02``…
  in line order, title ``"<item name> #n"`` (n counts the project's videos of that item), the line's revision
  allowance. An additional quote adds its videos after the last one; its extra revisions change no row (the
  allowance is a sum over accepted lines, Task 7).
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Sequence
from datetime import datetime
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict
from app.infrastructure.models import (
    ClientProject,
    ClientProjectVideo,
    ClientQuote,
    ClientQuoteLine,
    ClientQuoteVersion,
)

PROJECT_RESOURCE_TYPE = "client_project"
MAX_PROJECT_VIDEOS = 99  # the video sequence of migration 0006
VIDEO_TITLE_MAX = 120


class ProjectLifecycle(StrEnum):
    OPEN = "OPEN"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


def project_code(quote_number: str) -> str:
    return quote_number.replace("/", "-")


def video_title(item_name: str, n: int) -> str:
    suffix = f" #{n}"
    return item_name[: VIDEO_TITLE_MAX - len(suffix)].rstrip() + suffix


def _new_videos(
    project: ClientProject,
    lines: Sequence[ClientQuoteLine],
    *,
    last_sequence: int,
    seen: Counter[str],
    now: datetime,
) -> list[ClientProjectVideo]:
    videos: list[ClientProjectVideo] = []
    sequence = last_sequence
    for line in sorted(lines, key=lambda row: row.position):
        if not line.creates_video or line.revision_allowance is None:
            continue
        for _ in range(line.quantity):
            sequence += 1
            seen[line.item_name] += 1
            videos.append(
                ClientProjectVideo(
                    id=uuid.uuid4(),
                    business_unit_id=project.business_unit_id,
                    client_project_id=project.id,
                    sequence=sequence,
                    code=f"{project.code}-V{sequence:02d}",
                    title=video_title(line.item_name, seen[line.item_name]),
                    source_quote_line_id=line.id,
                    base_revision_allowance=line.revision_allowance,
                    creative_project_id=None,
                    linked_by=None,
                    linked_at=None,
                    created_at=now,
                    updated_at=now,
                    version=1,
                )
            )
    if sequence > MAX_PROJECT_VIDEOS:
        raise Conflict(f"A client project holds at most {MAX_PROJECT_VIDEOS} videos.", code="TOO_MANY_VIDEOS")
    return videos


async def create_from_base_quote(
    session: AsyncSession,
    quote: ClientQuote,
    version: ClientQuoteVersion,
    lines: Sequence[ClientQuoteLine],
    *,
    actor_id: uuid.UUID,
    now: datetime,
) -> tuple[ClientProject, list[ClientProjectVideo]]:
    if quote.number is None:  # pragma: no cover - a sent quote is numbered (ck_client_quotes_numbered)
        raise ValueError("an accepted quote has a number")
    project = ClientProject(
        id=uuid.uuid4(),
        business_unit_id=quote.business_unit_id,
        code=project_code(quote.number),
        client_id=quote.client_id,
        base_quote_id=quote.id,
        title=version.title,
        delivery_due=version.delivery_due,
        contract_total=version.total,
        currency_code="IDR",
        lifecycle=ProjectLifecycle.OPEN.value,
        completed_by=None,
        completed_at=None,
        cancelled_by=None,
        cancelled_at=None,
        cancel_reason=None,
        cancel_step_up_at=None,
        created_by=actor_id,
        created_at=now,
        updated_at=now,
        version=1,
    )
    session.add(project)
    await session.flush()
    videos = _new_videos(project, lines, last_sequence=0, seen=Counter(), now=now)
    session.add_all(videos)
    await session.flush()
    return project, videos


async def apply_additional_quote(
    session: AsyncSession, project: ClientProject, lines: Sequence[ClientQuoteLine], *, now: datetime
) -> list[ClientProjectVideo]:
    """The videos of an accepted additional quote; ``project`` is locked by the caller."""
    last = (
        await session.execute(
            select(func.coalesce(func.max(ClientProjectVideo.sequence), 0)).where(
                ClientProjectVideo.client_project_id == project.id
            )
        )
    ).scalar_one()
    names = (
        await session.execute(
            select(ClientQuoteLine.item_name)
            .join(ClientProjectVideo, ClientProjectVideo.source_quote_line_id == ClientQuoteLine.id)
            .where(ClientProjectVideo.client_project_id == project.id)
        )
    ).scalars()
    videos = _new_videos(project, lines, last_sequence=int(last), seen=Counter(names), now=now)
    session.add_all(videos)
    await session.flush()
    return videos
