"""Risk-tiered human approvals (ADR-010, rule B).

* MEDIUM: ``approvals.decide`` in the run's unit plus the tool's own permission there; the requester may
  approve their own run.
* HIGH/CRITICAL: ``approvals.decide_high`` (GLOBAL) plus the tool's permission, a fresh MFA step-up, and
  no self-approval unless the decider holds the Owner role globally (nobody ranks above the Owner).
* An approval binds the exact payload: the approver must echo the ``payload_hash`` they were shown, and
  the executor recomputes it from the stored step input before consuming the approval.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, NotFound, PermissionDenied, StepUpRequired
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.agents import events, jobs
from app.domains.agents.lifecycle import ActorRef, finish_run, lock_run, task_title, touch
from app.domains.agents.notifications import NotificationKind, approval_link, notify
from app.domains.agents.registry import AGENTS
from app.domains.agents.states import ApprovalStatus, RunStatus
from app.domains.agents.tools import TOOLS, RiskLevel
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission, RoleCode
from app.domains.identity.principal import Actor, Principal
from app.domains.identity.sessions import active_business_unit_ids, load_grants_of_active_users
from app.infrastructure.models import AgentControl, AgentRun, Approval, ToolExecution, User

MAX_PAGE_SIZE = 100


class Decider(Protocol):
    @property
    def user_id(self) -> uuid.UUID: ...

    def has_global(self, permission: Permission) -> bool: ...

    def can_in_business_unit(self, permission: Permission, business_unit_id: uuid.UUID) -> bool: ...

    def holds_global_role(self, role: RoleCode) -> bool: ...


def high_risk(risk: str) -> bool:
    return risk in (RiskLevel.HIGH.value, RiskLevel.CRITICAL.value)


def decision_denial(
    decider: Decider, *, risk: str, tool_name: str, business_unit_id: uuid.UUID
) -> str | None:
    """Why ``decider`` may not decide this approval (None when eligible). MFA freshness is separate."""
    tool = TOOLS.get(tool_name)
    if tool is None:
        return "unknown_tool"
    if high_risk(risk):
        if not decider.has_global(Permission.APPROVALS_DECIDE_HIGH):
            return "permission_denied"
    elif not decider.can_in_business_unit(Permission.APPROVALS_DECIDE, business_unit_id):
        return "permission_denied"
    if not all(decider.can_in_business_unit(p, business_unit_id) for p in tool.permissions):
        return "tool_permission_denied"
    return None


def self_approval_denied(decider: Decider, *, risk: str, requested_by: uuid.UUID) -> bool:
    return (
        high_risk(risk) and decider.user_id == requested_by and not decider.holds_global_role(RoleCode.OWNER)
    )


async def create_for_step(
    session: AsyncSession,
    *,
    run: AgentRun,
    step: ToolExecution,
    summary: str,
    now: datetime,
    ttl_seconds: int,
) -> Approval:
    approval = Approval(
        id=uuid.uuid4(),
        business_unit_id=run.business_unit_id,
        run_id=run.id,
        step_id=step.id,
        tool_name=step.tool_name,
        risk_level=step.risk_level,
        status=ApprovalStatus.PENDING.value,
        summary=summary[:300],
        payload=step.input,
        payload_hash=step.input_hash,
        requested_by=run.requested_by,
        requested_at=now,
        expires_at=now + timedelta(seconds=ttl_seconds),
        decided_by=None,
        decided_at=None,
        decision_session_id=None,
        decision_mfa_at=None,
        decision_reason=None,
        consumed_at=None,
        version=1,
    )
    session.add(approval)
    await session.flush()
    return approval


async def eligible_deciders(session: AsyncSession, approval: Approval) -> set[uuid.UUID]:
    """Active users who could decide this approval (MFA step-up is checked at decision time)."""
    units = await active_business_unit_ids(session)
    eligible: set[uuid.UUID] = set()
    for user_id, grants in (await load_grants_of_active_users(session)).items():
        actor = Actor(user_id, grants, units)
        if decision_denial(
            actor,
            risk=approval.risk_level,
            tool_name=approval.tool_name,
            business_unit_id=approval.business_unit_id,
        ) is None and not self_approval_denied(
            actor, risk=approval.risk_level, requested_by=approval.requested_by
        ):
            eligible.add(user_id)
    return eligible


async def notify_deciders(
    session: AsyncSession, run: AgentRun, approvals: list[Approval], now: datetime
) -> None:
    for approval in approvals:
        await notify(
            session,
            business_unit_id=run.business_unit_id,
            recipients=await eligible_deciders(session, approval),
            kind=NotificationKind.APPROVAL_REQUESTED,
            title=f"Persetujuan diperlukan ({approval.risk_level}): {task_title(run)}",
            body=approval.summary,
            link_path=approval_link(approval.id),
            now=now,
            run_id=run.id,
            approval_id=approval.id,
        )


# ---------------------------------------------------------------------- API
@dataclass(frozen=True)
class ApprovalView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    run_id: uuid.UUID
    step_id: uuid.UUID
    task_id: uuid.UUID
    task_title: str
    tool_name: str
    risk_level: str
    status: str
    summary: str
    payload: dict[str, Any]
    payload_hash: str
    requested_by_id: uuid.UUID
    requested_by_name: str
    requested_at: datetime
    expires_at: datetime
    decided_by_id: uuid.UUID | None
    decided_by_name: str | None
    decided_at: datetime | None
    decision_reason: str | None
    can_decide: bool
    requires_step_up: bool
    self_approval: bool


@dataclass(frozen=True)
class ApprovalPage:
    items: list[ApprovalView]
    next_cursor: str | None


async def user_names(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    rows = (await session.execute(select(User.id, User.display_name).where(User.id.in_(ids)))).all()
    return {row.id: row.display_name for row in rows}


class ApprovalService:
    def __init__(
        self,
        *,
        authorizer: Authorizer,
        clock: Clock,
        max_job_attempts: int,
        has_fresh_mfa: Callable[[Principal], bool],
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._max_job_attempts = max_job_attempts
        self._has_fresh_mfa = has_fresh_mfa

    # ------------------------------------------------------------------ reads
    async def _views(
        self, uow: UnitOfWork, principal: Principal, rows: list[tuple[Approval, AgentRun]]
    ) -> list[ApprovalView]:
        names = await user_names(
            uow.session,
            {a.requested_by for a, _ in rows} | {a.decided_by for a, _ in rows if a.decided_by is not None},
        )
        views = []
        for approval, run in rows:
            denial = decision_denial(
                principal,
                risk=approval.risk_level,
                tool_name=approval.tool_name,
                business_unit_id=approval.business_unit_id,
            )
            self_denied = self_approval_denied(
                principal, risk=approval.risk_level, requested_by=approval.requested_by
            )
            views.append(
                ApprovalView(
                    id=approval.id,
                    business_unit_id=approval.business_unit_id,
                    run_id=approval.run_id,
                    step_id=approval.step_id,
                    task_id=run.task_id,
                    task_title=task_title(run),
                    tool_name=approval.tool_name,
                    risk_level=approval.risk_level,
                    status=approval.status,
                    summary=approval.summary,
                    payload=dict(approval.payload),
                    payload_hash=approval.payload_hash,
                    requested_by_id=approval.requested_by,
                    requested_by_name=names.get(approval.requested_by, "?"),
                    requested_at=approval.requested_at,
                    expires_at=approval.expires_at,
                    decided_by_id=approval.decided_by,
                    decided_by_name=names.get(approval.decided_by) if approval.decided_by else None,
                    decided_at=approval.decided_at,
                    decision_reason=approval.decision_reason,
                    can_decide=approval.status == ApprovalStatus.PENDING.value
                    and denial is None
                    and not self_denied,
                    requires_step_up=high_risk(approval.risk_level),
                    self_approval=approval.requested_by == principal.user_id,
                )
            )
        return views

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        status: str | None,
        limit: int,
        cursor: str | None,
    ) -> ApprovalPage:
        units = await self._authorizer.units_for(
            principal, Permission.APPROVALS_READ, business_unit_id, action="approval.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        stmt = (
            select(Approval, AgentRun)
            .join(AgentRun, AgentRun.id == Approval.run_id)
            .where(Approval.business_unit_id.in_(units))
        )
        if status is not None:
            stmt = stmt.where(Approval.status == status)
        if cursor:
            requested_at, approval_id = decode_cursor(cursor)
            stmt = stmt.where(
                (Approval.requested_at < requested_at)
                | ((Approval.requested_at == requested_at) & (Approval.id < approval_id))
            )
        stmt = stmt.order_by(Approval.requested_at.desc(), Approval.id.desc()).limit(limit + 1)
        rows = [(a, r) for a, r in (await uow.session.execute(stmt)).all()]
        items = await self._views(uow, principal, rows[:limit])
        next_cursor = (
            encode_cursor(items[-1].requested_at, items[-1].id) if len(rows) > limit and items else None
        )
        return ApprovalPage(items=items, next_cursor=next_cursor)

    async def _visible(
        self, uow: UnitOfWork, principal: Principal, approval_id: uuid.UUID
    ) -> tuple[Approval, AgentRun]:
        units = principal.business_units_with(Permission.APPROVALS_READ)
        row = (
            await uow.session.execute(
                select(Approval, AgentRun)
                .join(AgentRun, AgentRun.id == Approval.run_id)
                .where(Approval.id == approval_id, Approval.business_unit_id.in_(units))
            )
        ).one_or_none()
        if row is None:
            raise NotFound()  # out of scope and unknown look the same
        return row[0], row[1]

    async def get(self, uow: UnitOfWork, principal: Principal, approval_id: uuid.UUID) -> ApprovalView:
        approval, run = await self._visible(uow, principal, approval_id)
        return (await self._views(uow, principal, [(approval, run)]))[0]

    async def views_for_run(
        self, uow: UnitOfWork, principal: Principal, run: AgentRun
    ) -> builtins.list[ApprovalView]:
        rows = (
            (
                await uow.session.execute(
                    select(Approval)
                    .join(ToolExecution, ToolExecution.id == Approval.step_id)
                    .where(Approval.run_id == run.id)
                    .order_by(ToolExecution.step_index)  # one plan's approvals share a timestamp
                )
            )
            .scalars()
            .all()
        )
        return await self._views(uow, principal, [(a, run) for a in rows])

    async def pending_decidable_count(self, uow: UnitOfWork, principal: Principal) -> int:
        units = principal.business_units_with(Permission.APPROVALS_READ)
        if not units:
            return 0
        rows = (
            (
                await uow.session.execute(
                    select(Approval).where(
                        Approval.business_unit_id.in_(units), Approval.status == ApprovalStatus.PENDING.value
                    )
                )
            )
            .scalars()
            .all()
        )
        decidable = [
            a
            for a in rows
            if decision_denial(
                principal,
                risk=a.risk_level,
                tool_name=a.tool_name,
                business_unit_id=a.business_unit_id,
            )
            is None
            and not self_approval_denied(principal, risk=a.risk_level, requested_by=a.requested_by)
        ]
        return len(decidable)

    # ------------------------------------------------------------------ decisions
    async def _lock_for_decision(
        self, uow: UnitOfWork, principal: Principal, approval_id: uuid.UUID, *, action: str, approve: bool
    ) -> tuple[Approval, AgentRun]:
        approval, _ = await self._visible(uow, principal, approval_id)
        denial = decision_denial(
            principal,
            risk=approval.risk_level,
            tool_name=approval.tool_name,
            business_unit_id=approval.business_unit_id,
        )
        if (
            denial is None
            and approve
            and self_approval_denied(principal, risk=approval.risk_level, requested_by=approval.requested_by)
        ):
            denial = "self_approval_forbidden"
        if denial is not None:
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason=denial,
                error=PermissionDenied(),
                business_unit_id=approval.business_unit_id,
                resource_type="approval",
                resource_id=str(approval.id),
            )
        # ADR-010: whoever decides a HIGH/CRITICAL action, either way, needs a fresh MFA step-up.
        if high_risk(approval.risk_level) and not self._has_fresh_mfa(principal):
            raise StepUpRequired()
        # Lock order: run, then approval (the executor and cancel use the same order).
        run = await lock_run(uow.session, approval.run_id)
        locked = (
            await uow.session.execute(
                select(Approval)
                .where(Approval.id == approval.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if run is None or locked is None:
            raise NotFound()
        if locked.status != ApprovalStatus.PENDING.value:
            raise Conflict("This approval has already been decided.", code="APPROVAL_NOT_PENDING")
        if run.status != RunStatus.WAITING_APPROVAL.value:
            raise Conflict("The run is no longer waiting for approval.", code="RUN_NOT_WAITING_APPROVAL")
        return locked, run

    def _decided(
        self, approval: Approval, principal: Principal, status: ApprovalStatus, reason: str | None
    ) -> datetime:
        now = self._clock.now()
        approval.status = status.value
        approval.decided_by = principal.user_id
        approval.decided_at = now
        approval.decision_session_id = principal.session.id
        approval.decision_mfa_at = (
            principal.session.auth_time if principal.session.mfa_authenticated else None
        )
        approval.decision_reason = reason[:500] if reason else None
        approval.version += 1
        return now

    async def approve(
        self,
        uow: UnitOfWork,
        principal: Principal,
        approval_id: uuid.UUID,
        *,
        payload_hash: str,
        reason: str | None,
    ) -> ApprovalView:
        approval, run = await self._lock_for_decision(
            uow, principal, approval_id, action="approval.approve", approve=True
        )
        if approval.expires_at <= self._clock.now():
            raise Conflict("This approval has expired.", code="APPROVAL_EXPIRED")
        if payload_hash != approval.payload_hash:
            raise Conflict(
                "The payload changed since it was shown. Reload and review it again.", code="PAYLOAD_MISMATCH"
            )
        controls = (await uow.session.execute(select(AgentControl).where(AgentControl.id == 1))).scalar_one()
        if controls.all_runs_paused:
            raise Conflict("AI agents are paused.", code="AGENTS_PAUSED")
        now = self._decided(approval, principal, ApprovalStatus.APPROVED, reason)
        self_approval = approval.requested_by == principal.user_id
        await events.append(
            uow.session,
            run_id=run.id,
            business_unit_id=run.business_unit_id,
            event_type="approval.approved",
            trust=events.Trust.USER,
            actor=events.EventActor.USER,
            actor_user_id=principal.user_id,
            now=now,
            payload={"approval_id": approval.id, "tool": approval.tool_name, "risk": approval.risk_level},
        )
        uow.record(
            AuditEvent(
                action="approval.approve",
                resource_type="approval",
                resource_id=str(approval.id),
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                business_unit_id=approval.business_unit_id,
                run_id=run.id,
                metadata={
                    "tool": approval.tool_name,
                    "risk": approval.risk_level,
                    "payload_hash": approval.payload_hash,
                    "self_approval": self_approval,
                    "step_up": high_risk(approval.risk_level),
                },
            )
        )
        if not self_approval:
            await notify(
                uow.session,
                business_unit_id=run.business_unit_id,
                recipients=[run.requested_by],
                kind=NotificationKind.APPROVAL_DECIDED,
                title=f"Disetujui: {approval.summary}",
                body=None,
                link_path=approval_link(approval.id),
                now=now,
                run_id=run.id,
                approval_id=approval.id,
            )
        await uow.session.flush()
        pending = (
            await uow.session.execute(
                select(func.count())
                .select_from(Approval)
                .where(Approval.run_id == run.id, Approval.status == ApprovalStatus.PENDING.value)
            )
        ).scalar_one()
        if int(pending) == 0:
            spec = AGENTS.get(run.agent_key)
            run.status = RunStatus.RUNNING.value
            run.deadline_at = now + timedelta(seconds=spec.max_runtime_seconds if spec else 300)
            touch(run, now)
            await jobs.enqueue(
                uow.session,
                run_id=run.id,
                business_unit_id=run.business_unit_id,
                kind=jobs.JobKind.EXECUTE,
                now=now,
                max_attempts=self._max_job_attempts,
            )
            await events.append(
                uow.session,
                run_id=run.id,
                business_unit_id=run.business_unit_id,
                event_type="execution.queued",
                trust=events.Trust.SYSTEM,
                actor=events.EventActor.SYSTEM,
                now=now,
            )
        return (await self._views(uow, principal, [(approval, run)]))[0]

    async def reject(
        self, uow: UnitOfWork, principal: Principal, approval_id: uuid.UUID, *, reason: str
    ) -> ApprovalView:
        approval, run = await self._lock_for_decision(
            uow, principal, approval_id, action="approval.reject", approve=False
        )
        now = self._decided(approval, principal, ApprovalStatus.REJECTED, reason)
        await events.append(
            uow.session,
            run_id=run.id,
            business_unit_id=run.business_unit_id,
            event_type="approval.rejected",
            trust=events.Trust.USER,
            actor=events.EventActor.USER,
            actor_user_id=principal.user_id,
            now=now,
            payload={"approval_id": approval.id, "tool": approval.tool_name, "risk": approval.risk_level},
        )
        uow.record(
            AuditEvent(
                action="approval.reject",
                resource_type="approval",
                resource_id=str(approval.id),
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                business_unit_id=approval.business_unit_id,
                run_id=run.id,
                metadata={
                    "tool": approval.tool_name,
                    "risk": approval.risk_level,
                    "payload_hash": approval.payload_hash,
                },
            )
        )
        await finish_run(
            uow,
            run,
            status=RunStatus.REJECTED,
            now=now,
            actor=ActorRef(ActorType.USER, principal.user_id, principal.session.id),
            result_summary=f"Ditolak oleh {principal.display_name}: {reason}"[:4000],
        )
        return (await self._views(uow, principal, [(approval, run)]))[0]
