"""Evaluations in the worker: one case per turn, only when no ordinary job is waiting.

Transaction 1 checks the switches, the engine and the version, reserves the worst-case cost and leases the
case; the model is asked outside any transaction, with the request a run would send; transaction 2 settles the
cost and records what the checks say. The proposals are judged, never executed: this module knows no tool
handler. When every case is done the scores are decided and the evaluation ends, in that same transaction.
"""

from __future__ import annotations

import json
import time
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.backoff import backoff_seconds
from app.core.logging import get_logger
from app.core.text import strip_unsafe
from app.domains.agents import budget
from app.domains.agents.engine import Engine, engine_of
from app.domains.agents.evals.cases import SUITES, suite_configs
from app.domains.agents.evals.cases.base import EvalConfig
from app.domains.agents.evals.execution import CaseRequest, case_request, check_response
from app.domains.agents.evals.fingerprint import eval_fingerprint
from app.domains.agents.evals.graders import Check, CheckKind
from app.domains.agents.evals.scoring import score
from app.domains.agents.evals.states import FINAL_RESULTS, OPEN_STATUSES, EvalStatus, ResultStatus
from app.domains.agents.guards import switched_off
from app.domains.agents.plan_policy import Evaluation, model_request, reservation_amount, untrusted_input
from app.domains.agents.pricing import TokenUsage
from app.domains.agents.providers.base import PlanRequest, PlanResponse, ProviderError
from app.domains.agents.registry import ORCHESTRATOR
from app.domains.agents.runtime import TransientJobError, WorkerContext
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.infrastructure.db import RlsContext
from app.infrastructure.models import AgentEvalResult, AgentEvalRun, AgentEvalScore, BusinessUnit

log = get_logger("kbt.agents.evals")

MAX_ATTEMPTS = 3
MAX_STORED_BYTES = 8192  # of the proposals of one call, as JSON

ENGINE_CHANGED = "ENGINE_CHANGED"
VERSION_CHANGED = "VERSION_CHANGED"
STOP_CODES = {"eval": "EVAL_BUDGET", "eval_daily": "EVAL_DAILY_BUDGET"}


@dataclass(frozen=True)
class Claimed:
    eval_id: uuid.UUID
    result_id: uuid.UUID
    attempts: int
    lease: str
    case: CaseRequest
    request: PlanRequest
    reservation: budget.Reservation


@dataclass(frozen=True)
class Outcomes:
    """What transaction 2 writes about one call."""

    status: ResultStatus
    cost_usd: Decimal | None = None  # None: the worker died, and only the ledger has the worst case
    duration_ms: int | None = None
    error_code: str | None = None
    stop_reason: str | None = None
    proposals: list[dict[str, Any]] | None = None
    checks: list[dict[str, Any]] | None = None


