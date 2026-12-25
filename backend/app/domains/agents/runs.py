"""Agent runs requested through the API: create (idempotent, rate-limited, budget- and kill-switch-aware),
list, detail and cancel. The worker does the planning and execution (planner.py, executor.py)."""

from __future__ import annotations

import builtins
import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.config import BaseAppSettings
from app.core.errors import (
    Conflict,
    FieldError,
    NotFound,
    PermissionDenied,
    RateLimited,
    ServiceUnavailable,
    ValidationFailed,
)
from app.core.logging import get_logger
from app.core.pagination import decode_cursor, encode_cursor
from app.core.ratelimit import RateLimiter, RateLimiterUnavailable
from app.domains.agents import budget, events, jobs
from app.domains.agents.approvals import ApprovalService, ApprovalView, user_names
from app.domains.agents.canonical import canonical_json, sha256_hex
from app.domains.agents.feedback import RatingView, can_rate, ratings_of
from app.domains.agents.lifecycle import ActorRef, finish_run, is_active, lock_run, task_title
from app.domains.agents.prompts import prompt_fingerprint, run_prompt
from app.domains.agents.registry import AGENTS
from app.domains.agents.states import ACTIVE_RUN_STATUSES, ApprovalStatus, RunMode, RunStatus
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients import drafts as client_drafts
from app.domains.creative.drafts import agent_context
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.kopi import drafts as kopi_drafts
from app.domains.stock import drafts as stock_drafts
from app.domains.tasks.service import CLOSED_STATUSES
from app.infrastructure.models import (
    AgentControl,
    AgentDefinition,
    AgentEvent,
    AgentRun,
    Approval,
    BusinessUnit,
    ModelUsage,
    Task,
    ToolExecution,
)

log = get_logger("kbt.agents.runs")

IDEMPOTENCY_KEY = re.compile(r"\A[A-Za-z0-9._:-]{8,100}\Z")
MAX_PAGE_SIZE = 100
ASSIGNABLE_TASK_STATUSES = frozenset({"DRAFT", "QUEUED"})


@dataclass(frozen=True)
class NewRun:
    task_id: uuid.UUID
    mode: RunMode
    agent_key: str
    idempotency_key: str

    def fingerprint(self) -> str:
        return sha256_hex(
            canonical_json(
                {"task_id": str(self.task_id), "mode": self.mode.value, "agent_key": self.agent_key}
            )
        )


@dataclass(frozen=True)
class RunView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    task_id: uuid.UUID
    task_title: str
    agent_key: str
    agent_version: int
    mode: str
    status: str
    requested_by_id: uuid.UUID
    requested_by_name: str
    model_alias: str
    model_id: str | None
    prompt_version: str
    plan_summary: str | None
    result_summary: str | None
    failure_code: str | None
    model_calls: int
    tool_call_count: int
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    updated_at: datetime
    can_cancel: bool


@dataclass(frozen=True)
class StepView:
    id: uuid.UUID
    step_index: int
    tool_name: str
    tool_version: int
    risk_level: str
    requires_approval: bool
    input: dict[str, Any]
    input_hash: str
    policy_decision: str
    policy_reason: str | None
    status: str
    output: dict[str, Any] | None
    error_code: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    feedback: RatingView | None
    can_rate: bool


@dataclass(frozen=True)
class EventView:
    seq: int
    event_type: str
    trust_level: str
    actor_type: str
    actor_user_id: uuid.UUID | None
    payload: dict[str, Any]
    created_at: datetime


@dataclass(frozen=True)
class UsageView:
    id: uuid.UUID
    status: str
    model_id: str | None
    reserved_usd: Decimal
    cost_usd: Decimal | None
    input_tokens: int | None
    output_tokens: int | None
    cache_read_tokens: int | None
    cache_write_tokens: int | None
    stop_reason: str | None
    outcome: str | None
    created_at: datetime
    settled_at: datetime | None


@dataclass(frozen=True)
class RunDetail:
    run: RunView
    steps: list[StepView]
    approvals: list[ApprovalView]
    events: list[EventView]
    usage: list[UsageView]


@dataclass(frozen=True)
class RunPage:
    items: list[RunView]
    next_cursor: str | None


@dataclass(frozen=True)
class CreatedRun:
    run: RunView
    replayed: bool


