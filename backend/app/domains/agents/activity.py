"""Read models for the office: the agent roster with a state derived from real runs, and the activity
feed (the run timelines of the caller's units, newest first)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from app.core.errors import FieldError, ValidationFailed
from app.domains.agents.controls import WorkerStatus, worker_status
from app.domains.agents.lifecycle import task_title
from app.domains.agents.registry import AGENTS
from app.domains.agents.states import ApprovalStatus, RunStatus
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import AgentControl, AgentDefinition, AgentEvent, AgentRun, Approval

RECENT_FAILURE = timedelta(hours=1)
MAX_PAGE_SIZE = 100


@dataclass(frozen=True)
class RosterEntry:
    key: str
    name: str
    enabled: bool
    state: str  # IDLE, PLANNING, WORKING, WAITING_APPROVAL, BLOCKED, FAILED, PAUSED, DISABLED
    active_runs: int
    waiting_approval_runs: int
    last_run_status: str | None
    last_run_at: datetime | None


@dataclass(frozen=True)
class AgentsOverview:
    enabled: bool
    paused_reason: str | None
    phase: int
    worker: WorkerStatus
    roster: list[RosterEntry]
    pending_approvals: int
    runs_by_status: dict[str, int]


def derive_state(
    *,
    enabled: bool,
    paused: bool,
    worker_alive: bool,
    counts: dict[str, int],
    last_status: str | None,
    last_at: datetime | None,
    now: datetime,
) -> str:
    if not enabled:
        return "DISABLED"
    if paused:
        return "PAUSED"
    in_flight = (
        counts.get(RunStatus.RECEIVED.value, 0)
        + counts.get(RunStatus.PLANNING.value, 0)
        + counts.get(RunStatus.RUNNING.value, 0)
    )
    if in_flight and not worker_alive:
        return "BLOCKED"
    if counts.get(RunStatus.RUNNING.value, 0):
        return "WORKING"
    if counts.get(RunStatus.PLANNING.value, 0) or counts.get(RunStatus.RECEIVED.value, 0):
        return "PLANNING"
    if counts.get(RunStatus.WAITING_APPROVAL.value, 0):
        return "WAITING_APPROVAL"
    if last_status == RunStatus.FAILED.value and last_at is not None and now - last_at <= RECENT_FAILURE:
        return "FAILED"
    return "IDLE"


async def agents_overview(
    uow: UnitOfWork, principal: Principal, *, units: frozenset[uuid.UUID], now: datetime
) -> AgentsOverview:
    session = uow.session
    run_units = units & principal.business_units_with(Permission.AGENT_RUNS_READ)
    approval_units = units & principal.business_units_with(Permission.APPROVALS_READ)
    controls = (await session.execute(select(AgentControl).where(AgentControl.id == 1))).scalar_one()
    definitions = {d.key: d for d in (await session.execute(select(AgentDefinition))).scalars()}
    worker = await worker_status(uow, now)

    per_agent: dict[str, dict[str, int]] = {}
    runs_by_status: dict[str, int] = {}
    if run_units:
        for agent_key, status, count in (
            await session.execute(
                select(AgentRun.agent_key, AgentRun.status, func.count())
                .where(AgentRun.business_unit_id.in_(run_units))
                .group_by(AgentRun.agent_key, AgentRun.status)
            )
        ).all():
            per_agent.setdefault(agent_key, {})[status] = int(count)
            runs_by_status[status] = runs_by_status.get(status, 0) + int(count)
    pending = 0
    if approval_units:
        pending = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(Approval)
                    .where(
                        Approval.business_unit_id.in_(approval_units),
                        Approval.status == ApprovalStatus.PENDING.value,
                    )
                )
            ).scalar_one()
        )
    roster = []
    for spec in AGENTS.values():
        definition = definitions.get(spec.key)
        enabled = bool(definition and definition.is_enabled)
        counts = per_agent.get(spec.key, {})
        last = None
        if run_units:
            last = (
                await session.execute(
                    select(AgentRun.status, AgentRun.updated_at)
                    .where(AgentRun.business_unit_id.in_(run_units), AgentRun.agent_key == spec.key)
                    .order_by(AgentRun.updated_at.desc())
                    .limit(1)
                )
            ).one_or_none()
        roster.append(
            RosterEntry(
                key=spec.key,
                name=spec.name,
                enabled=enabled,
                state=derive_state(
                    enabled=enabled,
                    paused=controls.all_runs_paused,
                    worker_alive=worker.alive,
                    counts=counts,
                    last_status=last[0] if last else None,
                    last_at=last[1] if last else None,
                    now=now,
                ),
                active_runs=sum(
                    counts.get(s.value, 0)
                    for s in (
                        RunStatus.RECEIVED,
                        RunStatus.PLANNING,
                        RunStatus.RUNNING,
                        RunStatus.WAITING_APPROVAL,
                    )
                ),
                waiting_approval_runs=counts.get(RunStatus.WAITING_APPROVAL.value, 0),
                last_run_status=last[0] if last else None,
                last_run_at=last[1] if last else None,
            )
        )
    return AgentsOverview(
        enabled=not controls.all_runs_paused,
        paused_reason=controls.reason,
        phase=1,
        worker=worker,
        roster=roster,
        pending_approvals=pending,
        runs_by_status=runs_by_status,
    )


@dataclass(frozen=True)
class ActivityItem:
    seq: int
    run_id: uuid.UUID
    business_unit_id: uuid.UUID
    task_id: uuid.UUID
    task_title: str
    agent_key: str
    event_type: str
    trust_level: str
    actor_type: str
    payload: dict[str, Any]
    created_at: datetime


@dataclass(frozen=True)
class ActivityPage:
    items: list[ActivityItem]
    next_cursor: str | None


def _cursor(value: str | None) -> int | None:
    if value is None:
        return None
    if not value.isdigit() or len(value) > 19:
        raise ValidationFailed(field_errors=[FieldError(field="cursor", code="invalid_cursor")])
    return int(value)


class ActivityService:
    def __init__(self, *, authorizer: Authorizer) -> None:
        self._authorizer = authorizer

    async def feed(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        limit: int,
        cursor: str | None,
    ) -> ActivityPage:
        units = await self._authorizer.units_for(
            principal, Permission.AGENT_RUNS_READ, business_unit_id, action="office.activity.read"
        )
        before = _cursor(cursor)
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        stmt = (
            select(AgentEvent, AgentRun)
            .join(AgentRun, AgentRun.id == AgentEvent.run_id)
            .where(AgentEvent.business_unit_id.in_(units))
        )
        if before is not None:
            stmt = stmt.where(AgentEvent.seq < before)
        rows = (await uow.session.execute(stmt.order_by(AgentEvent.seq.desc()).limit(limit + 1))).all()
        items = [
            ActivityItem(
                seq=event.seq,
                run_id=run.id,
                business_unit_id=run.business_unit_id,
                task_id=run.task_id,
                task_title=task_title(run),
                agent_key=run.agent_key,
                event_type=event.event_type,
                trust_level=event.trust_level,
                actor_type=event.actor_type,
                payload=dict(event.payload),
                created_at=event.created_at,
            )
            for event, run in rows[:limit]
        ]
        next_cursor = str(items[-1].seq) if len(rows) > limit and items else None
        return ActivityPage(items=items, next_cursor=next_cursor)
