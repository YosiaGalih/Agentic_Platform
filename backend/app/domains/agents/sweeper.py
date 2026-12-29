"""Periodic housekeeping run by the worker: dead-letter jobs whose worker died, stop runs while the kill
switch is on or their agent is disabled, expire undecided approvals, enforce run deadlines, and settle
reservations abandoned by a crashed model call.

Row-level security applies to the worker too, so per-unit work runs in an RLS context of one unit.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import select

from app.core.logging import get_logger
from app.domains.agents import budget, jobs
from app.domains.agents.lifecycle import (
    SYSTEM_ACTOR,
    fail_run,
    finish_run,
    is_active,
    lock_run,
    stop_active_runs,
    touch,
)
from app.domains.agents.runtime import WorkerContext
from app.domains.agents.states import ApprovalStatus, FailureCode, RunStatus
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.video.budget import call_lease, settle_abandoned_videos
from app.infrastructure.db import RlsContext
from app.infrastructure.models import AgentControl, AgentDefinition, AgentRun, Approval, BusinessUnit

log = get_logger("kbt.agents.sweeper")
BATCH = 50


@dataclass
class SweepReport:
    leases_reclaimed: int = 0
    jobs_dead: int = 0
    runs_stopped: int = 0
    approvals_expired: int = 0
    deadlines_enforced: int = 0
    reservations_settled: int = 0
    errors: list[str] = field(default_factory=list)


def _rls(unit_id: uuid.UUID) -> RlsContext:
    return RlsContext(user_id=None, business_unit_ids=frozenset({unit_id}))


class Sweeper:
    def __init__(self, ctx: WorkerContext) -> None:
        self._ctx = ctx

    async def sweep(self) -> SweepReport:
        report = SweepReport()
        await self._reclaim_leases(report)
        async with self._ctx.database.session() as session:
            # All units, active or not: a deactivated unit's runs must still expire.
            units = list((await session.execute(select(BusinessUnit.id))).scalars())
        for unit_id in units:
            for step in (
                self._stop_switched_off,
                self._expire_approvals,
                self._enforce_deadlines,
                self._settle_abandoned,
            ):
                try:
                    await step(unit_id, report)
                except Exception as exc:
                    log.exception("sweep_step_failed", step=step.__name__)
                    report.errors.append(f"{step.__name__}:{type(exc).__name__}")
        for settle in (self._settle_abandoned_evals, self._settle_abandoned_videos):
            try:
                await settle(units, report)
            except Exception as exc:
                log.exception("sweep_step_failed", step=settle.__name__)
                report.errors.append(f"{settle.__name__}:{type(exc).__name__}")
        return report

    async def fail_run_by_id(self, run_id: uuid.UUID, unit_id: uuid.UUID, code: FailureCode) -> bool:
        ctx = self._ctx
        async with ctx.database.session(_rls(unit_id)) as session:
            uow = UnitOfWork(session, ctx.audit)
            run = await lock_run(session, run_id)
            if run is None or not is_active(run):
                return False
            await fail_run(uow, run, code=code, now=ctx.clock.now(), actor=SYSTEM_ACTOR)
            await uow.commit()
            return True

    async def _reclaim_leases(self, report: SweepReport) -> None:
        async with self._ctx.database.session() as session:
            expired = await jobs.reclaim_expired_leases(session, now=self._ctx.clock.now())
            await session.commit()
        report.leases_reclaimed += len(expired)
        for lease in expired:
            if lease.dead:
                report.jobs_dead += 1
                await self.fail_run_by_id(
                    lease.run_id, lease.business_unit_id, FailureCode.WORKER_RETRIES_EXHAUSTED
                )

    async def _stop_switched_off(self, unit_id: uuid.UUID, report: SweepReport) -> None:
        """Backstop for the API, which stops runs when the switch flips: catches runs it could not see (a
        unit that was inactive at the time) and flags changed outside the API."""
        ctx = self._ctx
        async with ctx.database.session(_rls(unit_id)) as session:
            paused = (
                await session.execute(select(AgentControl.all_runs_paused).where(AgentControl.id == 1))
            ).scalar_one()
            disabled = list(
                (
                    await session.execute(
                        select(AgentDefinition.key).where(AgentDefinition.is_enabled.is_(False))
                    )
                ).scalars()
            )
            if not paused and not disabled:
                return
            uow = UnitOfWork(session, ctx.audit)
            now = ctx.clock.now()
            if paused:
                stopped = await stop_active_runs(
                    uow, code=FailureCode.AGENTS_PAUSED, now=now, actor=SYSTEM_ACTOR
                )
            else:
                stopped = 0
                for key in disabled:
                    stopped += await stop_active_runs(
                        uow, code=FailureCode.AGENT_DISABLED, now=now, actor=SYSTEM_ACTOR, agent_key=key
                    )
            await uow.commit()
            report.runs_stopped += stopped

    async def _expire_approvals(self, unit_id: uuid.UUID, report: SweepReport) -> None:
        ctx = self._ctx
        now = ctx.clock.now()
        async with ctx.database.session(_rls(unit_id)) as session:
            run_ids = list(
                (
                    await session.execute(
                        select(Approval.run_id)
                        .where(Approval.status == ApprovalStatus.PENDING.value, Approval.expires_at <= now)
                        .distinct()
                        .limit(BATCH)
                    )
                ).scalars()
            )
        for run_id in run_ids:
            async with ctx.database.session(_rls(unit_id)) as session:
                uow = UnitOfWork(session, ctx.audit)
                run = await lock_run(session, run_id)  # lock order: run, then approvals
                expired = list(
                    (
                        await session.execute(
                            select(Approval)
                            .where(
                                Approval.run_id == run_id,
                                Approval.status == ApprovalStatus.PENDING.value,
                                Approval.expires_at <= now,
                            )
                            .with_for_update()
                        )
                    ).scalars()
                )
                if run is None or not expired:
                    continue
                for approval in expired:
                    approval.status = ApprovalStatus.EXPIRED.value
                    approval.version += 1
                    uow.record(
                        AuditEvent(
                            action="approval.expired",
                            resource_type="approval",
                            resource_id=str(approval.id),
                            outcome=Outcome.SUCCESS,
                            actor_type=ActorType.SYSTEM,
                            business_unit_id=approval.business_unit_id,
                            run_id=run.id,
                            metadata={"tool": approval.tool_name, "risk": approval.risk_level},
                        )
                    )
                report.approvals_expired += len(expired)
                await session.flush()
                if run.status == RunStatus.WAITING_APPROVAL.value:
                    await finish_run(
                        uow,
                        run,
                        status=RunStatus.EXPIRED,
                        now=now,
                        actor=SYSTEM_ACTOR,
                        result_summary=(
                            "Persetujuan tidak diputuskan sebelum batas waktu; tidak ada yang dieksekusi."
                        ),
                    )
                await uow.commit()

    async def _enforce_deadlines(self, unit_id: uuid.UUID, report: SweepReport) -> None:
        ctx = self._ctx
        now = ctx.clock.now()
        async with ctx.database.session(_rls(unit_id)) as session:
            run_ids = list(
                (
                    await session.execute(
                        select(AgentRun.id)
                        .where(
                            AgentRun.status.in_([RunStatus.PLANNING.value, RunStatus.RUNNING.value]),
                            AgentRun.deadline_at < now,
                        )
                        .limit(BATCH)
                    )
                ).scalars()
            )
        for run_id in run_ids:
            async with ctx.database.session(_rls(unit_id)) as session:
                uow = UnitOfWork(session, ctx.audit)
                run = await lock_run(session, run_id)
                if (
                    run is None
                    or run.status not in (RunStatus.PLANNING.value, RunStatus.RUNNING.value)
                    or run.deadline_at is None
                    or run.deadline_at >= now
                ):
                    continue
                await fail_run(uow, run, code=FailureCode.DEADLINE_EXCEEDED, now=now, actor=SYSTEM_ACTOR)
                await uow.commit()
                report.deadlines_enforced += 1

    async def _settle_abandoned(self, unit_id: uuid.UUID, report: SweepReport) -> None:
        ctx = self._ctx
        now = ctx.clock.now()
        older_than = now - timedelta(seconds=ctx.settings.worker_job_lease_seconds)
        async with ctx.database.session(_rls(unit_id)) as session:
            run_ids = await budget.runs_with_abandoned_reservations(session, older_than=older_than)
        for run_id in run_ids:
            async with ctx.database.session(_rls(unit_id)) as session:
                uow = UnitOfWork(session, ctx.audit)
                run = await lock_run(session, run_id)
                if run is None:
                    continue
                count, amount = await budget.settle_abandoned(session, run_id, older_than=older_than, now=now)
                if count == 0:  # settled by its worker after the listing above
                    continue
                run.cost_usd += amount
                touch(run, now)
                uow.record(
                    AuditEvent(
                        action="agent.model.call",
                        resource_type="agent_run",
                        resource_id=str(run.id),
                        outcome=Outcome.FAILED,
                        actor_type=ActorType.SYSTEM,
                        business_unit_id=run.business_unit_id,
                        reason_code="abandoned",
                        run_id=run.id,
                        metadata={"cost_usd": str(amount)},
                    )
                )
                await uow.commit()
                report.reservations_settled += 1

    async def _settle_abandoned_evals(self, units: list[uuid.UUID], report: SweepReport) -> None:
        """Calls of an evaluation whose worker died. The runner settles them when it takes the case up again;
        this is for an evaluation that was cancelled or is paused, whose case nobody takes up."""
        ctx = self._ctx
        now = ctx.clock.now()
        async with ctx.database.session(
            RlsContext(user_id=None, business_unit_ids=frozenset(units))
        ) as session:
            report.reservations_settled += await budget.settle_abandoned_evals(
                session, older_than=now - timedelta(seconds=ctx.settings.worker_job_lease_seconds), now=now
            )
            await session.commit()

    async def _settle_abandoned_videos(self, units: list[uuid.UUID], report: SweepReport) -> None:
        """The same for a call of a video that was cancelled or is paused."""
        ctx = self._ctx
        now = ctx.clock.now()
        async with ctx.database.session(
            RlsContext(user_id=None, business_unit_ids=frozenset(units))
        ) as session:
            report.reservations_settled += await settle_abandoned_videos(
                session, older_than=now - call_lease(ctx.settings), now=now
            )
            await session.commit()
