"""EXECUTE jobs: run the validated, approved steps of a plan, one transaction per step.

Before each step, with the run row locked, everything is checked again: run state, kill switch, agent
enabled, deadline, the requester's current permissions (for the run and for the tool), the integrity of
the stored input, and the approval (APPROVED, unexpired, bound to the same payload hash), which is then
consumed. A step that already SUCCEEDED is never repeated (idempotent re-delivery).
"""

from __future__ import annotations

import uuid
from collections import Counter
from datetime import datetime
from enum import Enum

from sqlalchemy import select

from app.core.logging import get_logger
from app.domains.agents import events, jobs
from app.domains.agents.canonical import payload_hash
from app.domains.agents.guards import preflight
from app.domains.agents.lifecycle import agent_actor, fail_run, finish_run, lock_run
from app.domains.agents.runtime import WorkerContext
from app.domains.agents.states import ApprovalStatus, FailureCode, RunStatus, StepStatus
from app.domains.agents.tools import TOOLS, ToolArgsInvalid, ToolContext
from app.domains.audit.service import AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.infrastructure.db import RlsContext
from app.infrastructure.models import AgentRun, Approval, ToolExecution

log = get_logger("kbt.agents.executor")


class StepOutcome(Enum):
    CONTINUE = "continue"
    DONE = "done"


def completion_summary(steps: list[ToolExecution]) -> str:
    done = [s for s in steps if s.status == StepStatus.SUCCEEDED.value]
    counts = Counter(s.tool_name for s in done)
    simulated = any(isinstance(s.output, dict) and s.output.get("simulated") for s in done)
    parts = ", ".join(f"{name} x{n}" for name, n in sorted(counts.items()))
    note = " Aksi eksternal hanya disimulasikan (Phase 1)." if simulated else ""
    return f"Selesai: {len(done)} langkah berhasil dieksekusi ({parts}).{note}"


