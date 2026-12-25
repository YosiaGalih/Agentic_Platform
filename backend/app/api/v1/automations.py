"""Automations: what each does and did, and the Owner's commands (start a trial, activate, renew) with a fresh
step-up. Owners and Administrators stop one at any time."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import ServicesDep, UowDep, require_global, require_privileged
from app.api.v1.autonomy_schemas import (
    AutomationListOut,
    AutomationOut,
    EngineOut,
    EvidenceOut,
    FiringOut,
    FiringPageOut,
    SchedulerOut,
    VersionIn,
)
from app.api.v1.schemas import UserRef
from app.domains.automations.service import AutomationView, FiringView
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal

router = APIRouter(prefix="/automations", tags=["automations"])

ReaderDep = Annotated[Principal, Depends(require_global(Permission.AUTOMATIONS_READ))]
ActivatorDep = Annotated[Principal, Depends(require_privileged(Permission.AUTOMATIONS_ACTIVATE))]
StopperDep = Annotated[Principal, Depends(require_global(Permission.AUTOMATIONS_STOP))]


def _firing(view: FiringView) -> FiringOut:
    return FiringOut(**vars(view))


def _automation(view: AutomationView) -> AutomationOut:
    evidence = view.evidence
    return AutomationOut(
        key=view.spec.key,
        name=view.spec.name,
        unit_code=view.spec.unit_code,
        uses_ai=view.spec.uses_ai,
        daily_cost_usd=view.spec.daily_cost_usd,
        stage=view.stage.value,
        stage_before_suspension=view.stage_before_suspension,
        suspension_reason=view.suspension_reason,
        version=view.version,
        activated_by=(
            UserRef(id=view.activated_by_id, display_name=view.activated_by_name or "?")
            if view.activated_by_id
            else None
        ),
        enabled_since=view.enabled_since,
        valid_until=view.valid_until,
        next_at=view.next_at,
        evidence=(
            EvidenceOut(
                needed=evidence.needed,
                done=evidence.done,
                used=evidence.used,
                needed_percent=evidence.needed_percent,
                enough=evidence.enough,
                missing=evidence.missing,
            )
            if evidence
            else None
        ),
        evaluation_passed=view.evaluation_passed,
        spent_today_usd=view.spent_today_usd,
        latest=[_firing(firing) for firing in view.latest],
    )


@router.get("", response_model=AutomationListOut)
async def list_automations(principal: ReaderDep, services: ServicesDep, uow: UowDep) -> AutomationListOut:
    view = await services.automations.list(uow, principal)
    engine = view.engine
    return AutomationListOut(
        items=[_automation(item) for item in view.items],
        engine=(
            EngineOut(
                provider=engine.provider,
                model_id=engine.model_id,
                effort=engine.effort,
                simulated=engine.simulated,
            )
            if engine
            else None
        ),
        scheduler=SchedulerOut(alive=view.scheduler_alive, last_seen_at=view.scheduler_last_seen_at),
    )


@router.get("/{key}/firings", response_model=FiringPageOut)
async def automation_firings(
    key: str,
    principal: ReaderDep,
    services: ServicesDep,
    uow: UowDep,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> FiringPageOut:
    page = await services.automations.firings(uow, principal, key, limit=limit, cursor=cursor)
    return FiringPageOut(items=[_firing(item) for item in page.items], next_cursor=page.next_cursor)


@router.post("/{key}/start-trial", response_model=AutomationOut)
async def start_trial(
    key: str, body: VersionIn, principal: ActivatorDep, services: ServicesDep, uow: UowDep
) -> AutomationOut:
    view = await services.automations.start_trial(uow, principal, key, version=body.version)
    await uow.commit()
    return _automation(view)


@router.post("/{key}/activate", response_model=AutomationOut)
async def activate(
    key: str, body: VersionIn, principal: ActivatorDep, services: ServicesDep, uow: UowDep
) -> AutomationOut:
    view = await services.automations.activate(uow, principal, key, version=body.version)
    await uow.commit()
    return _automation(view)


@router.post("/{key}/renew", response_model=AutomationOut)
async def renew(
    key: str, body: VersionIn, principal: ActivatorDep, services: ServicesDep, uow: UowDep
) -> AutomationOut:
    view = await services.automations.renew(uow, principal, key, version=body.version)
    await uow.commit()
    return _automation(view)


@router.post("/{key}/stop", response_model=AutomationOut)
async def stop(key: str, principal: StopperDep, services: ServicesDep, uow: UowDep) -> AutomationOut:
    view = await services.automations.stop(uow, principal, key)
    await uow.commit()
    return _automation(view)
