"""The scheduler looks at the system every five minutes and tells the Owners what got bad: once a day for each
check, and once more when it gets worse that day (docs/phase-10/DESIGN.md section 5).

The first look waits five minutes. After a night with the machine off every sign of life is old, and the
other services may start after the scheduler. What follows from another check is not told by itself, the
budget has a notice of its own, and the login is nothing the scheduler can know.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Final

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.core.clock import Clock
from app.core.config import SchedulerSettings
from app.core.logging import get_logger
from app.domains.agents.notifications import NotificationKind
from app.domains.automations import notices
from app.domains.automations.registry import CARRIER_UNIT_CODE
from app.domains.clients.numbering import JAKARTA
from app.domains.system.checks import Check, CheckKey, Level, all_checks
from app.domains.system.facts import load_facts
from app.infrastructure.db import Database, RlsContext
from app.infrastructure.models import BusinessUnit, SystemNotice

log = get_logger("kbt.system")

LOOK_EVERY: Final = timedelta(minutes=5)
SYSTEM_LINK: Final = "/system"
TOLD_ELSEWHERE: Final = frozenset({CheckKey.AI_BUDGET})
_BAD: Final = frozenset({Level.PERHATIAN, Level.GAWAT})


class SystemMonitor:
    def __init__(
        self,
        *,
        database: Database,
        clock: Clock,
        settings: SchedulerSettings,
        monotonic: Callable[[], float],
    ) -> None:
        self._database = database
        self._clock = clock
        self._settings = settings
        self._monotonic = monotonic
        self._next = monotonic() + LOOK_EVERY.total_seconds()

    async def maybe_look(self) -> int:
        """How many notices were sent; 0 while it is not time yet."""
        now = self._monotonic()
        if now < self._next:
            return 0
        self._next = now + LOOK_EVERY.total_seconds()
        return await self.look()

    async def look(self) -> int:
        now, day = self._clock.now(), self._clock.now().astimezone(JAKARTA).date()
        unit_id = await self._carrier_unit()
        async with self._database.session(
            RlsContext(user_id=None, business_unit_ids=frozenset({unit_id}))
        ) as session:
            facts = await load_facts(session, self._settings, now=now)
            told = set(await session.scalars(select(SystemNotice.kind).where(SystemNotice.day == day)))
            fresh = [
                check
                for check in all_checks(facts)
                if self._is_told(check) and not told & {_key(check, check.level), _key(check, Level.GAWAT)}
            ]
            sent = 0
            for check in fresh:
                first = await session.execute(
                    insert(SystemNotice)
                    .values(kind=_key(check, check.level), day=day, created_at=now)
                    .on_conflict_do_nothing()
                    .returning(SystemNotice.kind)
                )
                if first.first() is None:  # another scheduler was quicker
                    continue
                log.warning("system_check_bad", check=check.key.value, level=check.level.value)
                await notices.tell(
                    session, _notice(check), await notices.owners(session), unit_id=unit_id, now=now
                )
                sent += 1
            await session.commit()
        return sent

    async def _carrier_unit(self) -> uuid.UUID:
        async with self._database.session() as session:
            query = select(BusinessUnit.id).where(BusinessUnit.code == CARRIER_UNIT_CODE)
            return (await session.execute(query)).scalar_one()

    @staticmethod
    def _is_told(check: Check) -> bool:
        return check.level in _BAD and not check.follows and check.key not in TOLD_ELSEWHERE


def _key(check: Check, level: Level) -> str:
    return f"HEALTH_{check.key.value}_{level.value}"


def _notice(check: Check) -> notices.Notice:
    how = "Gawat" if check.level is Level.GAWAT else "Perlu perhatian"
    return notices.Notice(
        NotificationKind.SYSTEM_HEALTH,
        f"{how}: {check.title}",
        f"{check.summary} {check.action or ''}".strip(),
        SYSTEM_LINK,
    )