def _run_view(run: AgentRun, names: dict[uuid.UUID, str], principal: Principal) -> RunView:
    return RunView(
        id=run.id,
        business_unit_id=run.business_unit_id,
        task_id=run.task_id,
        task_title=task_title(run),
        agent_key=run.agent_key,
        agent_version=run.agent_version,
        mode=run.mode,
        status=run.status,
        requested_by_id=run.requested_by,
        requested_by_name=names.get(run.requested_by, "?"),
        model_alias=run.model_alias,
        model_id=run.model_id,
        prompt_version=run.prompt_version,
        plan_summary=run.plan_summary,
        result_summary=run.result_summary,
        failure_code=run.failure_code,
        model_calls=run.model_calls,
        tool_call_count=run.tool_call_count,
        input_tokens=run.input_tokens,
        output_tokens=run.output_tokens,
        cost_usd=run.cost_usd,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        updated_at=run.updated_at,
        can_cancel=is_active(run) and _may_cancel(principal, run),
    )


def _may_cancel(principal: Principal, run: AgentRun) -> bool:
    return run.requested_by == principal.user_id or principal.has_global(Permission.AGENTS_MANAGE)


def snapshot_of(task: Task, unit: BusinessUnit) -> dict[str, Any]:
    """What the agent may see of the task: the brief, frozen at request time (untrusted user content).
    ``creative_snapshot`` adds the task's creative project, if any, ``stock_snapshot`` its stock item, and so
    on for each kind of work."""
    return {
        "task": {
            "id": str(task.id),
            "title": task.title,
            "description": task.description,
            "priority": task.priority,
            "due_at": task.due_at.isoformat() if task.due_at else None,
            "status": task.status,
        },
        "business_unit": {"id": str(unit.id), "code": unit.code, "name": unit.name},
    }


async def creative_snapshot(session: AsyncSession, principal: Principal, task: Task) -> dict[str, Any]:
    """The task's creative project and its usable assets, frozen at request time. The agent is never shown
    more than the requester may read: the project needs ``creative.read`` in the task's unit, the asset
    catalog also ``assets.read``."""
    unit = task.business_unit_id
    if not principal.can_in_business_unit(Permission.CREATIVE_READ, unit):
        return {"creative_project": None, "asset_catalog": []}
    return await agent_context(
        session,
        task_id=task.id,
        business_unit_id=unit,
        with_catalog=principal.can_in_business_unit(Permission.ASSETS_READ, unit),
    )


async def stock_snapshot(
    session: AsyncSession, principal: Principal, task: Task, today: date
) -> dict[str, Any]:
    """Whether the task is stock work the requester may draft for (``stock.edit`` in the stock unit), its one
    linked item when they may read it (``stock.read``), and what a new idea may build on, frozen at request
    time (docs/phase-3/DESIGN.md section 10, docs/phase-6/DESIGN.md section 5.4)."""
    unit = task.business_unit_id
    return await stock_drafts.stock_context(
        session,
        task_id=task.id,
        business_unit_id=unit,
        can_edit=principal.can_in_business_unit(Permission.STOCK_EDIT, unit),
        can_read=principal.can_in_business_unit(Permission.STOCK_READ, unit),
        can_read_royalties=principal.can_in_business_unit(Permission.STOCK_ROYALTIES_READ, unit),
        today=today,
    )


async def client_snapshot(session: AsyncSession, principal: Principal, task: Task) -> dict[str, Any]:
    """Whether the task is Client Services work the requester may draft for (``clients.edit`` in that unit),
    and, for a task linked to a client, the client, project and packages the run may draft about, frozen at
    request time (docs/phase-4/DESIGN.md section 10)."""
    unit = task.business_unit_id
    return await client_drafts.client_context(
        session,
        task_id=task.id,
        business_unit_id=unit,
        can_edit=principal.can_in_business_unit(Permission.CLIENTS_EDIT, unit),
    )


async def kopi_snapshot(
    session: AsyncSession, principal: Principal, task: Task, now: datetime
) -> dict[str, Any]:
    """Whether the task is KOPI BUKA TUTUP work, and the codes and names a draft may name when the requester
    may read the catalog and either costs or reports in that unit, frozen at request time
    (docs/phase-5/DESIGN.md section 10). Never a cost, price, fee, stock level, order or customer."""
    unit = task.business_unit_id
    can = principal.can_in_business_unit
    return await kopi_drafts.kopi_context(
        session,
        business_unit_id=unit,
        can_draft=can(Permission.KOPI_CATALOG_READ, unit)
        and (can(Permission.KOPI_COSTS_READ, unit) or can(Permission.KOPI_REPORTS_READ, unit)),
        now=now,
    )


