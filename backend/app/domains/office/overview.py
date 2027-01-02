"""Office overview: task counts per business unit, computed by the database (never estimated), the AI agent
roster whose states are derived from real runs and the worker heartbeat (never simulated), the Client
Services cards (counts only, each for holders of the permission that acts on it; clients/reports.py) and the
Kopi and Marketing cards (kopi/cards.py, marketing/cards.py)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select

from app.core.clock import Clock
from app.domains.agents.activity import AgentsOverview, agents_overview
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.business_units.service import BusinessUnitView, units_by_id
from app.domains.clients.numbering import jakarta_today
from app.domains.clients.reports import ClientCards, client_cards
from app.domains.clients.units import CLIENT_UNIT_CODE
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi.cards import KopiCards, kopi_cards
from app.domains.kopi.units import KOPI_UNIT_CODE
from app.domains.marketing.cards import MarketingCards, marketing_cards
from app.domains.tasks.service import CLOSED_STATUSES, TASK_STATUSES
from app.infrastructure.models import Task


@dataclass(frozen=True)
class UnitOverview:
    unit: BusinessUnitView
    task_counts: dict[str, int]
    open_task_count: int
    client_cards: ClientCards | None = None
    kopi_cards: KopiCards | None = None
    marketing_cards: MarketingCards | None = None


@dataclass(frozen=True)
class OfficeOverview:
    generated_at: datetime
    units: list[UnitOverview]
    total_task_counts: dict[str, int]
    total_open_task_count: int
    agents: AgentsOverview


def _empty_counts() -> dict[str, int]:
    return dict.fromkeys(TASK_STATUSES, 0)


def _open(counts: dict[str, int]) -> int:
    return sum(n for status, n in counts.items() if status not in CLOSED_STATUSES)


class OfficeOverviewService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def overview(
        self, uow: UnitOfWork, principal: Principal, *, business_unit_id: uuid.UUID | None
    ) -> OfficeOverview:
        unit_ids = await self._authorizer.units_for(
            principal, Permission.OFFICE_OVERVIEW_READ, business_unit_id, action="office.overview.read"
        )
        rows = (
            await uow.session.execute(
                select(Task.business_unit_id, Task.status, func.count())
                .where(Task.business_unit_id.in_(unit_ids))
                .group_by(Task.business_unit_id, Task.status)
            )
        ).all()
        per_unit: dict[uuid.UUID, dict[str, int]] = {unit_id: _empty_counts() for unit_id in unit_ids}
        totals = _empty_counts()
        for unit_id, status, count in rows:
            per_unit[unit_id][status] = int(count)
            totals[status] += int(count)
        units = await units_by_id(uow, unit_ids)
        today, now = jakarta_today(self._clock), self._clock.now()
        overviews = [
            UnitOverview(
                unit=unit,
                task_counts=per_unit[unit.id],
                open_task_count=_open(per_unit[unit.id]),
                client_cards=(
                    await client_cards(uow.session, principal, unit.id, today)
                    if unit.code == CLIENT_UNIT_CODE
                    else None
                ),
                kopi_cards=(
                    await kopi_cards(uow.session, principal, unit.id, self._clock)
                    if unit.code == KOPI_UNIT_CODE
                    else None
                ),
                marketing_cards=(
                    await marketing_cards(uow.session, principal, unit.id, now)
                    if unit.code == KOPI_UNIT_CODE
                    else None
                ),
            )
            for unit in sorted(units.values(), key=lambda u: u.code)
        ]
        return OfficeOverview(
            generated_at=now,
            units=overviews,
            total_task_counts=totals,
            total_open_task_count=_open(totals),
            agents=await agents_overview(uow, principal, units=unit_ids, now=now),
        )
