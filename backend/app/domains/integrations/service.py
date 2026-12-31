"""The state of every outside service as it is right now. Reads only; no address, account or key is
returned."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select

from app.core.clock import Clock
from app.core.config import Settings
from app.domains.agents.budget import LedgerStatus
from app.domains.agents.engine import current_engine
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.integrations.registry import IntegrationKey, State
from app.infrastructure.models import ModelUsage


@dataclass(frozen=True)
class Integration:
    key: IntegrationKey
    state: State
    model_id: str | None = None
    last_answer_at: datetime | None = None


class IntegrationService:
    def __init__(self, *, clock: Clock, settings: Settings) -> None:
        self._clock = clock
        self._settings = settings

    async def all(self, uow: UnitOfWork) -> list[Integration]:
        known = {
            IntegrationKey.CLAUDE: await self._claude(uow),
            IntegrationKey.LOGIN: Integration(
                IntegrationKey.LOGIN,
                State.SIMULATED if self._settings.uses_dev_login else State.CONNECTED,
            ),
        }
        return [known.get(key) or Integration(key, State.MANUAL) for key in IntegrationKey]

    async def _claude(self, uow: UnitOfWork) -> Integration:
        """What the worker reports. A key that does not work still reports, so the last real answer is shown
        beside it."""
        engine = await current_engine(uow.session, self._clock.now())
        if engine is None:
            return Integration(IntegrationKey.CLAUDE, State.UNKNOWN)
        if engine.simulated:
            return Integration(IntegrationKey.CLAUDE, State.SIMULATED)
        answered = await uow.session.scalar(
            select(func.max(ModelUsage.settled_at)).where(
                ModelUsage.status == LedgerStatus.SETTLED,
                ModelUsage.stop_reason.is_not(None),
                ModelUsage.model_id.startswith("claude-"),  # not the simulator
            )
        )
        return Integration(
            IntegrationKey.CLAUDE, State.CONNECTED, model_id=engine.model_id, last_answer_at=answered
        )
