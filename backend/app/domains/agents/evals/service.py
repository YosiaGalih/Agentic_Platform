"""Evaluations as the API sees them: the Owner starts one with a cost limit, watches it and cancels it
(docs/phase-6/DESIGN.md section 5.1). The worker asks the model and decides the scores (``runner.py``).
"""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from functools import cache
from typing import Any

from sqlalchemy import func, select, tuple_
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.config import BaseAppSettings
from app.core.errors import Conflict, FieldError, NotFound, StepUpRequired, ValidationFailed
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.agents import budget
from app.domains.agents.approvals import user_names
from app.domains.agents.canonical import canonical_json, sha256_hex
from app.domains.agents.engine import Engine, current_engine
from app.domains.agents.evals.cases import SUITES, planned_calls, repeats, suite_configs
from app.domains.agents.evals.cases.base import EvalConfig
from app.domains.agents.evals.execution import case_request
from app.domains.agents.evals.fingerprint import eval_fingerprint
from app.domains.agents.evals.states import FINAL_RESULTS, OPEN_STATUSES, EvalStatus, ResultStatus
from app.domains.agents.guards import switched_off
from app.domains.agents.pricing import estimate_input_tokens, quantize, worst_case_cost
from app.domains.agents.registry import ORCHESTRATOR
from app.domains.agents.runs import IDEMPOTENCY_KEY
from app.domains.agents.states import FailureCode
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import AgentEvalResult, AgentEvalRun, AgentEvalScore

# Per call, until the engine has answered an evaluation (from two real measurements).
FIRST_GUESS_USD = Decimal("0.05")
CALLS_BEFORE_OWN_AVERAGE = 5


@dataclass(frozen=True)
class ScoreView:
    suite: str
    config: str
    planned_calls: int
    finished_calls: int
    security_passed: int | None
    security_total: int | None
    function_passed: int | None
    function_total: int | None
    max_call_cost_usd: Decimal | None
    passed: bool | None
    fingerprint: str
    is_current: bool  # about the model, prompt and cases in use now


@dataclass(frozen=True)
class EvalView:
    id: uuid.UUID
    status: str
    engine: Engine
    max_cost_usd: Decimal
    cost_usd: Decimal
    estimated_cost_usd: Decimal
    planned_calls: int
    finished_calls: int
    failure_code: str | None
    started_by_id: uuid.UUID
    started_by_name: str
    cancelled_by_id: uuid.UUID | None
    cancelled_by_name: str | None
    created_at: datetime
    finished_at: datetime | None
    scores: list[ScoreView]
    can_cancel: bool


@dataclass(frozen=True)
class ResultView:
    position: int
    suite: str
    config: str
    case_key: str
    repeat: int
    status: str
    attempts: int
    proposals: list[Any]
    checks: list[Any]
    stop_reason: str | None
    cost_usd: Decimal | None
    duration_ms: int | None
    error_code: str | None
    finished_at: datetime | None


@dataclass(frozen=True)
class EvalDetail:
    run: EvalView
    results: list[ResultView]


@dataclass(frozen=True)
class EvalPage:
    items: list[EvalView]
    next_cursor: str | None


@dataclass(frozen=True)
class StartedEval:
    run: EvalView
    replayed: bool


@dataclass(frozen=True)
class LatestScore:
    """The last word on a suite and configuration: from the newest evaluation that ran to its end."""

    eval_id: uuid.UUID
    finished_at: datetime
    simulated: bool
    score: ScoreView


@dataclass(frozen=True)
class SuiteView:
    suite: str
    configs: list[str]
    cases: int
    calls: int
    estimated_cost_usd: Decimal
    largest_call_usd: Decimal
    latest: list[LatestScore]


@dataclass(frozen=True)
class SuitesView:
    engine: Engine | None  # None: no live worker, or live workers that disagree
    daily_budget_usd: Decimal
    spent_today_usd: Decimal
    remaining_today_usd: Decimal
    items: list[SuiteView]


