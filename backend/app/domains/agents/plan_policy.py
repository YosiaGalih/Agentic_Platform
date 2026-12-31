"""What the model is asked, and what of its answer may happen (ADR-008); nothing here uses the database.

A tool name is matched against the agent's allowlist, arguments are validated by strict schemas plus business
rules, and the *requester's* permissions decide. The planner uses this for runs and ``evals/`` for
evaluations, so an evaluation measures what a run would get.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.core.logging import get_logger
from app.core.text import strip_unsafe
from app.domains.agents.pricing import SCRIPTED_MODEL_ID, estimate_input_tokens, worst_case_cost
from app.domains.agents.providers.base import PlanRequest, ToolProposal
from app.domains.agents.registry import AgentSpec, resolve_model
from app.domains.agents.runtime import WorkerContext
from app.domains.agents.states import PolicyDecision
from app.domains.agents.tools import PROHIBITED_TOOL_NAMES, TOOLS, ToolArgsInvalid, ToolDefinition
from app.domains.audit.service import sanitize_metadata
from app.domains.identity.principal import Actor

log = get_logger("kbt.agents.policy")

MAX_RECORDED_STEPS = 50  # tool_executions.step_index upper bound
STOP_REASONS_OK = frozenset({"end_turn", "tool_use", "stop_sequence"})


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
    try:
        violation = tool.precondition(snapshot) if tool.precondition is not None else None
        if not violation and tool.snapshot_rule is not None:  # e.g. a package the run was not shown
            violation = tool.snapshot_rule(args, snapshot)
    except Exception as exc:  # noqa: BLE001 - a rule that fails refuses, and the paid call stays recorded
        log.error("policy_rule_failed", tool=name, error=type(exc).__name__)
        return Evaluation(name, tool, normalized, PolicyDecision.DENY, "rule_failed", None)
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
