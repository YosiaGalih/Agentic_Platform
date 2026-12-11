"""Office overview (task counts per business unit; AI agents are not active in Phase 0)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.schemas import AgentsStatus, OfficeOverviewOut, OverviewTotals, UnitOverviewOut

router = APIRouter(prefix="/office", tags=["office"])


@router.get("/overview", response_model=OfficeOverviewOut)
async def overview(
    principal: PrincipalDep, services: ServicesDep, uow: UowDep, business_unit_id: uuid.UUID | None = None
) -> OfficeOverviewOut:
    result = await services.office.overview(uow, principal, business_unit_id=business_unit_id)
    return OfficeOverviewOut(
        generated_at=result.generated_at,
        business_units=[
            UnitOverviewOut(
                id=u.unit.id,
                code=u.unit.code,
                name=u.unit.name,
                task_counts=u.task_counts,
                open_task_count=u.open_task_count,
            )
            for u in result.units
        ],
        totals=OverviewTotals(
            task_counts=result.total_task_counts, open_task_count=result.total_open_task_count
        ),
        agents=AgentsStatus(),
    )
