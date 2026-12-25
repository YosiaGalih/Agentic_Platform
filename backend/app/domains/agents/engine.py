"""Which model answers right now: provider, model and effort.

An evaluation is worth something only for the engine it ran on. The API does not know the worker's provider,
so the worker reports its engine in its heartbeat. The engine is unknown (``None``) when no worker is live,
when live workers disagree, or when one reports no model: callers then fail closed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import BaseAppSettings
from app.domains.agents.pricing import SCRIPTED_MODEL_ID
from app.domains.agents.registry import ORCHESTRATOR, resolve_model
from app.infrastructure.models import WorkerHeartbeat

# Longer than the 5-second heartbeat because the worker does not beat during a model call.
ENGINE_ALIVE_SECONDS = 120


@dataclass(frozen=True)
class Engine:
    provider: str
    model_id: str
    effort: str

    @property
    def simulated(self) -> bool:
        return self.provider == "scripted"


def engine_of(provider: str, settings: BaseAppSettings) -> Engine:
    """The engine a worker with ``provider`` and ``settings`` plans with."""
    model_id = (
        SCRIPTED_MODEL_ID if provider == "scripted" else resolve_model(ORCHESTRATOR.model_alias, settings)
    )
    return Engine(provider=provider, model_id=model_id, effort=settings.agent_effort)


async def current_engine(session: AsyncSession, now: datetime) -> Engine | None:
    rows = (
        await session.execute(
            select(WorkerHeartbeat.provider, WorkerHeartbeat.model_id, WorkerHeartbeat.effort)
            .where(WorkerHeartbeat.last_seen_at >= now - timedelta(seconds=ENGINE_ALIVE_SECONDS))
            .distinct()
        )
    ).all()
    if len(rows) != 1 or rows[0].model_id is None or rows[0].effort is None:
        return None
    return Engine(provider=rows[0].provider, model_id=rows[0].model_id, effort=rows[0].effort)
