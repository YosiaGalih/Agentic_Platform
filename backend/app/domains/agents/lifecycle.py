"""Shared run transitions used by the API services and the worker.

Callers hold the run row lock (``lock_run``) for the whole transaction. Lock order: the task (when taken,
``FOR NO KEY UPDATE``), then the run, then its approvals or steps, so concurrent cancel/approve/execute
cannot deadlock or interleave. The task lock is ``NO KEY UPDATE`` because a tool that inserts a subtask while
the executor holds the run takes a ``KEY SHARE`` lock on the parent task through the foreign key; a stronger
task lock would close a cycle with a task update that then waits for the run.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.agents import events, jobs
from app.domains.agents.notifications import NotificationKind, notify, run_link
from app.domains.agents.states import (
    ACTIVE_RUN_STATUSES,
    ApprovalStatus,
    FailureCode,
    RunStatus,
    StepStatus,
)
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.infrastructure.models import AgentRun, Approval, ToolExecution


@dataclass(frozen=True)
class ActorRef:
    actor_type: ActorType
    user_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None

    @property
    def event_actor(self) -> events.EventActor:
        return {
            ActorType.USER: events.EventActor.USER,
            ActorType.AGENT: events.EventActor.AGENT,
        }.get(self.actor_type, events.EventActor.SYSTEM)


SYSTEM_ACTOR = ActorRef(ActorType.SYSTEM)


def agent_actor(run: AgentRun) -> ActorRef:
    """The worker acts for the requester: audit entries name the requester and the run."""
    return ActorRef(ActorType.AGENT, run.requested_by)


async def lock_run(session: AsyncSession, run_id: uuid.UUID) -> AgentRun | None:
    return (
        await session.execute(
            select(AgentRun)
            .where(AgentRun.id == run_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


def touch(run: AgentRun, now: datetime) -> None:
    run.updated_at = now
    run.version += 1


def is_active(run: AgentRun) -> bool:
    return run.status in ACTIVE_RUN_STATUSES


def task_title(run: AgentRun) -> str:
    task = run.input_snapshot.get("task") if isinstance(run.input_snapshot, dict) else None
    title = task.get("title") if isinstance(task, dict) else None
    return str(title) if title else "task"


_NOTICE = {
    RunStatus.COMPLETED: (NotificationKind.RUN_COMPLETED, "Run agent selesai"),
    RunStatus.FAILED: (NotificationKind.RUN_FAILED, "Run agent gagal"),
    RunStatus.CANCELLED: (NotificationKind.RUN_FAILED, "Run agent dibatalkan"),
    RunStatus.REJECTED: (NotificationKind.RUN_FAILED, "Rencana agent ditolak"),
    RunStatus.EXPIRED: (NotificationKind.RUN_FAILED, "Persetujuan kedaluwarsa"),
}


async def finish_run(
    uow: UnitOfWork,
    run: AgentRun,
    *,
    status: RunStatus,
    now: datetime,
    actor: ActorRef,
    failure_code: FailureCode | None = None,
    result_summary: str | None = None,
    cancel_reason: str | None = None,
    audit_action: str | None = None,
    audit_outcome: Outcome = Outcome.SUCCESS,
    notify_requester: bool = True,
) -> None:
    """Move an active run to a final state: cancel what can no longer happen, retire its jobs, append the
    timeline event, notify the requester and (optionally) audit. The caller holds the run lock."""
    if status not in _NOTICE:
        raise ValueError(f"{status} is not a final status")
    session = uow.session
    run.status = status.value
    run.finished_at = now
    run.deadline_at = None
    run.failure_code = failure_code.value if failure_code else None
    if result_summary is not None:
        run.result_summary = result_summary[:4000]
    if status is RunStatus.CANCELLED:
        run.cancelled_by = actor.user_id if actor.actor_type is ActorType.USER else None
        run.cancel_reason = cancel_reason[:300] if cancel_reason else None
    touch(run, now)

    if status is not RunStatus.COMPLETED:
        await session.execute(
            update(Approval)
            .where(Approval.run_id == run.id, Approval.status == ApprovalStatus.PENDING.value)
            .values(status=ApprovalStatus.CANCELLED.value, version=Approval.version + 1)
            .execution_options(synchronize_session=False)
        )
        await session.execute(
            update(ToolExecution)
            .where(ToolExecution.run_id == run.id, ToolExecution.status == StepStatus.PENDING.value)
            .values(status=StepStatus.CANCELLED.value, finished_at=now)
            .execution_options(synchronize_session=False)
        )
    await jobs.close_for_run(session, run.id, now=now, error_code=f"RUN_{status.value}")
    await session.flush()

    await events.append(
        session,
        run_id=run.id,
        business_unit_id=run.business_unit_id,
        event_type=f"run.{status.value.lower()}",
        trust=events.Trust.SYSTEM if actor.actor_type is not ActorType.USER else events.Trust.USER,
        actor=actor.event_actor,
        actor_user_id=actor.user_id,
        now=now,
        payload={"failure_code": run.failure_code, "result_summary": run.result_summary},
    )
    kind, title = _NOTICE[status]
    self_cancel = status is RunStatus.CANCELLED and actor.user_id == run.requested_by
    # What an automation made is told by the scheduler, to everyone it concerns; a failure is told here.
    told_elsewhere = status is RunStatus.COMPLETED and run.automation_firing_id is not None
    if notify_requester and not self_cancel and not told_elsewhere:
        body = (
            run.result_summary
            if status is RunStatus.COMPLETED
            else (f"Kode: {run.failure_code}" if run.failure_code else None)
        )
        await notify(
            session,
            business_unit_id=run.business_unit_id,
            recipients=[run.requested_by],
            kind=kind,
            title=f"{title}: {task_title(run)}",
            body=body,
            link_path=run_link(run.id),
            now=now,
            run_id=run.id,
        )
    if audit_action:
        uow.record(
            AuditEvent(
                action=audit_action,
                resource_type="agent_run",
                resource_id=str(run.id),
                outcome=audit_outcome,
                actor_type=actor.actor_type,
                actor_user_id=actor.user_id,
                actor_session_id=actor.session_id,
                business_unit_id=run.business_unit_id,
                reason_code=run.failure_code,
                run_id=run.id,
                metadata={"status": run.status, "agent_key": run.agent_key, "model_calls": run.model_calls},
            )
        )


async def fail_run(
    uow: UnitOfWork, run: AgentRun, *, code: FailureCode, now: datetime, actor: ActorRef | None = None
) -> None:
    await finish_run(
        uow,
        run,
        status=RunStatus.FAILED,
        now=now,
        actor=actor or agent_actor(run),
        failure_code=code,
        audit_action="agent_run.failed",
        audit_outcome=Outcome.FAILED,
    )


async def cancel_active_run_for_task(
    uow: UnitOfWork, task_id: uuid.UUID, *, now: datetime, actor: ActorRef, reason: str
) -> uuid.UUID | None:
    """Closing a task cancels its active run (at most one, by the partial unique index)."""
    run_id = (
        await uow.session.execute(
            select(AgentRun.id).where(
                AgentRun.task_id == task_id, AgentRun.status.in_([s.value for s in ACTIVE_RUN_STATUSES])
            )
        )
    ).scalar_one_or_none()
    if run_id is None:
        return None
    run = await lock_run(uow.session, run_id)
    if run is None or not is_active(run):
        return None
    await finish_run(
        uow,
        run,
        status=RunStatus.CANCELLED,
        now=now,
        actor=actor,
        failure_code=FailureCode.TASK_CLOSED,
        cancel_reason=reason,
        audit_action="agent_run.cancel",
    )
    return run.id


async def stop_active_runs(
    uow: UnitOfWork,
    *,
    code: FailureCode,
    now: datetime,
    actor: ActorRef,
    agent_key: str | None = None,
) -> int:
    """Kill switch or agent disabled: fail every active run this transaction can see, at once.

    A run waiting for approval reaches no worker checkpoint until its last approval, so without this it would
    survive the stop and execute after a restart. Runs are locked one at a time in id order; the callers hold
    the control or definition row, which no run-holding transaction ever waits for. Returns the count."""
    query = (
        select(AgentRun.id)
        .where(AgentRun.status.in_([s.value for s in ACTIVE_RUN_STATUSES]))
        .order_by(AgentRun.id)
    )
    if agent_key is not None:
        query = query.where(AgentRun.agent_key == agent_key)
    stopped = 0
    for run_id in list((await uow.session.execute(query)).scalars()):
        run = await lock_run(uow.session, run_id)
        if run is None or not is_active(run):
            continue
        await fail_run(uow, run, code=code, now=now, actor=actor)
        stopped += 1
    return stopped