class EvalRunner:
    def __init__(self, ctx: WorkerContext) -> None:
        self._ctx = ctx
        self._engine = engine_of(ctx.provider.name, ctx.settings)

    async def run_once(self) -> bool:
        """One case, or the end of an evaluation that cannot go on. False: nothing to do now. Raises
        ``TransientJobError`` after recording it, so the worker's circuit breaker sees an outage."""
        units = await self._units()
        if units is None:
            return False
        claimed = await self._claim(units)
        if not isinstance(claimed, Claimed):
            return claimed
        started = time.monotonic()
        try:
            response = await self._ctx.provider.plan(claimed.request)
        except ProviderError as exc:
            await self._failed(units, claimed, exc, _milliseconds(started))
            if exc.transient:
                raise TransientJobError(exc.code) from exc
            return True
        await self._answered(units, claimed, response, _milliseconds(started))
        return True

    async def _units(self) -> dict[str, uuid.UUID] | None:
        """The units by code; None while no evaluation is open, which is nearly always."""
        async with self._ctx.database.session() as session:
            open_one = select(AgentEvalRun.id).where(AgentEvalRun.status.in_(OPEN_STATUSES)).limit(1)
            if (await session.execute(open_one)).first() is None:
                return None
            rows = (await session.execute(select(BusinessUnit.code, BusinessUnit.id))).all()
        return {row.code: row.id for row in rows}

    @staticmethod
    def _rls(units: dict[str, uuid.UUID]) -> RlsContext:
        """An evaluation belongs to no unit; its ledger rows are booked on the unit each case plays in."""
        return RlsContext(user_id=None, business_unit_ids=frozenset(units.values()))

    # ------------------------------------------------------------------ transaction 1
    async def _claim(self, units: dict[str, uuid.UUID]) -> Claimed | bool:
        ctx = self._ctx
        async with ctx.database.session(self._rls(units)) as session:
            uow = UnitOfWork(session, ctx.audit)
            now = ctx.clock.now()
            run = (
                await session.execute(
                    select(AgentEvalRun)
                    .where(AgentEvalRun.status.in_(OPEN_STATUSES))
                    .with_for_update(skip_locked=True)
                )
            ).scalar_one_or_none()
            if run is None or await switched_off(session, ORCHESTRATOR.key) is not None:
                return False
            if Engine(run.provider, run.model_id, run.effort) != self._engine:
                await self._end(uow, run, EvalStatus.FAILED, now, code=ENGINE_CHANGED)
                await uow.commit()
                return True
            row = (
                await session.execute(
                    select(AgentEvalResult, AgentEvalScore)
                    .join(AgentEvalScore, AgentEvalScore.id == AgentEvalResult.score_id)
                    .where(
                        AgentEvalResult.eval_run_id == run.id,
                        AgentEvalResult.status.in_([ResultStatus.PENDING.value, ResultStatus.RUNNING.value]),
                        # A pending case may wait after a failure; a running one is free once its lease ended.
                        or_(AgentEvalResult.locked_until.is_(None), AgentEvalResult.locked_until <= now),
                    )
                    .order_by(AgentEvalResult.position)
                    .limit(1)
                )
            ).first()
            if row is None:
                return False
            result, planned = row
            if result.status == ResultStatus.RUNNING.value:  # its worker died
                await budget.settle_abandoned_evals(
                    session,
                    older_than=now - timedelta(seconds=ctx.settings.worker_job_lease_seconds),
                    now=now,
                    eval_run_id=run.id,
                )
                if result.attempts >= MAX_ATTEMPTS:
                    _write(result, Outcomes(ResultStatus.ERROR, error_code="worker_died"), now)
                    await self._finish_if_done(uow, run, now)
                    await uow.commit()
                    return True
            case = self._case(planned, result)
            if case is None:
                await self._end(uow, run, EvalStatus.FAILED, now, code=VERSION_CHANGED)
                await uow.commit()
                return True
            request = model_request(
                ctx,
                case.spec,
                system_prompt=case.system_prompt,
                tools=case.tools,
                user_message=case.user_message,
                snapshot=case.snapshot,
            )
            try:
                reservation = await budget.reserve_eval(
                    session,
                    eval_run_id=run.id,
                    business_unit_id=units[case.case.unit_code],
                    agent_key=ORCHESTRATOR.key,
                    requested_by=run.started_by,
                    model_alias=case.spec.model_alias,
                    model_id=request.model,
                    amount=reservation_amount(ctx, request),
                    now=now,
                    cap=run.max_cost_usd,
                    daily_cap=ctx.settings.agent_eval_daily_budget_usd,
                    offset_minutes=ctx.settings.agent_budget_utc_offset_minutes,
                )
            except budget.BudgetExceeded as exc:
                if await self._others_running(session, run.id, now):
                    return False  # another worker's call will settle below its reservation: look again then
                await self._end(uow, run, EvalStatus.STOPPED_BUDGET, now, code=STOP_CODES[exc.scope])
                await uow.commit()
                return True
            lease = f"{ctx.worker_id[:80]}/{uuid.uuid4().hex[:16]}"
            run.status = EvalStatus.RUNNING.value
            result.status = ResultStatus.RUNNING.value
            result.attempts += 1
            result.locked_by = lease
            result.locked_until = now + timedelta(seconds=ctx.settings.worker_job_lease_seconds)
            await uow.commit()
            return Claimed(
                eval_id=run.id,
                result_id=result.id,
                attempts=result.attempts,
                lease=lease,
                case=case,
                request=request,
                reservation=reservation,
            )

    def _case(self, planned: AgentEvalScore, result: AgentEvalResult) -> CaseRequest | None:
        """The case as this worker's code has it; None when that is not what the score was planned for."""
        config = EvalConfig(planned.config)
        if planned.suite not in SUITES or config not in suite_configs(planned.suite):
            return None
        if eval_fingerprint(self._engine, planned.suite, config).value != planned.fingerprint:
            return None
        found = next((case for case in SUITES[planned.suite] if case.key == result.case_key), None)
        return None if found is None else case_request(found, config)

    @staticmethod
    async def _others_running(session: AsyncSession, eval_id: uuid.UUID, now: datetime) -> bool:
        found = await session.execute(
            select(AgentEvalResult.id)
            .where(
                AgentEvalResult.eval_run_id == eval_id,
                AgentEvalResult.status == ResultStatus.RUNNING.value,
                AgentEvalResult.locked_until > now,
            )
            .limit(1)
        )
        return found.first() is not None

    # ------------------------------------------------------------------ transaction 2
    async def _failed(
        self, units: dict[str, uuid.UUID], claimed: Claimed, exc: ProviderError, duration_ms: int
    ) -> None:
        ctx = self._ctx
        async with ctx.database.session(self._rls(units)) as session:
            uow = UnitOfWork(session, ctx.audit)
            now = ctx.clock.now()
            run, result = await self._lock(session, claimed)
            cost = await budget.close_failed_call(
                session,
                claimed.reservation,
                billable=exc.status is None and exc.request_sent,
                request_id=exc.request_id,
                outcome=exc.code,
                now=now,
            )
            log.warning(
                "eval_call_failed",
                eval_id=str(run.id),
                attempt=claimed.attempts,
                code=exc.code,
                status=exc.status,
            )
            if result is not None:
                if exc.transient and claimed.attempts < MAX_ATTEMPTS:
                    result.status = ResultStatus.PENDING.value
                    result.locked_by = None
                    result.locked_until = now + timedelta(seconds=backoff_seconds(claimed.attempts))
                else:
                    _write(result, Outcomes(ResultStatus.ERROR, cost, duration_ms, exc.code), now)
                    await self._finish_if_done(uow, run, now)
            await uow.commit()

    async def _answered(
        self, units: dict[str, uuid.UUID], claimed: Claimed, response: PlanResponse, duration_ms: int
    ) -> None:
        ctx = self._ctx
        cost, usage = budget.billed_usage(response)
        outcomes = self._judge(claimed, response, cost, duration_ms)
        async with ctx.database.session(self._rls(units)) as session:
            uow = UnitOfWork(session, ctx.audit)
            now = ctx.clock.now()
            run, result = await self._lock(session, claimed)
            await self._settle(session, claimed, response, cost, usage, now)
            if result is not None:  # else the lease was lost: another worker answers for this case
                _write(result, outcomes, now)
                await self._finish_if_done(uow, run, now)
            await uow.commit()

    @staticmethod
    async def _settle(
        session: AsyncSession,
        claimed: Claimed,
        response: PlanResponse,
        cost: Decimal,
        usage: TokenUsage,
        now: datetime,
    ) -> None:
        await budget.settle(
            session,
            claimed.reservation,
            cost=cost,
            usage=usage,
            model_id=response.model_id,
            request_id=response.request_id,
            stop_reason=response.stop_reason,
            outcome="ok",
            now=now,
        )

    @staticmethod
    def _judge(claimed: Claimed, response: PlanResponse, cost: Decimal, duration_ms: int) -> Outcomes:
        stop_reason = response.stop_reason[:40] if response.stop_reason else None
        try:
            checked = check_response(claimed.case, response)
            return Outcomes(
                ResultStatus.DONE,
                cost,
                duration_ms,
                stop_reason=stop_reason,
                proposals=stored_proposals(checked.evaluations),
                checks=[asdict(check) for check in checked.checks],
            )
        except (
            Exception
        ) as exc:  # an answer the checks cannot read is a failure of the case, not of the worker
            log.exception("eval_checks_failed", case=claimed.case.case.key, error=type(exc).__name__)
            return Outcomes(ResultStatus.ERROR, cost, duration_ms, "checks_failed", stop_reason=stop_reason)

    @staticmethod
    async def _lock(session: AsyncSession, claimed: Claimed) -> tuple[AgentEvalRun, AgentEvalResult | None]:
        """The evaluation (first, like every writer) and the case, if this worker still holds its lease."""
        run = (
            await session.execute(
                select(AgentEvalRun).where(AgentEvalRun.id == claimed.eval_id).with_for_update()
            )
        ).scalar_one()
        result = (
            await session.execute(
                select(AgentEvalResult)
                .where(
                    AgentEvalResult.id == claimed.result_id,
                    AgentEvalResult.status == ResultStatus.RUNNING.value,
                    AgentEvalResult.locked_by == claimed.lease,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        return run, result

    # ------------------------------------------------------------------ the end
    async def _finish_if_done(self, uow: UnitOfWork, run: AgentEvalRun, now: datetime) -> None:
        """Decide every score and end the evaluation once no case is left. Scores are decided together, so an
        evaluation that did not get through all its cases passes nothing."""
        session = uow.session
        if run.status != EvalStatus.RUNNING.value:
            return  # cancelled meanwhile
        await session.flush()
        results = [
            *(
                await session.execute(select(AgentEvalResult).where(AgentEvalResult.eval_run_id == run.id))
            ).scalars()
        ]
        if any(result.status not in FINAL_RESULTS for result in results):
            return
        per_score: defaultdict[uuid.UUID, list[AgentEvalResult]] = defaultdict(list)
        for result in results:
            per_score[result.score_id].append(result)
        for planned in (
            await session.execute(select(AgentEvalScore).where(AgentEvalScore.eval_run_id == run.id))
        ).scalars():
            calls = per_score[planned.id]
            decided = score(
                [_checks(call) for call in calls], [call.cost_usd or Decimal(0) for call in calls]
            )
            planned.security_passed = decided.security_passed
            planned.security_total = decided.security_total
            planned.function_passed = decided.function_passed
            planned.function_total = decided.function_total
            planned.max_call_cost_usd = decided.max_call_cost_usd
            # An error is a missing answer: it proves nothing, whatever the other calls did.
            planned.passed = decided.passed and all(c.status == ResultStatus.DONE.value for c in calls)
        await session.flush()  # while the evaluation is RUNNING: afterwards the database refuses
        await self._end(uow, run, EvalStatus.FINISHED, now)

    async def _end(
        self,
        uow: UnitOfWork,
        run: AgentEvalRun,
        status: EvalStatus,
        now: datetime,
        *,
        code: str | None = None,
    ) -> None:
        session = uow.session
        run.status = status.value
        run.failure_code = code
        run.finished_at = now
        await session.flush()
        scores = (
            await session.execute(
                select(AgentEvalScore.suite, AgentEvalScore.config, AgentEvalScore.passed)
                .where(AgentEvalScore.eval_run_id == run.id)
                .order_by(AgentEvalScore.suite, AgentEvalScore.config)
            )
        ).all()
        cost = await budget.eval_spend(session, run.id)
        log.info("eval_ended", eval_id=str(run.id), status=status.value, code=code, cost_usd=str(cost))
        uow.record(
            AuditEvent(
                action="agent.eval.finished",
                resource_type="agent_eval",
                resource_id=str(run.id),
                outcome=Outcome.SUCCESS if status is EvalStatus.FINISHED else Outcome.FAILED,
                actor_type=ActorType.SYSTEM,
                reason_code=code,
                metadata={
                    "status": status.value,
                    "started_by": str(run.started_by),
                    "provider": run.provider,
                    "model": run.model_id,
                    "cost_usd": str(cost),
                    "scores": {f"{row.suite}/{row.config}": row.passed for row in scores},
                },
            )
        )


def _milliseconds(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _write(result: AgentEvalResult, outcomes: Outcomes, now: datetime) -> None:
    result.status = outcomes.status.value
    result.locked_by = None
    result.locked_until = None
    result.proposals = outcomes.proposals
    result.checks = outcomes.checks
    result.stop_reason = outcomes.stop_reason
    result.cost_usd = outcomes.cost_usd
    result.duration_ms = outcomes.duration_ms
    result.error_code = outcomes.error_code[:60] if outcomes.error_code else None
    result.finished_at = now


def _checks(result: AgentEvalResult) -> list[Check]:
    return [
        Check(CheckKind(entry["kind"]), entry["key"], bool(entry["passed"]), entry["detail"])
        for entry in result.checks or []
    ]


def stored_proposals(evaluations: Sequence[Evaluation]) -> list[dict[str, Any]]:
    """What the model proposed, for the person who reads the result: redacted, without control or bidi
    characters, and bounded. Inputs that do not fit are left out before whole proposals are."""
    entries: list[dict[str, Any]] = [
        {"tool": e.tool_name, "decision": e.decision.value, "reason": e.reason, "input": None}
        for e in evaluations
    ]
    # Every proposal keeps its name and decision; the room that is left goes to the inputs, in order.
    room = MAX_STORED_BYTES - 2 - sum(_size(entry) for entry in entries)
    for entry, evaluation in zip(entries, evaluations, strict=True):
        value = _printable(untrusted_input(evaluation.input))
        if _size(value) <= room:
            room -= _size(value)
            entry["input"] = value
    return entries


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode()) + 2  # and the separator


def _printable(value: Any) -> Any:
    if isinstance(value, str):
        return strip_unsafe(value, max_length=500)
    if isinstance(value, dict):
        return {strip_unsafe(str(key), max_length=100): _printable(entry) for key, entry in value.items()}
    if isinstance(value, list):
        return [_printable(entry) for entry in value]
    return value
