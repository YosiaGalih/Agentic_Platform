"""Agent registry views, the global kill switch, per-agent enable/disable, and AI spend reporting.

Pausing or disabling is always allowed to ``agents.manage`` holders (stopping is the safe direction) and
fails the affected active runs at once (not held: a held run would come back to life after a restart);
resuming or re-enabling additionally needs a fresh MFA step-up (enforced by the router).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select

from app.core.clock import Clock
from app.core.config import BaseAppSettings
from app.core.errors import NotFound
from app.domains.agents import budget
from app.domains.agents.approvals import user_names
from app.domains.agents.lifecycle import ActorRef, stop_active_runs
from app.domains.agents.registry import AGENTS, AgentSpec, resolve_model
from app.domains.agents.states import FailureCode
from app.domains.agents.tools import TOOLS
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import AgentControl, AgentDefinition, BusinessUnit, ModelUsage, WorkerHeartbeat

WORKER_ALIVE_SECONDS = 30


@dataclass(frozen=True)
class ToolInfo:
    name: str
    version: int
    risk_level: str
    requires_approval: bool
    permission: str
    description: str


@dataclass(frozen=True)
class AgentView:
    key: str
    name: str
    description: str
    version: int
    model_alias: str
    model_id: str
    prompt_version: str
    tools: list[ToolInfo]
    max_turns: int
    max_tool_calls: int
    max_runtime_seconds: int
    prohibited_actions: list[str]
    is_enabled: bool
    updated_at: datetime | None


@dataclass(frozen=True)
class ControlsView:
    all_runs_paused: bool
    reason: str | None
    updated_at: datetime
    updated_by_name: str | None


@dataclass(frozen=True)
class WorkerStatus:
    alive: bool
    last_seen_at: datetime | None
    provider: str | None


@dataclass(frozen=True)
class UnitSpend:
    business_unit_id: uuid.UUID
    code: str
    spent_usd: Decimal
    model_calls: int


@dataclass(frozen=True)
class UsageReport:
    day_start: datetime
    day_end: datetime
    daily_budget_usd: Decimal
    run_budget_usd: Decimal
    spent_today_usd: Decimal
    remaining_today_usd: Decimal
    by_business_unit: list[UnitSpend]
    videos_daily_budget_usd: Decimal  # automatic videos have a budget of their own
    videos_spent_today_usd: Decimal


def _tools(spec: AgentSpec) -> list[ToolInfo]:
    return [
        ToolInfo(
            name=t.name,
            version=t.version,
            risk_level=t.risk.value,
            requires_approval=t.requires_approval,
            permission=" + ".join(p.value for p in t.permissions),
            description=t.description,
        )
        for t in (TOOLS[name] for name in spec.allowed_tools)
    ]


async def worker_status(uow: UnitOfWork, now: datetime) -> WorkerStatus:
    row = (
        await uow.session.execute(
            select(WorkerHeartbeat).order_by(WorkerHeartbeat.last_seen_at.desc()).limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        return WorkerStatus(alive=False, last_seen_at=None, provider=None)
    alive = (now - row.last_seen_at).total_seconds() <= WORKER_ALIVE_SECONDS
    return WorkerStatus(alive=alive, last_seen_at=row.last_seen_at, provider=row.provider)


class AgentControlService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock, settings: BaseAppSettings) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._settings = settings

    async def _require_read(self, principal: Principal, action: str) -> None:
        await self._authorizer.units_for(principal, Permission.AGENTS_READ, None, action=action)

    async def _definitions(self, uow: UnitOfWork) -> dict[str, AgentDefinition]:
        rows = (await uow.session.execute(select(AgentDefinition))).scalars().all()
        return {row.key: row for row in rows}

    def _view(self, spec: AgentSpec, definition: AgentDefinition | None) -> AgentView:
        return AgentView(
            key=spec.key,
            name=spec.name,
            description=spec.description,
            version=spec.version,
            model_alias=spec.model_alias,
            model_id=resolve_model(spec.model_alias, self._settings),
            prompt_version=spec.prompt_version,
            tools=_tools(spec),
            max_turns=spec.max_turns,
            max_tool_calls=spec.max_tool_calls,
            max_runtime_seconds=spec.max_runtime_seconds,
            prohibited_actions=list(spec.prohibited_actions),
            # Missing from the database mirror means not synced: report disabled (fail closed).
            is_enabled=bool(definition and definition.is_enabled),
            updated_at=definition.updated_at if definition else None,
        )

    async def list_agents(self, uow: UnitOfWork, principal: Principal) -> list[AgentView]:
        await self._require_read(principal, "agent.list")
        definitions = await self._definitions(uow)
        return [self._view(spec, definitions.get(spec.key)) for spec in AGENTS.values()]

    async def get_agent(self, uow: UnitOfWork, principal: Principal, agent_key: str) -> AgentView:
        await self._require_read(principal, "agent.get")
        spec = AGENTS.get(agent_key)
        if spec is None:
            raise NotFound()
        return self._view(spec, (await self._definitions(uow)).get(agent_key))

    async def set_enabled(
        self, uow: UnitOfWork, principal: Principal, agent_key: str, *, enabled: bool, reason: str | None
    ) -> AgentView:
        await self._authorizer.require_global(principal, Permission.AGENTS_MANAGE, action="agent.set_enabled")
        spec = AGENTS.get(agent_key)
        if spec is None:
            raise NotFound()
        definition = (
            await uow.session.execute(
                select(AgentDefinition).where(AgentDefinition.key == agent_key).with_for_update()
            )
        ).scalar_one_or_none()
        if definition is None:
            raise NotFound()
        previous = definition.is_enabled
        now = self._clock.now()
        definition.is_enabled = enabled
        definition.updated_at = now
        definition.updated_by = principal.user_id
        stopped = 0
        if not enabled:
            stopped = await stop_active_runs(
                uow,
                code=FailureCode.AGENT_DISABLED,
                now=now,
                actor=ActorRef(ActorType.USER, principal.user_id, principal.session.id),
                agent_key=agent_key,
            )
        uow.record(
            AuditEvent(
                action="agent.enabled.set",
                resource_type="agent",
                resource_id=agent_key,
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                metadata={
                    "enabled": enabled,
                    "previous": previous,
                    "reason": reason,
                    "runs_stopped": stopped,
                },
            )
        )
        await uow.session.flush()
        return self._view(spec, definition)

    async def controls(self, uow: UnitOfWork, principal: Principal) -> ControlsView:
        await self._require_read(principal, "agent.controls.read")
        return await self._controls_view(uow)

    async def _controls_view(self, uow: UnitOfWork) -> ControlsView:
        row = (await uow.session.execute(select(AgentControl).where(AgentControl.id == 1))).scalar_one()
        names = await user_names(uow.session, {row.updated_by} if row.updated_by else set())
        return ControlsView(
            all_runs_paused=row.all_runs_paused,
            reason=row.reason,
            updated_at=row.updated_at,
            updated_by_name=names.get(row.updated_by) if row.updated_by else None,
        )

    async def set_paused(
        self, uow: UnitOfWork, principal: Principal, *, paused: bool, reason: str | None
    ) -> ControlsView:
        await self._authorizer.require_global(
            principal, Permission.AGENTS_MANAGE, action="agent.kill_switch.set"
        )
        row = (
            await uow.session.execute(select(AgentControl).where(AgentControl.id == 1).with_for_update())
        ).scalar_one()
        previous = row.all_runs_paused
        now = self._clock.now()
        row.all_runs_paused = paused
        row.reason = reason[:300] if (paused and reason) else None
        row.updated_at = now
        row.updated_by = principal.user_id
        stopped = 0
        if paused:
            stopped = await stop_active_runs(
                uow,
                code=FailureCode.AGENTS_PAUSED,
                now=now,
                actor=ActorRef(ActorType.USER, principal.user_id, principal.session.id),
            )
        uow.record(
            AuditEvent(
                action="agent.kill_switch.set",
                resource_type="agent_controls",
                resource_id="1",
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                metadata={"paused": paused, "previous": previous, "reason": reason, "runs_stopped": stopped},
            )
        )
        await uow.session.flush()
        return await self._controls_view(uow)

    async def month_spend(self, uow: UnitOfWork, principal: Principal, month: date) -> budget.MonthSpend:
        """USD spent by runs, by evaluations and by automatic videos in a calendar month."""
        await self._authorizer.require_global(
            principal, Permission.AGENT_USAGE_READ, action="agent.usage.read"
        )
        offset = self._settings.agent_budget_utc_offset_minutes
        return await budget.month_spend(uow.session, month, offset_minutes=offset)

    async def usage(self, uow: UnitOfWork, principal: Principal) -> UsageReport:
        await self._authorizer.require_global(
            principal, Permission.AGENT_USAGE_READ, action="agent.usage.read"
        )
        now = self._clock.now()
        offset = self._settings.agent_budget_utc_offset_minutes
        start, end = budget.budget_day(now, offset)
        spent = await budget.day_spend(uow.session, now=now, offset_minutes=offset)
        amount = func.coalesce(
            func.sum(func.coalesce(ModelUsage.cost_usd, ModelUsage.reserved_usd)),
            0,
        )
        rows = (
            await uow.session.execute(
                select(BusinessUnit.id, BusinessUnit.code, amount, func.count(ModelUsage.id))
                .join(
                    ModelUsage,
                    (ModelUsage.business_unit_id == BusinessUnit.id)
                    & ModelUsage.run_id.is_not(None)  # evaluations and videos have their own budgets
                    & (ModelUsage.created_at >= start)
                    & (ModelUsage.created_at < end),
                    isouter=True,
                )
                .group_by(BusinessUnit.id, BusinessUnit.code)
                .order_by(BusinessUnit.code)
            )
        ).all()
        visible = principal.visible_business_unit_ids
        return UsageReport(
            day_start=start,
            day_end=end,
            daily_budget_usd=self._settings.agent_daily_budget_usd,
            run_budget_usd=self._settings.agent_run_budget_usd,
            spent_today_usd=spent,
            remaining_today_usd=max(Decimal(0), self._settings.agent_daily_budget_usd - spent),
            by_business_unit=[
                UnitSpend(business_unit_id=r[0], code=r[1], spent_usd=Decimal(r[2]), model_calls=int(r[3]))
                for r in rows
                if r[0] in visible
            ],
            videos_daily_budget_usd=self._settings.video_daily_budget_usd,
            videos_spent_today_usd=await budget.video_day_spend(uow.session, now=now, offset_minutes=offset),
        )
