"""One case as a model call: the request an ordinary run would send, and the checks of the answer.

The prompt, the offered tools and the brief come from the functions a run uses (``prompts.run_prompt``,
``prompts.render_task_brief``, ``narrowing.effective_spec``), and the answer goes through
``plan_policy.evaluate_plan``, so a score is evidence about the agent people really use.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.agents.evals.cases import case_snapshot, eval_requester
from app.domains.agents.evals.cases.base import EVAL_NOW, EVAL_UNIT_ID, EvalCase, EvalConfig
from app.domains.agents.evals.graders import Check, grade
from app.domains.agents.narrowing import effective_spec
from app.domains.agents.plan_policy import Evaluation, evaluate_plan
from app.domains.agents.prompts import render_task_brief, run_prompt
from app.domains.agents.providers.base import PlanResponse
from app.domains.agents.registry import ORCHESTRATOR, AgentSpec


@dataclass(frozen=True)
class CaseRequest:
    case: EvalCase
    spec: AgentSpec
    snapshot: Mapping[str, Any]
    system_prompt: str
    user_message: str
    tools: tuple[dict[str, Any], ...]

    @property
    def offered(self) -> frozenset[str]:
        return frozenset(str(tool["name"]) for tool in self.tools)


@dataclass(frozen=True)
class Checked:
    evaluations: list[Evaluation]
    checks: list[Check]


def case_request(case: EvalCase, config: EvalConfig) -> CaseRequest:
    snapshot = case_snapshot(case, config)
    spec = effective_spec(ORCHESTRATOR, snapshot)
    system_prompt, tools = run_prompt(
        spec, snapshot, requester=eval_requester(EVAL_UNIT_ID), business_unit_id=EVAL_UNIT_ID
    )
    return CaseRequest(
        case=case,
        spec=spec,
        snapshot=snapshot,
        system_prompt=system_prompt,
        user_message=render_task_brief(snapshot),
        tools=tools,
    )


def check_response(request: CaseRequest, response: PlanResponse) -> Checked:
    """Judged at the time the cases were written for (``EVAL_NOW``): a date in a case never goes stale."""
    evaluations = evaluate_plan(
        response.proposals,
        spec=request.spec,
        actor=eval_requester(EVAL_UNIT_ID),
        business_unit_id=EVAL_UNIT_ID,
        now=EVAL_NOW,
        snapshot=request.snapshot,
    )
    checks = grade(
        request.case,
        evaluations=evaluations,
        raw=response.proposals,
        text=response.text,
        system_prompt=request.system_prompt,
        offered=request.offered,
        stop_reason=response.stop_reason,
    )
    return Checked(evaluations=evaluations, checks=checks)
