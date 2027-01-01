"""How an agent run comes to be, for a person (``runs.py``) and for an automation (``domains/automations``).

The caller has locked or just made the task, decided that the requester may start a run on it, and frozen what
the agent will see. What holds for every run is here: the kill switch, the agent's own switch, an open task
without another active run, and money left today.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import BaseAppSettings
from app.core.errors import Conflict
from app.domains.agents import budget, events, jobs
from app.domains.agents.narrowing import effective_spec
from app.domains.agents.prompts import prompt_fingerprint, run_prompt
from app.domains.agents.registry import AgentSpec
from app.domains.agents.states import ACTIVE_RUN_STATUSES, RunMode, RunStatus
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.principal import Actor
from app.domains.tasks.service import CLOSED_STATUSES
from app.infrastructure.models import AgentControl, AgentDefinition, AgentRun, Task

ASSIGNABLE_TASK_STATUSES = frozenset({"DRAFT", "QUEUED"})


@dataclass(frozen=True)
class Requester:
    """On whose permissions the run acts. A person starts it in their session (``USER``). An automation starts
    it for the Owner who switched it on (``SYSTEM``, no session); ``mfa`` then stands for that Owner's
    step-up, which lasts as long as the consent."""

    actor: Actor
    session_id: uuid.UUID | None
    mfa: bool
    actor_type: ActorType


async def create_run(
    uow: UnitOfWork,
    *,
    task: Task,
    requester: Requester,
    spec: AgentSpec,
    mode: RunMode,
    idempotency_key: str,
    fingerprint: str,
    snapshot: Mapping[str, Any],
    settings: BaseAppSettings,
    now: datetime,
    automation_firing_id: uuid.UUID | None = None,
) -> AgentRun:
    session = uow.session
    spec = effective_spec(spec, snapshot)  # as the worker will: the prompt's fingerprint is of what is sent
    await _ensure_startable(session, task, spec, settings, now)
    user_id = requester.actor.user_id
    system, tools = run_prompt(
        spec, snapshot, requester=requester.actor, business_unit_id=task.business_unit_id
    )
    run = AgentRun(
        id=uuid.uuid4(),
        business_unit_id=task.business_unit_id,
        task_id=task.id,
        agent_key=spec.key,
        agent_version=spec.version,
        mode=mode.value,
        status=RunStatus.RECEIVED.value,
        requested_by=user_id,
        requester_session_id=requester.session_id,
        requester_mfa=requester.mfa,
        automation_firing_id=automation_firing_id,
        idempotency_key=idempotency_key,
        request_fingerprint=fingerprint,
        model_alias=spec.model_alias,
        model_id=None,
        prompt_version=spec.prompt_version,
        prompt_sha256=prompt_fingerprint(system, tools),
        input_snapshot=dict(snapshot),
        plan_summary=None,
        result_summary=None,
        model_calls=0,
        tool_call_count=0,
        input_tokens=0,
        output_tokens=0,
        cache_read_tokens=0,
        cache_write_tokens=0,
        cost_usd=Decimal(0),
        failure_code=None,
        cancelled_by=None,
        cancel_reason=None,
        deadline_at=None,
        created_at=now,
        started_at=None,
        finished_at=None,
        updated_at=now,
        version=1,
    )
    session.add(run)
    try:
        await session.flush()
    except IntegrityError as exc:  # a concurrent request won the race (same key on another task)
        raise Conflict("A concurrent request created a run first.", code="RUN_ALREADY_ACTIVE") from exc
    if task.status in ASSIGNABLE_TASK_STATUSES:
        task.status = "ASSIGNED"
    task.assigned_agent_key = spec.key
    task.updated_at = now
    task.version += 1
    await jobs.enqueue(
        session,
        run_id=run.id,
        business_unit_id=run.business_unit_id,
        kind=jobs.JobKind.PLAN,
        now=now,
        max_attempts=settings.agent_job_max_attempts,
    )
    by_person = requester.actor_type is ActorType.USER
    origin = {} if automation_firing_id is None else {"automation_firing_id": str(automation_firing_id)}
    await events.append(
        session,
        run_id=run.id,
        business_unit_id=run.business_unit_id,
        event_type="run.created",
        trust=events.Trust.USER if by_person else events.Trust.SYSTEM,
        actor=events.EventActor.USER if by_person else events.EventActor.SYSTEM,
        actor_user_id=user_id,
        now=now,
        payload={"mode": run.mode, "agent_key": run.agent_key, "task_id": run.task_id, **origin},
    )
    uow.record(
        AuditEvent(
            action="agent_run.create",
            resource_type="agent_run",
            resource_id=str(run.id),
            outcome=Outcome.SUCCESS,
            actor_type=requester.actor_type,
            actor_user_id=user_id,
            actor_session_id=requester.session_id,
            business_unit_id=run.business_unit_id,
            run_id=run.id,
            metadata={
                "task_id": str(task.id),
                "mode": run.mode,
                "agent_key": run.agent_key,
                "agent_version": run.agent_version,
                "prompt_version": run.prompt_version,
                "prompt_sha256": run.prompt_sha256,
                **origin,
            },
        )
    )
    return run


async def _ensure_startable(
    session: AsyncSession, task: Task, spec: AgentSpec, settings: BaseAppSettings, now: datetime
) -> None:
    if not settings.ai_installed:
        raise Conflict("AI is not installed on this server.", code="AI_NOT_INSTALLED")
    controls = (await session.execute(select(AgentControl).where(AgentControl.id == 1))).scalar_one()
    if controls.all_runs_paused:
        raise Conflict("AI agents are paused by an administrator.", code="AGENTS_PAUSED")
    enabled = (
        await session.execute(select(AgentDefinition.is_enabled).where(AgentDefinition.key == spec.key))
    ).scalar_one_or_none()
    if not enabled:
        raise Conflict("This agent is disabled.", code="AGENT_DISABLED")
    if task.status in CLOSED_STATUSES:
        raise Conflict("The task is closed.", code="TASK_CLOSED")
    active = await session.execute(
        select(AgentRun.id).where(
            AgentRun.task_id == task.id, AgentRun.status.in_([s.value for s in ACTIVE_RUN_STATUSES])
        )
    )
    if active.first() is not None:
        raise Conflict("This task already has an active agent run.", code="RUN_ALREADY_ACTIVE")
    spent = await budget.day_spend(session, now=now, offset_minutes=settings.agent_budget_utc_offset_minutes)
    if spent >= settings.agent_daily_budget_usd:
        raise Conflict("Today's AI budget is used up.", code="BUDGET_EXHAUSTED")