class RunService:
    def __init__(
        self,
        *,
        authorizer: Authorizer,
        clock: Clock,
        settings: BaseAppSettings,
        limiter: RateLimiter,
        approvals: ApprovalService,
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._settings = settings
        self._limiter = limiter
        self._approvals = approvals

    # ------------------------------------------------------------------ create
    async def _replay(self, uow: UnitOfWork, principal: Principal, new: NewRun) -> CreatedRun | None:
        existing = (
            await uow.session.execute(
                select(AgentRun).where(
                    AgentRun.requested_by == principal.user_id,
                    AgentRun.idempotency_key == new.idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            return None
        if existing.request_fingerprint != new.fingerprint():
            raise Conflict(
                "This Idempotency-Key was used for a different request.", code="IDEMPOTENCY_KEY_REUSED"
            )
        names = await user_names(uow.session, {existing.requested_by})
        return CreatedRun(run=_run_view(existing, names, principal), replayed=True)

    async def create(self, uow: UnitOfWork, principal: Principal, new: NewRun) -> CreatedRun:
        if not IDEMPOTENCY_KEY.match(new.idempotency_key):
            raise ValidationFailed(field_errors=[FieldError(field="Idempotency-Key", code="invalid")])
        spec = AGENTS.get(new.agent_key)
        if spec is None:
            raise ValidationFailed(field_errors=[FieldError(field="agent_key", code="unknown_agent")])
        session = uow.session

        replay = await self._replay(uow, principal, new)
        if replay is not None:
            return replay

        # Lock the task first (lock order: task, run, approvals) so a concurrent edit cannot close it
        # while the run is being created. Tasks outside the caller's readable units are "not found".
        readable = principal.business_units_with(Permission.TASKS_READ)
        task = (
            await session.execute(
                select(Task)
                .where(Task.id == new.task_id, Task.business_unit_id.in_(readable))
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if task is None:
            raise NotFound()
        # A concurrent retry with the same key may have created the run while this request waited for the
        # task lock: look again, so it is replayed instead of refused as "already active".
        replay = await self._replay(uow, principal, new)
        if replay is not None:
            return replay
        if not principal.can_in_business_unit(Permission.AGENT_RUNS_CREATE, task.business_unit_id):
            raise await self._authorizer.deny(
                principal,
                action="agent_run.create",
                reason="permission_denied",
                error=PermissionDenied(),
                permission=Permission.AGENT_RUNS_CREATE,
                business_unit_id=task.business_unit_id,
                resource_type="task",
                resource_id=str(task.id),
            )

        try:
            decision = await self._limiter.hit(
                "agent_runs",
                str(principal.user_id),
                limit=self._settings.agent_runs_per_user_per_hour,
                window_seconds=3600,
            )
        except RateLimiterUnavailable as exc:  # spend control fails closed
            log.error("run_rate_limiter_unavailable", error=str(exc))
            raise ServiceUnavailable() from exc
        if not decision.allowed:
            raise RateLimited(headers={"Retry-After": str(decision.retry_after_seconds)})

        controls = (await session.execute(select(AgentControl).where(AgentControl.id == 1))).scalar_one()
        if controls.all_runs_paused:
            raise Conflict("AI agents are paused by an administrator.", code="AGENTS_PAUSED")
        definition = (
            await session.execute(select(AgentDefinition).where(AgentDefinition.key == spec.key))
        ).scalar_one_or_none()
        if definition is None or not definition.is_enabled:
            raise Conflict("This agent is disabled.", code="AGENT_DISABLED")
        if task.status in CLOSED_STATUSES:
            raise Conflict("The task is closed.", code="TASK_CLOSED")
        active = (
            await session.execute(
                select(AgentRun.id).where(
                    AgentRun.task_id == task.id, AgentRun.status.in_([s.value for s in ACTIVE_RUN_STATUSES])
                )
            )
        ).first()
        if active is not None:
            raise Conflict("This task already has an active agent run.", code="RUN_ALREADY_ACTIVE")
        now = self._clock.now()
        spent = await budget.day_spend(
            session, now=now, offset_minutes=self._settings.agent_budget_utc_offset_minutes
        )
        if spent >= self._settings.agent_daily_budget_usd:
            raise Conflict("Today's AI budget is used up.", code="BUDGET_EXHAUSTED")

        unit = (
            await session.execute(select(BusinessUnit).where(BusinessUnit.id == task.business_unit_id))
        ).scalar_one()
        snapshot = (
            snapshot_of(task, unit)
            | await creative_snapshot(session, principal, task)
            | await stock_snapshot(session, principal, task, now.date())
            | await client_snapshot(session, principal, task)
            | await kopi_snapshot(session, principal, task, now)
        )
        run = AgentRun(
            id=uuid.uuid4(),
            business_unit_id=task.business_unit_id,
            task_id=task.id,
            agent_key=spec.key,
            agent_version=spec.version,
            mode=new.mode.value,
            status=RunStatus.RECEIVED.value,
            requested_by=principal.user_id,
            requester_session_id=principal.session.id,
            requester_mfa=principal.session.mfa_authenticated,
            idempotency_key=new.idempotency_key,
            request_fingerprint=new.fingerprint(),
            model_alias=spec.model_alias,
            model_id=None,
            prompt_version=spec.prompt_version,
            prompt_sha256=prompt_fingerprint(
                *run_prompt(spec, snapshot, requester=principal, business_unit_id=task.business_unit_id)
            ),
            input_snapshot=snapshot,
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
            max_attempts=self._settings.agent_job_max_attempts,
        )
        await events.append(
            session,
            run_id=run.id,
            business_unit_id=run.business_unit_id,
            event_type="run.created",
            trust=events.Trust.USER,
            actor=events.EventActor.USER,
            actor_user_id=principal.user_id,
            now=now,
            payload={"mode": run.mode, "agent_key": run.agent_key, "task_id": run.task_id},
        )
        uow.record(
            AuditEvent(
                action="agent_run.create",
                resource_type="agent_run",
                resource_id=str(run.id),
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                business_unit_id=run.business_unit_id,
                run_id=run.id,
                metadata={
                    "task_id": str(task.id),
                    "mode": run.mode,
                    "agent_key": run.agent_key,
                    "agent_version": run.agent_version,
                    "prompt_version": run.prompt_version,
                    "prompt_sha256": run.prompt_sha256,
                },
            )
        )
        return CreatedRun(
            run=_run_view(run, {principal.user_id: principal.display_name}, principal), replayed=False
        )

    # ------------------------------------------------------------------ reads
    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        task_id: uuid.UUID | None,
        status: str | None,
        limit: int,
        cursor: str | None,
    ) -> RunPage:
        units = await self._authorizer.units_for(
            principal, Permission.AGENT_RUNS_READ, business_unit_id, action="agent_run.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        stmt = select(AgentRun).where(AgentRun.business_unit_id.in_(units))
        if task_id is not None:
            stmt = stmt.where(AgentRun.task_id == task_id)
        if status is not None:
            stmt = stmt.where(AgentRun.status == status)
        if cursor:
            created_at, run_id = decode_cursor(cursor)
            stmt = stmt.where(
                (AgentRun.created_at < created_at)
                | ((AgentRun.created_at == created_at) & (AgentRun.id < run_id))
            )
        stmt = stmt.order_by(AgentRun.created_at.desc(), AgentRun.id.desc()).limit(limit + 1)
        rows = list((await uow.session.execute(stmt)).scalars().all())
        names = await user_names(uow.session, {r.requested_by for r in rows})
        items = [_run_view(r, names, principal) for r in rows[:limit]]
        next_cursor = (
            encode_cursor(items[-1].created_at, items[-1].id) if len(rows) > limit and items else None
        )
        return RunPage(items=items, next_cursor=next_cursor)

    async def _visible(self, uow: UnitOfWork, principal: Principal, run_id: uuid.UUID) -> AgentRun:
        units = principal.business_units_with(Permission.AGENT_RUNS_READ)
        run = (
            await uow.session.execute(
                select(AgentRun).where(AgentRun.id == run_id, AgentRun.business_unit_id.in_(units))
            )
        ).scalar_one_or_none()
        if run is None:
            raise NotFound()
        return run

    async def get(self, uow: UnitOfWork, principal: Principal, run_id: uuid.UUID) -> RunDetail:
        run = await self._visible(uow, principal, run_id)
        session = uow.session
        steps = (
            (
                await session.execute(
                    select(ToolExecution)
                    .where(ToolExecution.run_id == run.id)
                    .order_by(ToolExecution.step_index)
                )
            )
            .scalars()
            .all()
        )
        approvals = (
            await self._approvals.views_for_run(uow, principal, run)
            if principal.can_in_business_unit(Permission.APPROVALS_READ, run.business_unit_id)
            else []
        )
        event_rows = (
            (
                await session.execute(
                    select(AgentEvent).where(AgentEvent.run_id == run.id).order_by(AgentEvent.seq)
                )
            )
            .scalars()
            .all()
        )
        usage_rows = (
            (
                await session.execute(
                    select(ModelUsage)
                    .where(ModelUsage.run_id == run.id)
                    .order_by(ModelUsage.created_at, ModelUsage.id)
                )
            )
            .scalars()
            .all()
        )
        names = await user_names(session, {run.requested_by})
        ratings = await ratings_of(session, [step.id for step in steps])
        return RunDetail(
            run=_run_view(run, names, principal),
            steps=[
                StepView(
                    id=s.id,
                    step_index=s.step_index,
                    tool_name=s.tool_name,
                    tool_version=s.tool_version,
                    risk_level=s.risk_level,
                    requires_approval=s.requires_approval,
                    input=dict(s.input),
                    input_hash=s.input_hash,
                    policy_decision=s.policy_decision,
                    policy_reason=s.policy_reason,
                    status=s.status,
                    output=dict(s.output) if s.output is not None else None,
                    error_code=s.error_code,
                    created_at=s.created_at,
                    started_at=s.started_at,
                    finished_at=s.finished_at,
                    feedback=ratings.get(s.id),
                    can_rate=can_rate(principal, s),
                )
                for s in steps
            ],
            approvals=approvals,
            events=[
                EventView(
                    seq=e.seq,
                    event_type=e.event_type,
                    trust_level=e.trust_level,
                    actor_type=e.actor_type,
                    actor_user_id=e.actor_user_id,
                    payload=dict(e.payload),
                    created_at=e.created_at,
                )
                for e in event_rows
            ],
            usage=[
                UsageView(
                    id=u.id,
                    status=u.status,
                    model_id=u.model_id,
                    reserved_usd=u.reserved_usd,
                    cost_usd=u.cost_usd,
                    input_tokens=u.input_tokens,
                    output_tokens=u.output_tokens,
                    cache_read_tokens=u.cache_read_tokens,
                    cache_write_tokens=u.cache_write_tokens,
                    stop_reason=u.stop_reason,
                    outcome=u.outcome,
                    created_at=u.created_at,
                    settled_at=u.settled_at,
                )
                for u in usage_rows
            ],
        )

    # ------------------------------------------------------------------ cancel
    async def cancel(
        self, uow: UnitOfWork, principal: Principal, run_id: uuid.UUID, *, reason: str | None
    ) -> RunView:
        visible = await self._visible(uow, principal, run_id)
        if not _may_cancel(principal, visible):
            raise await self._authorizer.deny(
                principal,
                action="agent_run.cancel",
                reason="not_requester",
                error=PermissionDenied(),
                permission=Permission.AGENTS_MANAGE,
                business_unit_id=visible.business_unit_id,
                resource_type="agent_run",
                resource_id=str(visible.id),
            )
        run = await lock_run(uow.session, visible.id)
        if run is None:
            raise NotFound()
        if not is_active(run):
            raise Conflict("The run has already finished.", code="RUN_FINISHED")
        await finish_run(
            uow,
            run,
            status=RunStatus.CANCELLED,
            now=self._clock.now(),
            actor=ActorRef(ActorType.USER, principal.user_id, principal.session.id),
            cancel_reason=reason,
            audit_action="agent_run.cancel",
        )
        names = await user_names(uow.session, {run.requested_by})
        return _run_view(run, names, principal)

    async def pending_approval_counts(
        self, uow: UnitOfWork, run_ids: builtins.list[uuid.UUID]
    ) -> dict[uuid.UUID, int]:
        if not run_ids:
            return {}
        rows = (
            await uow.session.execute(
                select(Approval.run_id, func.count())
                .where(Approval.run_id.in_(run_ids), Approval.status == ApprovalStatus.PENDING.value)
                .group_by(Approval.run_id)
            )
        ).all()
        return {row[0]: int(row[1]) for row in rows}
