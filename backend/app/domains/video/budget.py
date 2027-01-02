"""The budget of automatic video (docs/phase-7/DESIGN.md section 6). The ledger, its lock and settling are
those of the agents (ADR-011); the limits are per version and per day for all videos, apart from the agents'
own."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import BaseAppSettings
from app.domains.agents.budget import BudgetExceeded, Reservation, book, budget_day, lock
from app.domains.agents.pricing import worst_case_cost_for
from app.domains.video.director.base import DirectorRequest
from app.infrastructure.models import VideoVersion, VideoVersionLimit

MODEL_ALIAS = "video"
_AFTER_THE_CALL = timedelta(seconds=60)  # to read an answer and store it


def call_lease(settings: BaseAppSettings) -> timedelta:
    """How long a worker may hold a step and its reservation; after that it is taken for dead."""
    return timedelta(seconds=settings.video_request_timeout_seconds) + _AFTER_THE_CALL


class BudgetBusy(Exception):
    """The call fits, but not beside the calls that are running: it waits until one of them is settled."""

    def __init__(self, scope: str) -> None:
        self.scope = scope  # "video" or "video_daily"
        super().__init__(scope)


async def _version_usage(session: AsyncSession, version_id: uuid.UUID) -> tuple[Decimal, Decimal]:
    row = (
        await session.execute(
            text("SELECT spent, held FROM app.video_version_usage(:id)"), {"id": version_id}
        )
    ).one()
    return Decimal(row.spent), Decimal(row.held)


async def _day_usage(session: AsyncSession, *, now: datetime, offset_minutes: int) -> tuple[Decimal, Decimal]:
    start, end = budget_day(now, offset_minutes)
    row = (
        await session.execute(
            text("SELECT spent, held FROM app.video_usage_total(:start, :end)"), {"start": start, "end": end}
        )
    ).one()
    return Decimal(row.spent), Decimal(row.held)


async def version_cost(session: AsyncSession, version_id: uuid.UUID) -> Decimal:
    """What a version cost so far, running calls at their full reservation."""
    return sum(await _version_usage(session, version_id), Decimal(0))


async def day_cost(session: AsyncSession, *, now: datetime, offset_minutes: int) -> Decimal:
    """What all videos of the budget day cost so far, running calls at their full reservation."""
    return sum(await _day_usage(session, now=now, offset_minutes=offset_minutes), Decimal(0))


async def own_limits(session: AsyncSession, version_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Decimal]:
    """The versions that have a limit of their own, each with the newest."""
    rows = await session.execute(
        select(VideoVersionLimit.version_id, VideoVersionLimit.limit_usd)
        .where(VideoVersionLimit.version_id.in_(list(version_ids)))
        .order_by(VideoVersionLimit.created_at, VideoVersionLimit.id)
    )
    return {row.version_id: row.limit_usd for row in rows}


async def version_limit(session: AsyncSession, settings: BaseAppSettings, version_id: uuid.UUID) -> Decimal:
    """What this version may cost altogether."""
    own = await own_limits(session, [version_id])
    return own.get(version_id, settings.video_version_budget_usd)


async def reserve_video(
    session: AsyncSession,
    *,
    version_id: uuid.UUID,
    business_unit_id: uuid.UUID,
    requested_by: uuid.UUID,
    call: str,
    model_id: str,
    amount: Decimal,
    now: datetime,
    version_budget: Decimal,
    daily_budget: Decimal,
    offset_minutes: int,
) -> Reservation:
    """Reserve one call. ``BudgetExceeded``: it does not fit even alone. ``BudgetBusy``: it does once other
    calls are settled below what they hold. A call that costs nothing (the simulator) is never held up."""
    await lock(session)
    if amount > 0:
        usages = (
            ("video", version_budget, await _version_usage(session, version_id)),
            ("video_daily", daily_budget, await _day_usage(session, now=now, offset_minutes=offset_minutes)),
        )
        for scope, limit, (spent, _) in usages:
            if spent + amount > limit:
                raise BudgetExceeded(scope)
        for scope, limit, (spent, held) in usages:
            if spent + held + amount > limit:
                raise BudgetBusy(scope)
    return await book(
        session,
        video_version_id=version_id,
        business_unit_id=business_unit_id,
        agent_key=f"video.{call.lower()}",
        requested_by=requested_by,
        model_alias=MODEL_ALIAS,
        model_id=model_id,
        amount=amount,
        now=now,
    )


async def reserve_request(
    session: AsyncSession,
    settings: BaseAppSettings,
    version: VideoVersion,
    request: DirectorRequest,
    *,
    requested_by: uuid.UUID,
    now: datetime,
) -> Reservation:
    """The most that a question about ``version`` can cost."""
    return await reserve_video(
        session,
        version_id=version.id,
        business_unit_id=version.business_unit_id,
        requested_by=requested_by,
        call=request.call.value,
        model_id=request.model,
        amount=worst_case_cost_for(
            request.model,
            input_bytes=request.input_bytes,
            max_output_tokens=request.max_tokens,
            images=int(request.image is not None),
        ),
        now=now,
        version_budget=await version_limit(session, settings, version.id),
        daily_budget=settings.video_daily_budget_usd,
        offset_minutes=settings.agent_budget_utc_offset_minutes,
    )


async def settle_abandoned_videos(
    session: AsyncSession, *, older_than: datetime, now: datetime, version_id: uuid.UUID | None = None
) -> int:
    """Reservations (of one version, or of all) whose worker died in the middle of the call are settled in
    full. Returns how many."""
    rows = (
        await session.execute(
            text(
                "UPDATE app.model_usage_ledger SET status = 'SETTLED', cost_usd = reserved_usd, "
                "outcome = 'abandoned', settled_at = :now "
                "WHERE video_version_id IS NOT NULL AND status = 'RESERVED' AND created_at < :older_than "
                "AND (CAST(:version_id AS uuid) IS NULL OR video_version_id = :version_id) RETURNING id"
            ),
            {"now": now, "older_than": older_than, "version_id": version_id},
        )
    ).all()
    return len(rows)
