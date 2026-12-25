"""PLAN jobs: one model call proposes the plan; the application validates every proposal (ADR-008).

Transaction 1 re-checks the run and reserves the worst-case cost; the model is called outside any
transaction; transaction 2 settles the actual cost and records the plan. Model output is untrusted:
tool names are matched against the agent's allowlist, arguments are validated by strict schemas plus
business rules, and the *requester's* permissions decide. Any denied proposal rejects the whole plan.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from app.core.text import strip_unsafe
from app.domains.agents import approvals, budget, events, jobs
from app.domains.agents.canonical import payload_hash
from app.domains.agents.guards import preflight, requester_actor
from app.domains.agents.lifecycle import agent_actor, fail_run, finish_run, lock_run, touch
from app.domains.agents.pricing import SCRIPTED_MODEL_ID, estimate_input_tokens, worst_case_cost
from app.domains.agents.prompts import prompt_fingerprint, render_task_brief, run_prompt
from app.domains.agents.providers.base import PlanRequest, PlanResponse, ProviderError, ToolProposal
from app.domains.agents.registry import AgentSpec, resolve_model
from app.domains.agents.runtime import TransientJobError, WorkerContext
from app.domains.agents.states import FailureCode, PolicyDecision, RunMode, RunStatus, StepStatus
from app.domains.agents.tools import PROHIBITED_TOOL_NAMES, TOOLS, RiskLevel, ToolArgsInvalid, ToolDefinition
from app.domains.audit.service import ActorType, AuditEvent, Outcome, sanitize_metadata
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.principal import Actor
from app.infrastructure.db import RlsContext
from app.infrastructure.models import AgentRun, Approval, ToolExecution

MAX_RECORDED_STEPS = 50  # tool_executions.step_index upper bound
STOP_REASONS_OK = frozenset({"end_turn", "tool_use", "stop_sequence"})


@dataclass(frozen=True)
class Prepared:
    run_id: uuid.UUID
    spec: AgentSpec
    request: PlanRequest
    reservation: budget.Reservation

    def sent(self) -> dict[str, Any]:
        """For the audit, what the model was sent. Run creation fingerprints the prompt with the requester's
        permissions at that time; the planner offers the tools their permissions allow when it plans
        (``tools.offered_tools``), so each model call records both."""
        return {
            "prompt_sha256": prompt_fingerprint(self.request.system_prompt, self.request.tools),
            "offered_tools": [str(tool.get("name")) for tool in self.request.tools],
        }


@dataclass(frozen=True)
class Evaluation:
    tool_name: str
    tool: ToolDefinition | None
    input: dict[str, Any]
    decision: PolicyDecision
    reason: str | None
    summary: str | None


def untrusted_input(raw: Any) -> dict[str, Any]:
    """A bounded, redacted copy of model input that is kept for review only (never executed)."""
    value = sanitize_metadata(dict(raw) if isinstance(raw, Mapping) else {"value": raw})
    return value if isinstance(value, dict) else {"value": str(value)}


def evaluate(
    proposal: ToolProposal,
    *,
    spec: AgentSpec,
    actor: Actor | None,
    business_unit_id: uuid.UUID,
    now: datetime,
    snapshot: Mapping[str, Any],
) -> Evaluation:
    name = proposal.name if isinstance(proposal.name, str) else ""
    tool = TOOLS.get(name) if name in spec.allowed_tools and name not in PROHIBITED_TOOL_NAMES else None
    if tool is None:
        return Evaluation(
            # Shown to reviewers: no control or bidi characters that could disguise what was proposed.
            " ".join(strip_unsafe(name, max_length=100).split()) or "?",
            None,
            untrusted_input(proposal.input),
            PolicyDecision.DENY,
            "tool_not_allowed",
            None,
        )
    try:
        args = tool.validate_args(proposal.input, now)
    except ToolArgsInvalid as exc:
        return Evaluation(name, tool, untrusted_input(proposal.input), PolicyDecision.DENY, exc.reason, None)
    normalized = args.model_dump(mode="json")
    if actor is None or not all(actor.can_in_business_unit(p, business_unit_id) for p in tool.permissions):
        return Evaluation(name, tool, normalized, PolicyDecision.DENY, "requester_lacks_permission", None)
    violation = tool.precondition(snapshot) if tool.precondition is not None else None
    if not violation and tool.snapshot_rule is not None:  # e.g. a package the run was not shown
        violation = tool.snapshot_rule(args, snapshot)
    if violation:  # e.g. a drafting tool for a task without a creative project
        return Evaluation(name, tool, normalized, PolicyDecision.DENY, f"business_rule:{violation}", None)
    decision = PolicyDecision.REQUIRES_APPROVAL if tool.requires_approval else PolicyDecision.ALLOW
    return Evaluation(name, tool, normalized, decision, None, tool.summarize(args))


def evaluate_plan(
    proposals: Sequence[ToolProposal],
    *,
    spec: AgentSpec,
    actor: Actor | None,
    business_unit_id: uuid.UUID,
    now: datetime,
    snapshot: Mapping[str, Any],
) -> list[Evaluation]:
    """Every proposal of one plan checked, those past the agent's limit refused. An evaluation of the agent
    (``evals/``) judges its answers with this same function."""
    evaluations = []
    for index, proposal in enumerate(proposals[:MAX_RECORDED_STEPS], start=1):
        evaluation = evaluate(
            proposal,
            spec=spec,
            actor=actor,
            business_unit_id=business_unit_id,
            now=now,
            snapshot=snapshot,
        )
        if index > spec.max_tool_calls:
            evaluation = replace(
                evaluation, decision=PolicyDecision.DENY, reason="tool_call_limit_exceeded", summary=None
            )
        evaluations.append(evaluation)
    return evaluations


def model_request(
    ctx: WorkerContext,
    spec: AgentSpec,
    *,
    system_prompt: str,
    tools: tuple[dict[str, Any], ...],
    user_message: str,
    snapshot: Mapping[str, Any],
) -> PlanRequest:
    """The request this worker's provider and settings make of a prompt. An evaluation asks the model with
    this same function, so it measures what a run would get."""
    settings = ctx.settings
    scripted = ctx.provider.name == "scripted"
    return PlanRequest(
        model=SCRIPTED_MODEL_ID if scripted else resolve_model(spec.model_alias, settings),
        system_prompt=system_prompt,
        user_message=user_message,
        tools=tools,
        max_tokens=settings.agent_max_output_tokens,
        effort=settings.agent_effort,
        timeout_seconds=settings.agent_request_timeout_seconds,
        refusal_fallback=settings.agent_refusal_fallback and not scripted,
        snapshot=snapshot,
    )


def reservation_amount(ctx: WorkerContext, request: PlanRequest) -> Decimal:
    """The most the call can cost; what is reserved before it is made."""
    if ctx.provider.name == "scripted":
        return Decimal(0)
    tokens = estimate_input_tokens(request.system_prompt, request.user_message, list(request.tools))
    return worst_case_cost(tokens, request.max_tokens, attempts=2 if request.refusal_fallback else 1)


class Planner:
    def __init__(self, ctx: WorkerContext) -> None:
        self._ctx = ctx

    def _rls(self, job: jobs.ClaimedJob) -> RlsContext:
        return RlsContext(user_id=None, business_unit_ids=frozenset({job.business_unit_id}))

    async def handle(self, job: jobs.ClaimedJob) -> None:
        prepared = await self._prepare(job)
        if prepared is None:
            return
        try:
            response = await self._ctx.provider.plan(prepared.request)
        except ProviderError as exc:
            await self._call_failed(job, prepared, exc)
            if exc.transient:
                raise TransientJobError(exc.code) from exc
            return
        await self._record(job, prepared, response)

    # ------------------------------------------------------------------ transaction 1
    def _build_request(self, run: AgentRun, spec: AgentSpec, requester: Actor) -> PlanRequest:
        system, tools = run_prompt(
            spec, run.input_snapshot, requester=requester, business_unit_id=run.business_unit_id
        )
        return model_request(
            self._ctx,
            spec,
            system_prompt=system,
            tools=tools,
            user_message=render_task_brief(run.input_snapshot),
            snapshot=run.input_snapshot,
        )

    async def _prepare(self, job: jobs.ClaimedJob) -> Prepared | None:
        ctx = self._ctx
        async with ctx.database.session(self._rls(job)) as session:
            uow = UnitOfWork(session, ctx.audit)
            now = ctx.clock.now()
            run = await lock_run(session, job.run_id)
            if not await jobs.holds_lease(session, job):
                return None  # the lease expired and was reclaimed: no (paid) model call on its behalf
            if run is None or run.status not in (RunStatus.RECEIVED.value, RunStatus.PLANNING.value):
                await jobs.finish(session, job, now=now)
                await uow.commit()
                return None
            failure, spec, requester = await preflight(session, run, now)
            if (
                failure is None
                and spec is not None
                and await budget.model_calls(session, run.id) >= spec.max_turns
            ):
                failure = FailureCode.TURN_LIMIT_REACHED
            if failure is not None or spec is None or requester is None:
                await fail_run(uow, run, code=failure or FailureCode.AGENT_DISABLED, now=now)
                await uow.commit()
                return None
            request = self._build_request(run, spec, requester)
            try:
                reservation = await budget.reserve(
                    session,
                    run_id=run.id,
                    business_unit_id=run.business_unit_id,
                    agent_key=run.agent_key,
                    requested_by=run.requested_by,
                    model_alias=run.model_alias,
                    model_id=request.model,
                    amount=reservation_amount(ctx, request),
                    now=now,
                    daily_budget=ctx.settings.agent_daily_budget_usd,
                    run_budget=ctx.settings.agent_run_budget_usd,
                    offset_minutes=ctx.settings.agent_budget_utc_offset_minutes,
                )
            except budget.BudgetExceeded as exc:
                await fail_run(uow, run, code=FailureCode.BUDGET_EXCEEDED, now=now)
                uow.record(
                    AuditEvent(
                        action="agent.budget.exceeded",
                        resource_type="agent_run",
                        resource_id=str(run.id),
                        outcome=Outcome.DENIED,
                        actor_type=ActorType.AGENT,
                        actor_user_id=run.requested_by,
                        business_unit_id=run.business_unit_id,
                        reason_code=f"{exc.scope}_budget",
                        run_id=run.id,
                    )
                )
                await uow.commit()
                return None
            run.status = RunStatus.PLANNING.value
            run.started_at = run.started_at or now
            run.deadline_at = run.deadline_at or now + timedelta(seconds=spec.max_runtime_seconds)
            run.model_calls += 1
            touch(run, now)
            await events.append(
                session,
                run_id=run.id,
                business_unit_id=run.business_unit_id,
                event_type="model.call.started",
                trust=events.Trust.SYSTEM,
                actor=events.EventActor.AGENT,
                actor_user_id=run.requested_by,
                now=now,
                payload={
                    "model": request.model,
                    "reserved_usd": str(reservation.amount),
                    "call": run.model_calls,
                },
            )
            await uow.commit()
            return Prepared(run_id=run.id, spec=spec, request=request, reservation=reservation)

    # ------------------------------------------------------------------ failed call
    async def _call_failed(self, job: jobs.ClaimedJob, prepared: Prepared, exc: ProviderError) -> None:
        ctx = self._ctx
        async with ctx.database.session(self._rls(job)) as session:
            uow = UnitOfWork(session, ctx.audit)
            now = ctx.clock.now()
            run = await lock_run(session, prepared.run_id)
            cost = await budget.close_failed_call(
                session,
                prepared.reservation,
                # No HTTP response but the request left: it may have been billed. A request that never
                # left (no connection) cannot have been, so its reservation is released.
                billable=exc.status is None and exc.request_sent,
                request_id=exc.request_id,
                outcome=exc.code,
                now=now,
            )
            if run is None:
                await uow.commit()
                return
            run.cost_usd += cost
            touch(run, now)
            uow.record(
                AuditEvent(
                    action="agent.model.call",
                    resource_type="agent_run",
                    resource_id=str(run.id),
                    outcome=Outcome.FAILED,
                    actor_type=ActorType.AGENT,
                    actor_user_id=run.requested_by,
                    business_unit_id=run.business_unit_id,
                    reason_code=exc.code,
                    run_id=run.id,
                    metadata={
                        "model": prepared.request.model,
                        "status": exc.status,
                        "transient": exc.transient,
                        "request_sent": exc.request_sent,
                        "provider_request_id": exc.request_id,
                        "cost_usd": str(cost),
                        **prepared.sent(),
                    },
                )
            )
            if not exc.transient and run.status == RunStatus.PLANNING.value:
                await fail_run(uow, run, code=FailureCode.MODEL_ERROR, now=now)
            await uow.commit()

    # ------------------------------------------------------------------ transaction 2
    async def _record(self, job: jobs.ClaimedJob, prepared: Prepared, response: PlanResponse) -> None:
        ctx = self._ctx
        async with ctx.database.session(self._rls(job)) as session:
            uow = UnitOfWork(session, ctx.audit)
            now = ctx.clock.now()
            run = await lock_run(session, prepared.run_id)  # lock order: run, then its ledger rows
            cost, usage = budget.billed_usage(response)
            settled = await budget.settle(
                session,
                prepared.reservation,
                cost=cost,
                usage=usage,
                model_id=response.model_id,
                request_id=response.request_id,
                stop_reason=response.stop_reason,
                outcome="ok",
                now=now,
            )
            if run is None:
                await uow.commit()
                return
            run.model_id = response.model_id[:100]
            if settled:  # else the sweeper already charged the reservation to this run
                run.input_tokens += usage.input_tokens
                run.output_tokens += usage.output_tokens
                run.cache_read_tokens += usage.cache_read_tokens
                run.cache_write_tokens += usage.cache_write_tokens
                run.cost_usd += cost
            touch(run, now)
            uow.record(
                AuditEvent(
                    action="agent.model.call",
                    resource_type="agent_run",
                    resource_id=str(run.id),
                    outcome=Outcome.SUCCESS,
                    actor_type=ActorType.AGENT,
                    actor_user_id=run.requested_by,
                    business_unit_id=run.business_unit_id,
                    run_id=run.id,
                    metadata={
                        "model": response.model_id,
                        "stop_reason": response.stop_reason,
                        # Key names avoid "token": the audit redacts such keys as secrets.
                        "usage": {
                            "input": usage.input_tokens,
                            "output": usage.output_tokens,
                            "cache_read": usage.cache_read_tokens,
                            "cache_write": usage.cache_write_tokens,
                        },
                        "cost_usd": str(cost),
                        "fallback_used": response.fallback_used,
                        "ledger_settled": settled,
                        "provider_request_id": response.request_id,
                        "proposals": len(response.proposals),
                        **prepared.sent(),
                    },
                )
            )
            # A cancelled/expired run, or a lost lease (another worker owns the job now): keep only the
            # settlement and the audit entry; the plan is discarded.
            if run.status != RunStatus.PLANNING.value or not await jobs.finish(session, job, now=now):
                await uow.commit()
                return
            # Checkpoint after the model call: a switch flipped, a deadline passed or access revoked while
            # the call was in flight discards the plan (the call itself stays settled and audited above).
            failure, _, _ = await preflight(session, run, now)
            if failure is not None:
                await fail_run(uow, run, code=failure, now=now)
            elif response.stop_reason == "refusal":
                await fail_run(uow, run, code=FailureCode.MODEL_REFUSED, now=now)
            elif response.stop_reason == "max_tokens":
                await fail_run(uow, run, code=FailureCode.MODEL_OUTPUT_TRUNCATED, now=now)
            elif response.stop_reason not in STOP_REASONS_OK:
                await fail_run(uow, run, code=FailureCode.MODEL_ERROR, now=now)
            else:
                await self._apply_plan(uow, run, prepared.spec, response, now)
            await uow.commit()

    async def _apply_plan(
        self, uow: UnitOfWork, run: AgentRun, spec: AgentSpec, response: PlanResponse, now: datetime
    ) -> None:
        session = uow.session
        actor = await requester_actor(session, run)
        evaluations = evaluate_plan(
            response.proposals,
            spec=spec,
            actor=actor,
            business_unit_id=run.business_unit_id,
            now=now,
            snapshot=run.input_snapshot,
        )
        too_many = len(response.proposals) > spec.max_tool_calls
        rejected = too_many or any(e.decision is PolicyDecision.DENY for e in evaluations)
        plan_only = run.mode == RunMode.PLAN_ONLY.value

        steps: list[tuple[ToolExecution, Evaluation]] = []
        for index, evaluation in enumerate(evaluations, start=1):
            if evaluation.decision is PolicyDecision.DENY:
                status = StepStatus.DENIED
            elif rejected:
                status = StepStatus.SKIPPED
            elif plan_only:
                status = StepStatus.PROPOSED
            else:
                status = StepStatus.PENDING
            tool = evaluation.tool
            input_hash = payload_hash(evaluation.input)
            step = ToolExecution(
                id=uuid.uuid4(),
                business_unit_id=run.business_unit_id,
                run_id=run.id,
                step_index=index,
                tool_name=evaluation.tool_name,
                tool_version=tool.version if tool else 0,
                risk_level=(tool.risk if tool else RiskLevel.CRITICAL).value,
                requires_approval=tool.requires_approval if tool else True,
                input=evaluation.input,
                input_hash=input_hash,
                policy_decision=evaluation.decision.value,
                policy_reason=evaluation.reason,
                status=status.value,
                idempotency_key=f"step-{index}-{input_hash[:16]}",
                output=None,
                error_code=None,
                created_at=now,
                started_at=None,
                finished_at=now if status in (StepStatus.DENIED, StepStatus.SKIPPED) else None,
            )
            session.add(step)
            steps.append((step, evaluation))
        await session.flush()

        run.plan_summary = strip_unsafe(response.text, max_length=4000) or None
        run.tool_call_count = len(steps)
        touch(run, now)
        decisions: dict[str, int] = {}
        for evaluation in evaluations:
            decisions[evaluation.decision.value] = decisions.get(evaluation.decision.value, 0) + 1
        await events.append(
            session,
            run_id=run.id,
            business_unit_id=run.business_unit_id,
            event_type="plan.recorded",
            trust=events.Trust.UNTRUSTED,
            actor=events.EventActor.AGENT,
            actor_user_id=run.requested_by,
            now=now,
            payload={
                "steps": len(steps),
                "tools": [e.tool_name for e in evaluations],
                "decisions": decisions,
            },
        )
        actor_ref = agent_actor(run)
        uow.record(
            AuditEvent(
                action="agent.plan.recorded",
                resource_type="agent_run",
                resource_id=str(run.id),
                outcome=Outcome.SUCCESS,
                actor_type=actor_ref.actor_type,
                actor_user_id=actor_ref.user_id,
                business_unit_id=run.business_unit_id,
                run_id=run.id,
                metadata={
                    "steps": len(steps),
                    "proposals": len(response.proposals),
                    "decisions": decisions,
                    "tools": [e.tool_name for e in evaluations],
                    "mode": run.mode,
                },
            )
        )
        for step, evaluation in steps:
            if evaluation.decision is PolicyDecision.DENY:
                uow.record(
                    AuditEvent(
                        action="agent.tool.denied",
                        resource_type="tool_execution",
                        resource_id=str(step.id),
                        outcome=Outcome.DENIED,
                        actor_type=actor_ref.actor_type,
                        actor_user_id=actor_ref.user_id,
                        business_unit_id=run.business_unit_id,
                        reason_code=evaluation.reason,
                        run_id=run.id,
                        metadata={"tool": evaluation.tool_name, "step_index": step.step_index},
                    )
                )

        if rejected:
            await fail_run(uow, run, code=FailureCode.PLAN_REJECTED_BY_POLICY, now=now)
            return
        if plan_only or not steps:
            note = (
                f"Rencana tercatat: {len(steps)} langkah diusulkan "
                "(mode rencana saja, tidak ada yang dieksekusi)."
                if plan_only
                else "Tidak ada langkah yang diusulkan agent."
            )
            await finish_run(
                uow,
                run,
                status=RunStatus.COMPLETED,
                now=now,
                actor=actor_ref,
                result_summary=note,
                audit_action="agent_run.completed",
            )
            return

        created: list[Approval] = []
        for step, evaluation in steps:
            if evaluation.decision is PolicyDecision.REQUIRES_APPROVAL:
                approval = await approvals.create_for_step(
                    session,
                    run=run,
                    step=step,
                    summary=evaluation.summary or step.tool_name,
                    now=now,
                    ttl_seconds=self._ctx.settings.agent_approval_ttl_seconds,
                )
                created.append(approval)
                uow.record(
                    AuditEvent(
                        action="approval.requested",
                        resource_type="approval",
                        resource_id=str(approval.id),
                        outcome=Outcome.SUCCESS,
                        actor_type=actor_ref.actor_type,
                        actor_user_id=actor_ref.user_id,
                        business_unit_id=run.business_unit_id,
                        run_id=run.id,
                        metadata={
                            "tool": approval.tool_name,
                            "risk": approval.risk_level,
                            "payload_hash": approval.payload_hash,
                            "expires_at": approval.expires_at.isoformat(),
                        },
                    )
                )
                await events.append(
                    session,
                    run_id=run.id,
                    business_unit_id=run.business_unit_id,
                    event_type="approval.requested",
                    trust=events.Trust.SYSTEM,
                    actor=events.EventActor.SYSTEM,
                    now=now,
                    payload={
                        "approval_id": approval.id,
                        "tool": approval.tool_name,
                        "risk": approval.risk_level,
                    },
                )
        if created:
            run.status = RunStatus.WAITING_APPROVAL.value
            run.deadline_at = None  # waiting for people does not count against the runtime limit
            touch(run, now)
            await approvals.notify_deciders(session, run, created, now)
            return
        run.status = RunStatus.RUNNING.value
        run.deadline_at = now + timedelta(seconds=spec.max_runtime_seconds)
        touch(run, now)
        await jobs.enqueue(
            session,
            run_id=run.id,
            business_unit_id=run.business_unit_id,
            kind=jobs.JobKind.EXECUTE,
            now=now,
            max_attempts=self._ctx.settings.agent_job_max_attempts,
        )
        await events.append(
            session,
            run_id=run.id,
            business_unit_id=run.business_unit_id,
            event_type="execution.queued",
            trust=events.Trust.SYSTEM,
            actor=events.EventActor.SYSTEM,
            now=now,
        )
