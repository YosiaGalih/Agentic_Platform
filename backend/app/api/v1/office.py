"""Office overview (task counts, AI agent roster) and the agent activity feed."""

from __future__ import annotations

import uuid
from dataclasses import asdict
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.schemas import (
    ActivityItemOut,
    ActivityPageOut,
    AgentsOverviewOut,
    ClientCardsOut,
    KopiCardsOut,
    MarketingCardsOut,
    OfficeOverviewOut,
    OverviewTotals,
    RosterEntryOut,
    UnitOverviewOut,
    WorkerStatusOut,
)
from app.domains.clients.pricing import rupiah_text
from app.domains.kopi.cards import KopiCards

router = APIRouter(prefix="/office", tags=["office"])


def _kopi_cards(cards: KopiCards) -> KopiCardsOut:
    def money(value: Decimal | None) -> str | None:
        return None if value is None else rupiah_text(value)

    return KopiCardsOut(
        net_sales_today=money(cards.net_sales_today),
        gross_profit_yesterday=money(cards.gross_profit_yesterday),
        yesterday_closed=cards.yesterday_closed,
        low_stock=cards.low_stock,
        pending_discounts=cards.pending_discounts,
        pending_stock_counts=cards.pending_stock_counts,
        pending_refunds=cards.pending_refunds,
    )


@router.get("/overview", response_model=OfficeOverviewOut)
async def overview(
    principal: PrincipalDep, services: ServicesDep, uow: UowDep, business_unit_id: uuid.UUID | None = None
) -> OfficeOverviewOut:
    result = await services.office.overview(uow, principal, business_unit_id=business_unit_id)
    agents = result.agents
    return OfficeOverviewOut(
        generated_at=result.generated_at,
        business_units=[
            UnitOverviewOut(
                id=u.unit.id,
                code=u.unit.code,
                name=u.unit.name,
                task_counts=u.task_counts,
                open_task_count=u.open_task_count,
                client_cards=(None if u.client_cards is None else ClientCardsOut(**asdict(u.client_cards))),
                kopi_cards=None if u.kopi_cards is None else _kopi_cards(u.kopi_cards),
                marketing_cards=(
                    None if u.marketing_cards is None else MarketingCardsOut(**asdict(u.marketing_cards))
                ),
            )
            for u in result.units
        ],
        totals=OverviewTotals(
            task_counts=result.total_task_counts, open_task_count=result.total_open_task_count
        ),
        agents=AgentsOverviewOut(
            enabled=agents.enabled,
            paused_reason=agents.paused_reason,
            phase=agents.phase,
            worker=WorkerStatusOut(
                alive=agents.worker.alive,
                last_seen_at=agents.worker.last_seen_at,
                provider=agents.worker.provider,
            ),
            roster=[
                RosterEntryOut(
                    key=r.key,
                    name=r.name,
                    enabled=r.enabled,
                    state=r.state,
                    active_runs=r.active_runs,
                    waiting_approval_runs=r.waiting_approval_runs,
                    last_run_status=r.last_run_status,
                    last_run_at=r.last_run_at,
                )
                for r in agents.roster
            ],
            pending_approvals=agents.pending_approvals,
            runs_by_status=agents.runs_by_status,
        ),
    )


@router.get("/activity", response_model=ActivityPageOut)
async def activity(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    cursor: Annotated[str | None, Query(max_length=20)] = None,
) -> ActivityPageOut:
    page = await services.activity.feed(
        uow, principal, business_unit_id=business_unit_id, limit=limit, cursor=cursor
    )
    return ActivityPageOut(
        items=[
            ActivityItemOut(
                seq=i.seq,
                run_id=i.run_id,
                business_unit_id=i.business_unit_id,
                task_id=i.task_id,
                task_title=i.task_title,
                agent_key=i.agent_key,
                event_type=i.event_type,
                trust_level=i.trust_level,
                actor_type=i.actor_type,
                payload=i.payload,
                created_at=i.created_at,
            )
            for i in page.items
        ],
        next_cursor=page.next_cursor,
    )
