"""The page "Kesehatan Sistem": every check as it stands now, made when somebody asks, so that a scheduler
that died is seen too. Reads only."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from app.core.clock import Clock
from app.core.config import Settings
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.system.checks import Check, Level, all_checks, worst
from app.domains.system.facts import load_facts


@dataclass(frozen=True)
class SystemHealth:
    checked_at: datetime
    level: Level
    checks: Sequence[Check]


class SystemHealthService:
    def __init__(self, *, clock: Clock, settings: Settings) -> None:
        self._clock = clock
        self._settings = settings

    async def now(self, uow: UnitOfWork) -> SystemHealth:
        now = self._clock.now()
        facts = await load_facts(
            uow.session, self._settings, now=now, login_simulated=self._settings.uses_dev_login
        )
        checks = all_checks(facts)
        return SystemHealth(checked_at=now, level=worst(checks), checks=checks)
