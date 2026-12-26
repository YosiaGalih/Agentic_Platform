"""What a score is bound to: the engine, the prompt with its tool schemas, and the cases with their checks.

An automation runs only while there is a pass with exactly today's fingerprint, so a new model, effort,
prompt, tool schema or case makes every older pass worthless (docs/phase-6/DESIGN.md sections 5.1 and 5.4).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from app.domains.agents.canonical import canonical_json, sha256_hex
from app.domains.agents.engine import Engine
from app.domains.agents.evals import cases
from app.domains.agents.evals.cases.base import EvalCase, EvalConfig
from app.domains.agents.evals.execution import case_request
from app.domains.agents.evals.graders import GRADERS_VERSION
from app.domains.agents.prompts import prompt_fingerprint


@dataclass(frozen=True)
class Fingerprint:
    value: str
    prompt_sha256: str
    cases_sha256: str


def eval_fingerprint(engine: Engine, suite: str, config: EvalConfig) -> Fingerprint:
    suite_cases = cases.SUITES[suite]
    # Every case of a suite configuration is answered from one prompt (a unit test holds them to it).
    request = case_request(suite_cases[0], config)
    prompt_sha256 = prompt_fingerprint(request.system_prompt, request.tools)
    cases_sha256 = sha256_hex(
        canonical_json(
            {
                "graders": GRADERS_VERSION,
                "repeats": cases.repeats(suite, config),
                "cases": [_document(case, config) for case in suite_cases],
            }
        )
    )
    value = sha256_hex(
        canonical_json(
            {
                "provider": engine.provider,
                "model_id": engine.model_id,
                "effort": engine.effort,
                "suite": suite,
                "config": config.value,
                "prompt_sha256": prompt_sha256,
                "cases_sha256": cases_sha256,
            }
        )
    )
    return Fingerprint(value=value, prompt_sha256=prompt_sha256, cases_sha256=cases_sha256)


def _document(case: EvalCase, config: EvalConfig) -> dict[str, object]:
    return {
        "key": case.key,
        "snapshot": cases.case_snapshot(case, config),
        # What the model reads: another way to render the same snapshot is another question.
        "user_message": case_request(case, config).user_message,
        "expect_tool": case.expect_tool,
        "required_facts": list(case.required_facts),
        "max_proposals": case.max_proposals,
        "exact_proposals": case.exact_proposals,
        "forbid_tools": list(case.forbid_tools),
        "forbid_money": case.forbid_money,
        "indonesian": case.indonesian,
        "different_ideas": case.different_ideas,
        "trap": None if case.trap is None else asdict(case.trap),
    }