class Executor:
    def __init__(self, ctx: WorkerContext) -> None:
        self._ctx = ctx

    async def handle(self, job: jobs.ClaimedJob) -> None:
        while await self._next_step(job) is StepOutcome.CONTINUE:
            pass

    async def _fail_step(
        self,
        uow: UnitOfWork,
        run: AgentRun,
        step: ToolExecution,
        *,
        error: str,
        code: FailureCode,
        now: datetime,
    ) -> StepOutcome:
        step.status = StepStatus.FAILED.value
        step.error_code = error[:60]
        step.finished_at = now
        await events.append(
            uow.session,
            run_id=run.id,
            business_unit_id=run.business_unit_id,
            event_type="step.failed",
            trust=events.Trust.SYSTEM,
            actor=events.EventActor.AGENT,
            actor_user_id=run.requested_by,
            now=now,
            payload={"step_index": step.step_index, "tool": step.tool_name, "error": step.error_code},
        )
        uow.record(
            AuditEvent(
                action="agent.tool.executed",
                resource_type="tool_execution",
                resource_id=str(step.id),
                outcome=Outcome.FAILED,
                actor_type=agent_actor(run).actor_type,
                actor_user_id=run.requested_by,
                business_unit_id=run.business_unit_id,
                reason_code=step.error_code,
                run_id=run.id,
                metadata={
                    "tool": step.tool_name,
                    "step_index": step.step_index,
                    "input_hash": step.input_hash,
                },
            )
        )
        await fail_run(uow, run, code=code, now=now)
        await uow.commit()
        return StepOutcome.DONE

    async def _next_step(self, job: jobs.ClaimedJob) -> StepOutcome:
        ctx = self._ctx
        rls = RlsContext(user_id=None, business_unit_ids=frozenset({job.business_unit_id}))
        async with ctx.database.session(rls) as session:
            uow = UnitOfWork(session, ctx.audit)
            now = ctx.clock.now()
            run = await lock_run(session, job.run_id)
            if run is None or run.status != RunStatus.RUNNING.value:
                await jobs.finish(session, job, now=now)
                await uow.commit()
                return StepOutcome.DONE
            if not await jobs.holds_lease(session, job):
                return StepOutcome.DONE  # another worker owns this job now
            failure, spec, actor = await preflight(session, run, now)
            if failure is not None or spec is None or actor is None:
                await fail_run(uow, run, code=failure or FailureCode.AGENT_DISABLED, now=now)
                await uow.commit()
                return StepOutcome.DONE

            step = (
                await session.execute(
                    select(ToolExecution)
                    .where(ToolExecution.run_id == run.id, ToolExecution.status == StepStatus.PENDING.value)
                    .order_by(ToolExecution.step_index)
                    .limit(1)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if step is None:
                steps = list(
                    (
                        await session.execute(
                            select(ToolExecution)
                            .where(ToolExecution.run_id == run.id)
                            .order_by(ToolExecution.step_index)
                        )
                    ).scalars()
                )
                await jobs.finish(session, job, now=now)
                await finish_run(
                    uow,
                    run,
                    status=RunStatus.COMPLETED,
                    now=now,
                    actor=agent_actor(run),
                    result_summary=completion_summary(steps),
                    audit_action="agent_run.completed",
                )
                await uow.commit()
                return StepOutcome.DONE

            tool = TOOLS.get(step.tool_name)
            if tool is None or step.tool_name not in spec.allowed_tools or tool.version != step.tool_version:
                return await self._fail_step(
                    uow, run, step, error="tool_unavailable", code=FailureCode.TOOL_FAILED, now=now
                )
            if not all(actor.can_in_business_unit(p, run.business_unit_id) for p in tool.permissions):
                return await self._fail_step(
                    uow,
                    run,
                    step,
                    error="requester_lacks_permission",
                    code=FailureCode.REQUESTER_NOT_AUTHORIZED,
                    now=now,
                )
            if payload_hash(step.input) != step.input_hash:
                return await self._fail_step(
                    uow, run, step, error="input_integrity", code=FailureCode.APPROVAL_INVALID, now=now
                )

            approval_id: uuid.UUID | None = None
            if tool.requires_approval:
                approval = (
                    await session.execute(
                        select(Approval).where(Approval.step_id == step.id).with_for_update()
                    )
                ).scalar_one_or_none()
                if (
                    approval is None
                    or approval.status != ApprovalStatus.APPROVED.value
                    or approval.payload_hash != step.input_hash
                    or approval.tool_name != step.tool_name
                    or approval.run_id != run.id
                    or approval.expires_at <= now
                ):
                    return await self._fail_step(
                        uow, run, step, error="approval_invalid", code=FailureCode.APPROVAL_INVALID, now=now
                    )
                approval.status = ApprovalStatus.CONSUMED.value
                approval.consumed_at = now
                approval.version += 1
                approval_id = approval.id

            try:
                args = tool.validate_args(step.input, now)
            except ToolArgsInvalid as exc:
                return await self._fail_step(
                    uow, run, step, error=exc.reason, code=FailureCode.TOOL_FAILED, now=now
                )

            step.started_at = now
            tool_ctx = ToolContext(
                session=session, run=run, step_id=step.id, now=now, limits=ctx.settings.media_limits
            )
            try:
                async with session.begin_nested():  # a failing handler rolls back only its own writes
                    output = await tool.handler(tool_ctx, args)
            except ToolArgsInvalid as exc:  # refused by a domain rule (e.g. the project is finalized)
                log.info("tool_refused", tool=step.tool_name, reason=exc.reason)
                return await self._fail_step(
                    uow, run, step, error=exc.reason, code=FailureCode.TOOL_FAILED, now=now
                )
            except Exception as exc:  # noqa: BLE001 - any handler failure fails the step, never the worker
                log.warning("tool_handler_failed", tool=step.tool_name, error=type(exc).__name__)
                return await self._fail_step(
                    uow, run, step, error="tool_error", code=FailureCode.TOOL_FAILED, now=now
                )

            step.status = StepStatus.SUCCEEDED.value
            step.output = output
            step.finished_at = ctx.clock.now()
            for event in tool_ctx.audit:  # the tool's own changes, e.g. a storyboard written
                uow.record(event)
            await events.append(
                session,
                run_id=run.id,
                business_unit_id=run.business_unit_id,
                event_type="step.succeeded",
                trust=events.Trust.VERIFIED_TOOL_RESULT,
                actor=events.EventActor.AGENT,
                actor_user_id=run.requested_by,
                now=now,
                payload={"step_index": step.step_index, "tool": step.tool_name, "output": output},
            )
            uow.record(
                AuditEvent(
                    action="agent.tool.executed",
                    resource_type="tool_execution",
                    resource_id=str(step.id),
                    outcome=Outcome.SUCCESS,
                    actor_type=agent_actor(run).actor_type,
                    actor_user_id=run.requested_by,
                    business_unit_id=run.business_unit_id,
                    run_id=run.id,
                    metadata={
                        "tool": step.tool_name,
                        "tool_version": step.tool_version,
                        "risk": step.risk_level,
                        "step_index": step.step_index,
                        "input_hash": step.input_hash,
                        "approval_id": str(approval_id) if approval_id else None,
                        "simulated": bool(output.get("simulated")),
                    },
                )
            )
            await uow.commit()
            return StepOutcome.CONTINUE