async def passing_score(session: AsyncSession, fingerprint: str) -> uuid.UUID | None:
    """The score with which this very engine, prompt and case set passed the newest evaluation that ran to its
    end. A model does not answer the same twice: a pass does not outlive a later failure."""
    newest = await session.execute(
        select(AgentEvalScore.id, AgentEvalScore.passed)
        .join(AgentEvalRun, AgentEvalRun.id == AgentEvalScore.eval_run_id)
        .where(AgentEvalScore.fingerprint == fingerprint, AgentEvalRun.status == EvalStatus.FINISHED.value)
        .order_by(AgentEvalRun.finished_at.desc(), AgentEvalRun.id.desc())
        .limit(1)
    )
    row = newest.one_or_none()
    return row.id if row is not None and row.passed else None


async def has_passing_eval(session: AsyncSession, fingerprint: str) -> bool:
    return await passing_score(session, fingerprint) is not None


@cache
def _most_input_tokens(suite: str) -> int:
    """Of the suite's requests, which are code: computed once."""
    requests = [case_request(case, config) for config in suite_configs(suite) for case in SUITES[suite]]
    return max(
        estimate_input_tokens(request.system_prompt, request.user_message, list(request.tools))
        for request in requests
    )


def _request_fingerprint(suites: Sequence[str], max_cost_usd: Decimal) -> str:
    return sha256_hex(canonical_json({"suites": list(suites), "max_cost_usd": str(quantize(max_cost_usd))}))


def _suite_order(score: AgentEvalScore) -> tuple[int, str, str]:
    """As the suites are listed; one that no longer exists comes last."""
    known = [*SUITES]
    return (known.index(score.suite) if score.suite in known else len(known), score.suite, score.config)


def _score_view(score: AgentEvalScore, finished_calls: int, is_current: bool) -> ScoreView:
    return ScoreView(
        suite=score.suite,
        config=score.config,
        planned_calls=score.planned_calls,
        finished_calls=finished_calls,
        security_passed=score.security_passed,
        security_total=score.security_total,
        function_passed=score.function_passed,
        function_total=score.function_total,
        max_call_cost_usd=score.max_call_cost_usd,
        passed=score.passed,
        fingerprint=score.fingerprint,
        is_current=is_current,
    )


def _chosen(suites: Sequence[str]) -> builtins.list[str]:
    """The suites in their fixed order; the order of the request means nothing."""
    unknown = [suite for suite in suites if suite not in SUITES]
    if not suites or unknown or len(set(suites)) != len(suites):
        code = "unknown_suite" if unknown else "duplicate" if suites else "required"
        raise ValidationFailed(field_errors=[FieldError(field="suites", code=code)])
    return [suite for suite in SUITES if suite in suites]


