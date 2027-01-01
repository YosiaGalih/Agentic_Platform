"""What has to hold before the AI is asked for anything about a video."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import BaseAppSettings
from app.core.errors import Conflict, RateLimited, ServiceUnavailable
from app.core.logging import get_logger
from app.core.ratelimit import RateLimiter, RateLimiterUnavailable
from app.domains.agents.engine import current_engine
from app.domains.agents.guards import all_paused
from app.domains.identity.principal import Principal
from app.infrastructure.models import VideoVersion

log = get_logger("kbt.video.guards")

_AN_HOUR = 3_600


async def require_ai_on(session: AsyncSession, settings: BaseAppSettings) -> None:
    if not settings.ai_installed:
        raise Conflict("AI is not installed on this server.", code="AI_NOT_INSTALLED")
    if await all_paused(session):
        raise Conflict("The AI is paused by the Owner or an Administrator.", code="AGENTS_PAUSED")


async def require_same_engine(session: AsyncSession, version: VideoVersion, now: datetime) -> None:
    """The simulator and a model never share a video. The worker checks it again."""
    engine = await current_engine(session, now)
    if engine is not None and version.provider not in (None, engine.provider):
        raise Conflict("The AI engine was changed since this video was made.", code="ENGINE_CHANGED")


async def take_turn(limiter: RateLimiter, principal: Principal, scope: str, *, limit: int) -> None:
    """One of the ``limit`` things of this kind that a person may ask for in an hour."""
    try:
        decision = await limiter.hit(scope, str(principal.user_id), limit=limit, window_seconds=_AN_HOUR)
    except RateLimiterUnavailable as exc:  # spend control fails closed
        log.error("video_rate_limiter_unavailable", error=str(exc))
        raise ServiceUnavailable() from exc
    if not decision.allowed:
        raise RateLimited(headers={"Retry-After": str(decision.retry_after_seconds)})
