"""AI agents: registry, per-agent enable/disable, the global kill switch, and spend reporting."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import PrincipalDep, ServicesDep, UowDep, require_global, require_privileged
from app.api.v1.schemas import (
    AgentControlsOut,
    AgentKey,
    AgentList,
    AgentOut,
    AgentUsageOut,
    ReasonBody,
    ToolInfoOut,
    UnitSpendOut,
)
from app.domains.agents.controls import AgentView, ControlsView
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal

router = APIRouter(tags=["agents"])

ManagerDep = Annotated[Principal, Depends(require_global(Permission.AGENTS_MANAGE))]
ManagerStepUpDep = Annotated[Principal, Depends(require_privileged(Permission.AGENTS_MANAGE))]
UsageReaderDep = Annotated[Principal, Depends(require_global(Permission.AGENT_USAGE_READ))]


def _agent(view: AgentView) -> AgentOut:
    return AgentOut(
        key=view.key,
        name=view.name,
        description=view.description,
        version=view.version,
        model_alias=view.model_alias,
        model_id=view.model_id,
        prompt_version=view.prompt_version,
        tools=[ToolInfoOut(**vars(t)) for t in view.tools],
        max_turns=view.max_turns,
        max_tool_calls=view.max_tool_calls,
        max_runtime_seconds=view.max_runtime_seconds,
        prohibited_actions=view.prohibited_actions,
        is_enabled=view.is_enabled,
        updated_at=view.updated_at,
    )


def _controls(view: ControlsView) -> AgentControlsOut:
    return AgentControlsOut(
        all_runs_paused=view.all_runs_paused,
        reason=view.reason,
        updated_at=view.updated_at,
        updated_by_name=view.updated_by_name,
    )


@router.get("/agents", response_model=AgentList)
async def list_agents(principal: PrincipalDep, services: ServicesDep, uow: UowDep) -> AgentList:
    return AgentList(items=[_agent(a) for a in await services.agent_controls.list_agents(uow, principal)])


@router.get("/agents/{agent_key}", response_model=AgentOut)
async def get_agent(
    agent_key: AgentKey, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> AgentOut:
    return _agent(await services.agent_controls.get_agent(uow, principal, agent_key))


@router.post("/agents/{agent_key}/disable", response_model=AgentOut)
async def disable_agent(
    agent_key: AgentKey, body: ReasonBody, principal: ManagerDep, services: ServicesDep, uow: UowDep
) -> AgentOut:
    view = await services.agent_controls.set_enabled(
        uow, principal, agent_key, enabled=False, reason=body.reason
    )
    await uow.commit()
    return _agent(view)


@router.post("/agents/{agent_key}/enable", response_model=AgentOut)
async def enable_agent(
    agent_key: AgentKey, body: ReasonBody, principal: ManagerStepUpDep, services: ServicesDep, uow: UowDep
) -> AgentOut:
    view = await services.agent_controls.set_enabled(
        uow, principal, agent_key, enabled=True, reason=body.reason
    )
    await uow.commit()
    return _agent(view)


@router.get("/agent-controls", response_model=AgentControlsOut)
async def get_controls(principal: PrincipalDep, services: ServicesDep, uow: UowDep) -> AgentControlsOut:
    return _controls(await services.agent_controls.controls(uow, principal))


@router.post("/agent-controls/pause", response_model=AgentControlsOut)
async def pause_agents(
    body: ReasonBody, principal: ManagerDep, services: ServicesDep, uow: UowDep
) -> AgentControlsOut:
    view = await services.agent_controls.set_paused(uow, principal, paused=True, reason=body.reason)
    await uow.commit()
    return _controls(view)


@router.post("/agent-controls/resume", response_model=AgentControlsOut)
async def resume_agents(
    body: ReasonBody, principal: ManagerStepUpDep, services: ServicesDep, uow: UowDep
) -> AgentControlsOut:
    view = await services.agent_controls.set_paused(uow, principal, paused=False, reason=body.reason)
    await uow.commit()
    return _controls(view)


@router.get("/agent-usage", response_model=AgentUsageOut)
async def agent_usage(principal: UsageReaderDep, services: ServicesDep, uow: UowDep) -> AgentUsageOut:
    report = await services.agent_controls.usage(uow, principal)
    return AgentUsageOut(
        day_start=report.day_start,
        day_end=report.day_end,
        daily_budget_usd=report.daily_budget_usd,
        run_budget_usd=report.run_budget_usd,
        spent_today_usd=report.spent_today_usd,
        remaining_today_usd=report.remaining_today_usd,
        by_business_unit=[UnitSpendOut(**vars(u)) for u in report.by_business_unit],
        videos_daily_budget_usd=report.videos_daily_budget_usd,
        videos_spent_today_usd=report.videos_spent_today_usd,
    )