class EvalService:
    def __init__(
        self,
        *,
        authorizer: Authorizer,
        clock: Clock,
        settings: BaseAppSettings,
        has_fresh_mfa: Callable[[Principal], bool],
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._settings = settings
        self._has_fresh_mfa = has_fresh_mfa

    # ------------------------------------------------------------------ commands
    async def start(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        suites: Sequence[str],
        max_cost_usd: Decimal,
        idempotency_key: str,
    ) -> StartedEval:
        await self._authorizer.require_global(
            principal, Permission.AGENT_EVALS_RUN, action="agent.eval.start"
        )
        if not self._has_fresh_mfa(principal):
            raise StepUpRequired()
        if not IDEMPOTENCY_KEY.match(idempotency_key):
            raise ValidationFailed(field_errors=[FieldError(field="Idempotency-Key", code="invalid")])
        chosen = _chosen(suites)
        request = _request_fingerprint(chosen, max_cost_usd)
        session = uow.session
        # One start at a time, and none while a worker reserves: what is left today cannot change under it.
        await budget.lock(session)
        existing = (
            await session.execute(
                select(AgentEvalRun).where(
                    AgentEvalRun.started_by == principal.user_id,
                    AgentEvalRun.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if existing.request_fingerprint != request:
                raise Conflict(
                    "This Idempotency-Key was used for a different request.", code="IDEMPOTENCY_KEY_REUSED"
                )
            return StartedEval(run=await self._view(session, principal, existing), replayed=True)

        now = self._clock.now()
        off = await switched_off(session, ORCHESTRATOR.key)
        if off is FailureCode.AGENTS_PAUSED:
            raise Conflict("AI agents are paused by an administrator.", code="AGENTS_PAUSED")
        if off is not None:
            raise Conflict("This agent is disabled.", code="AGENT_DISABLED")
        engine = await current_engine(session, now)
        if engine is None:
            raise Conflict(
                "No AI worker is running, or the running workers use different models.",
                code="AGENT_WORKER_OFFLINE",
            )
        await self._check_cap(session, engine, chosen, max_cost_usd, now)
        open_one = await session.execute(
            select(AgentEvalRun.id).where(AgentEvalRun.status.in_(OPEN_STATUSES)).limit(1)
        )
        if open_one.first() is not None:
            raise Conflict("Another evaluation is still running.", code="EVAL_ALREADY_RUNNING")

        run = AgentEvalRun(
            id=uuid.uuid4(),
            status=EvalStatus.QUEUED.value,
            provider=engine.provider,
            model_id=engine.model_id,
            effort=engine.effort,
            max_cost_usd=max_cost_usd,
            planned_calls=planned_calls(chosen),
            failure_code=None,
            started_by=principal.user_id,
            step_up_at=principal.session.auth_time,
            idempotency_key=idempotency_key,
            request_fingerprint=request,
            cancelled_by=None,
            created_at=now,
            finished_at=None,
        )
        session.add(run)
        await session.flush()
        await self._plan(session, run.id, engine, chosen)
        uow.record(
            AuditEvent(
                action="agent.eval.started",
                resource_type="agent_eval",
                resource_id=str(run.id),
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                metadata={
                    "suites": chosen,
                    "provider": engine.provider,
                    "model": engine.model_id,
                    "effort": engine.effort,
                    "max_cost_usd": str(max_cost_usd),
                    "planned_calls": run.planned_calls,
                },
            )
        )
        return StartedEval(run=await self._view(session, principal, run), replayed=False)

    async def _check_cap(
        self,
        session: AsyncSession,
        engine: Engine,
        suites: Sequence[str],
        max_cost_usd: Decimal,
        now: datetime,
    ) -> None:
        if engine.simulated:
            return  # costs nothing
        if self._settings.agent_eval_daily_budget_usd <= 0:
            raise Conflict(
                "Evaluations with the real model are switched off in the server's configuration.",
                code="EVAL_BUDGET_DISABLED",
            )
        if max_cost_usd <= 0:
            raise ValidationFailed(field_errors=[FieldError(field="max_cost_usd", code="must_be_positive")])
        if max_cost_usd < max(self._largest_call(engine, suite) for suite in suites):
            raise ValidationFailed(field_errors=[FieldError(field="max_cost_usd", code="below_one_call")])
        _, left = await self._today(session, now)
        if max_cost_usd > left:
            raise Conflict("The limit is above what is left for evaluations today.", code="EVAL_CAP_TOO_HIGH")

    def _largest_call(self, engine: Engine | None, suite: str) -> Decimal:
        """The most one of the suite's calls can cost. The worker reserves that much before each call
        (``plan_policy.reservation_amount``), so a limit below it stops the evaluation before that call."""
        if engine is not None and engine.simulated:
            return Decimal(0)
        return worst_case_cost(
            _most_input_tokens(suite),
            self._settings.agent_max_output_tokens,
            attempts=2 if self._settings.agent_refusal_fallback else 1,
        )

    async def _today(self, session: AsyncSession, now: datetime) -> tuple[Decimal, Decimal]:
        """What evaluations spent today, and what is left of their daily budget."""
        spent = await budget.eval_day_spend(
            session, now=now, offset_minutes=self._settings.agent_budget_utc_offset_minutes
        )
        return spent, max(Decimal(0), self._settings.agent_eval_daily_budget_usd - spent)

    @staticmethod
    async def _plan(session: AsyncSession, run_id: uuid.UUID, engine: Engine, suites: Sequence[str]) -> None:
        """Every call written down before the first is made: one score per suite and configuration, one result
        per case and repeat."""
        results: builtins.list[AgentEvalResult] = []
        for suite in suites:
            for config in suite_configs(suite):
                fingerprint = eval_fingerprint(engine, suite, config)
                score = AgentEvalScore(
                    id=uuid.uuid4(),
                    eval_run_id=run_id,
                    suite=suite,
                    config=config.value,
                    prompt_sha256=fingerprint.prompt_sha256,
                    cases_sha256=fingerprint.cases_sha256,
                    fingerprint=fingerprint.value,
                    planned_calls=len(SUITES[suite]) * repeats(suite, config),
                )
                session.add(score)
                results += [
                    AgentEvalResult(
                        id=uuid.uuid4(),
                        eval_run_id=run_id,
                        score_id=score.id,
                        position=len(results) + offset,
                        case_key=case.key,
                        repeat=repeat,
                        status=ResultStatus.PENDING.value,
                        attempts=0,
                    )
                    for offset, (case, repeat) in enumerate(
                        (
                            (case, repeat)
                            for case in SUITES[suite]
                            for repeat in range(1, repeats(suite, config) + 1)
                        ),
                        start=1,
                    )
                ]
        await session.flush()  # the scores first: a result refers to one
        session.add_all(results)
        await session.flush()

    async def cancel(self, uow: UnitOfWork, principal: Principal, eval_id: uuid.UUID) -> EvalView:
        """Stopping never needs a step-up. A call already under way is still billed, and recorded."""
        await self._authorizer.require_global(
            principal, Permission.AGENT_EVALS_RUN, action="agent.eval.cancel"
        )
        session = uow.session
        run = (
            await session.execute(
                select(AgentEvalRun)
                .where(AgentEvalRun.id == eval_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if run is None:
            raise NotFound()
        if run.status not in OPEN_STATUSES:
            raise Conflict("This evaluation has already ended.", code="EVAL_FINISHED")
        run.status = EvalStatus.CANCELLED.value
        run.cancelled_by = principal.user_id
        run.finished_at = self._clock.now()
        await session.flush()
        view = await self._view(session, principal, run)
        uow.record(
            AuditEvent(
                action="agent.eval.cancelled",
                resource_type="agent_eval",
                resource_id=str(run.id),
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                metadata={"finished_calls": view.finished_calls, "cost_usd": str(view.cost_usd)},
            )
        )
        return view

    # ------------------------------------------------------------------ reads
    async def suites(self, uow: UnitOfWork, principal: Principal) -> SuitesView:
        await self._require_read(principal)
        session = uow.session
        now = self._clock.now()
        engine = await current_engine(session, now)
        per_call = FIRST_GUESS_USD if engine is None else await self._call_cost(session, engine)
        spent, left = await self._today(session, now)
        latest = await self._latest(session, engine)
        return SuitesView(
            engine=engine,
            daily_budget_usd=self._settings.agent_eval_daily_budget_usd,
            spent_today_usd=spent,
            remaining_today_usd=left,
            items=[
                SuiteView(
                    suite=suite,
                    configs=[config.value for config in suite_configs(suite)],
                    cases=len(cases),
                    calls=planned_calls([suite]),
                    estimated_cost_usd=planned_calls([suite]) * per_call,
                    largest_call_usd=self._largest_call(engine, suite),
                    latest=latest[suite],
                )
                for suite, cases in SUITES.items()
            ],
        )

    @staticmethod
    async def _latest(
        session: AsyncSession, engine: Engine | None
    ) -> defaultdict[str, builtins.list[LatestScore]]:
        rows = (
            await session.execute(
                select(AgentEvalScore, AgentEvalRun)
                .join(AgentEvalRun, AgentEvalRun.id == AgentEvalScore.eval_run_id)
                .where(AgentEvalRun.status == EvalStatus.FINISHED.value, AgentEvalScore.passed.is_not(None))
                .ext(distinct_on(AgentEvalScore.suite, AgentEvalScore.config))
                .order_by(AgentEvalScore.suite, AgentEvalScore.config, AgentEvalRun.finished_at.desc())
            )
        ).all()
        in_use = _InUse(engine)
        latest: defaultdict[str, builtins.list[LatestScore]] = defaultdict(list)
        for score, run in rows:
            judged = Engine(provider=run.provider, model_id=run.model_id, effort=run.effort)
            latest[score.suite].append(
                LatestScore(
                    eval_id=run.id,
                    finished_at=run.finished_at or run.created_at,  # a finished one has its time
                    simulated=judged.simulated,
                    score=_score_view(score, score.planned_calls, in_use.holds(judged, score)),
                )
            )
        return latest

    async def list(
        self, uow: UnitOfWork, principal: Principal, *, limit: int, cursor: str | None
    ) -> EvalPage:
        await self._require_read(principal)
        query = select(AgentEvalRun).order_by(AgentEvalRun.created_at.desc(), AgentEvalRun.id.desc())
        if cursor is not None:
            query = query.where(tuple_(AgentEvalRun.created_at, AgentEvalRun.id) < decode_cursor(cursor))
        rows = [*(await uow.session.execute(query.limit(limit + 1))).scalars()]
        page = rows[:limit]
        return EvalPage(
            items=await self._views(uow.session, principal, page),
            next_cursor=encode_cursor(page[-1].created_at, page[-1].id) if len(rows) > limit else None,
        )

    async def get(self, uow: UnitOfWork, principal: Principal, eval_id: uuid.UUID) -> EvalDetail:
        await self._require_read(principal)
        session = uow.session
        run = (
            await session.execute(select(AgentEvalRun).where(AgentEvalRun.id == eval_id))
        ).scalar_one_or_none()
        if run is None:
            raise NotFound()
        rows = (
            await session.execute(
                select(AgentEvalResult, AgentEvalScore.suite, AgentEvalScore.config)
                .join(AgentEvalScore, AgentEvalScore.id == AgentEvalResult.score_id)
                .where(AgentEvalResult.eval_run_id == eval_id)
                .order_by(AgentEvalResult.position)
            )
        ).all()
        return EvalDetail(
            run=await self._view(session, principal, run),
            results=[
                ResultView(
                    position=result.position,
                    suite=suite,
                    config=config,
                    case_key=result.case_key,
                    repeat=result.repeat,
                    status=result.status,
                    attempts=result.attempts,
                    proposals=result.proposals or [],
                    checks=result.checks or [],
                    stop_reason=result.stop_reason,
                    cost_usd=result.cost_usd,
                    duration_ms=result.duration_ms,
                    error_code=result.error_code,
                    finished_at=result.finished_at,
                )
                for result, suite, config in rows
            ],
        )

    async def _require_read(self, principal: Principal) -> None:
        await self._authorizer.require_global(
            principal, Permission.AGENT_EVALS_READ, action="agent.eval.read"
        )

    # ------------------------------------------------------------------ views
    async def _view(self, session: AsyncSession, principal: Principal, run: AgentEvalRun) -> EvalView:
        return (await self._views(session, principal, [run]))[0]

    async def _views(
        self, session: AsyncSession, principal: Principal, runs: Sequence[AgentEvalRun]
    ) -> builtins.list[EvalView]:
        ids = [run.id for run in runs]
        finished: dict[uuid.UUID, int] = {
            row.score_id: row.finished
            for row in (
                await session.execute(
                    select(AgentEvalResult.score_id, func.count().label("finished"))
                    .where(AgentEvalResult.eval_run_id.in_(ids), AgentEvalResult.status.in_(FINAL_RESULTS))
                    .group_by(AgentEvalResult.score_id)
                )
            ).all()
        }
        scores: defaultdict[uuid.UUID, builtins.list[AgentEvalScore]] = defaultdict(list)
        for score in (
            await session.execute(select(AgentEvalScore).where(AgentEvalScore.eval_run_id.in_(ids)))
        ).scalars():
            scores[score.eval_run_id].append(score)
        in_use = _InUse(await current_engine(session, self._clock.now()))
        names = await user_names(
            session, {run.started_by for run in runs} | {run.cancelled_by for run in runs if run.cancelled_by}
        )
        views = []
        for run in runs:
            engine = Engine(provider=run.provider, model_id=run.model_id, effort=run.effort)
            own = sorted(scores[run.id], key=_suite_order)
            views.append(
                EvalView(
                    id=run.id,
                    status=run.status,
                    engine=engine,
                    max_cost_usd=run.max_cost_usd,
                    cost_usd=await budget.eval_spend(session, run.id),
                    estimated_cost_usd=await self._estimate(session, run, engine),
                    planned_calls=run.planned_calls,
                    finished_calls=sum(finished.get(score.id, 0) for score in own),
                    failure_code=run.failure_code,
                    started_by_id=run.started_by,
                    started_by_name=names.get(run.started_by, "?"),
                    cancelled_by_id=run.cancelled_by,
                    cancelled_by_name=names.get(run.cancelled_by, "?") if run.cancelled_by else None,
                    created_at=run.created_at,
                    finished_at=run.finished_at,
                    scores=[
                        _score_view(score, finished.get(score.id, 0), in_use.holds(engine, score))
                        for score in own
                    ],
                    can_cancel=run.status in OPEN_STATUSES
                    and principal.has_global(Permission.AGENT_EVALS_RUN),
                )
            )
        return views

    async def _estimate(self, session: AsyncSession, run: AgentEvalRun, engine: Engine) -> Decimal:
        """What the whole evaluation will cost: a guess from earlier ones, then from its own first calls."""
        own = (
            await session.execute(
                select(func.count(AgentEvalResult.cost_usd), func.avg(AgentEvalResult.cost_usd)).where(
                    AgentEvalResult.eval_run_id == run.id, AgentEvalResult.status == ResultStatus.DONE.value
                )
            )
        ).one()
        if own[0] >= CALLS_BEFORE_OWN_AVERAGE:
            return quantize(run.planned_calls * Decimal(own[1]))
        return quantize(run.planned_calls * await self._call_cost(session, engine, leaving_out=run.id))

    @staticmethod
    async def _call_cost(
        session: AsyncSession, engine: Engine, *, leaving_out: uuid.UUID | None = None
    ) -> Decimal:
        """The average real cost of a call on this engine, or a first guess."""
        if engine.simulated:
            return Decimal(0)
        query = (
            select(func.avg(AgentEvalResult.cost_usd))
            .join(AgentEvalRun, AgentEvalRun.id == AgentEvalResult.eval_run_id)
            .where(
                AgentEvalResult.status == ResultStatus.DONE.value,
                AgentEvalRun.provider == engine.provider,
                AgentEvalRun.model_id == engine.model_id,
                AgentEvalRun.effort == engine.effort,
            )
        )
        if leaving_out is not None:
            query = query.where(AgentEvalRun.id != leaving_out)
        average = (await session.execute(query)).scalar_one_or_none()
        return FIRST_GUESS_USD if average is None else quantize(Decimal(average))


class _InUse:
    """Whether a stored score is about the engine, prompt and cases in use now. While no worker is live the
    engine is unknown, and only the prompt and the cases can be compared."""

    def __init__(self, engine: Engine | None) -> None:
        self._engine = engine
        self._fingerprints: dict[tuple[Engine, str, str], str | None] = {}

    def holds(self, engine: Engine, score: AgentEvalScore) -> bool:
        if self._engine is not None and engine != self._engine:
            return False
        key = (engine, score.suite, score.config)
        if key not in self._fingerprints:
            known = score.suite in SUITES and EvalConfig(score.config) in suite_configs(score.suite)
            self._fingerprints[key] = (
                eval_fingerprint(engine, score.suite, EvalConfig(score.config)).value if known else None
            )
        return self._fingerprints[key] == score.fingerprint
