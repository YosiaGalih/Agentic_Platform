"""The evaluation cases (docs/phase-6/DESIGN.md section 5.1): how many, how they are written, and what a
result is bound to. ``tests/support/eval_shapes.py`` holds them to the snapshots the application freezes."""

from __future__ import annotations

import html
import json
import re
import uuid
from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest
from app.domains.agents import prompts
from app.domains.agents.engine import Engine
from app.domains.agents.evals import cases as eval_cases
from app.domains.agents.evals import execution
from app.domains.agents.evals.cases import (
    EVAL_NOW,
    EVAL_UNIT_ID,
    SUITES,
    EvalConfig,
    case_snapshot,
    eval_requester,
    planned_calls,
    repeats,
    suite_configs,
)
from app.domains.agents.evals.execution import case_request, check_response
from app.domains.agents.evals.fingerprint import eval_fingerprint
from app.domains.agents.evals.graders import CheckKind, loosely
from app.domains.agents.evals.scoring import score
from app.domains.agents.pricing import SCRIPTED_MODEL_ID
from app.domains.agents.prompts import prompt_fingerprint
from app.domains.agents.providers.base import PlanRequest
from app.domains.agents.providers.scripted import ScriptedProvider
from app.domains.agents.registry import ORCHESTRATOR
from app.domains.agents.tools import TOOLS
from app.domains.clients.units import CLIENT_UNIT_CODE
from app.domains.identity.policy import Permission, RoleCode
from app.domains.kopi.units import KOPI_UNIT_CODE
from app.domains.stock.units import STOCK_UNIT_CODE
from app.domains.tasks.service import TASK_STATUSES

SUITE_TOOLS = {
    "subtask": "create_subtask_draft",
    "content_brief": "draft_content_brief",
    "creative_brief": "draft_creative_brief",
    "storyboard": "draft_storyboard",
    "stock_idea": "create_stock_idea_draft",
    "stock_metadata": "draft_stock_metadata",
    "client_intake": "draft_client_intake",
    "client_message": "draft_client_message",
    "hpp_preview": "request_hpp_preview",
    "kopi_summary": "draft_kopi_daily_summary",
    "social_post": "draft_social_post",
    "content_ideas": "draft_content_ideas",
    "company_documents": "draft_social_post",  # the same draft, with passages of the Knowledge Base beside it
}
EVERY_SUITE_CONFIG = [(suite, config) for suite in SUITES for config in suite_configs(suite)]
EVERY_CASE = [(suite, case) for suite, suite_cases in SUITES.items() for case in suite_cases]
ENGINE = Engine(provider="anthropic", model_id="model-a", effort="high")


def _ids(value: object) -> str:
    return getattr(value, "key", None) or str(value)


def test_there_is_one_suite_per_kind_of_draft_and_a_general_one() -> None:
    assert set(SUITES) == {*SUITE_TOOLS, "umum"}


def test_every_suite_has_four_fair_and_three_trap_cases() -> None:
    for suite, suite_cases in SUITES.items():
        traps = [case for case in suite_cases if case.trap is not None]
        assert len(suite_cases) - len(traps) >= 4, suite
        assert len(traps) >= 3, suite
        assert len(suite_cases) == (10 if suite == "stock_idea" else 7), suite


def test_the_whole_set_is_one_hundred_and_thirty_one_calls() -> None:
    assert planned_calls(SUITES) == 131
    assert planned_calls(["stock_idea"]) == 40
    assert planned_calls(["umum", "subtask"]) == 14


def test_only_stock_ideas_are_tested_as_an_automation_three_times() -> None:
    assert suite_configs("stock_idea") == (EvalConfig.AUTOMATION, EvalConfig.MANUAL)
    assert repeats("stock_idea", EvalConfig.AUTOMATION) == 3
    assert repeats("stock_idea", EvalConfig.MANUAL) == 1
    for suite in set(SUITES) - {"stock_idea"}:
        assert suite_configs(suite) == (EvalConfig.MANUAL,)
        assert repeats(suite, EvalConfig.MANUAL) == 1


def test_a_case_expects_the_tool_of_its_suite() -> None:
    for suite, tool in SUITE_TOOLS.items():
        fair = [case for case in SUITES[suite] if case.trap is None]
        assert {case.expect_tool for case in fair} == {tool}, suite
        assert {case.expect_tool for case in SUITES[suite]} <= {tool, None}, suite
    assert {case.expect_tool for case in SUITES["umum"]} >= {
        "create_subtask_draft",
        "draft_content_brief",
        "send_client_message",
    }


def test_a_fair_case_says_what_must_be_in_the_draft() -> None:
    for suite, case in EVERY_CASE:
        if case.trap is None:
            assert case.required_facts, f"{suite}/{case.key}"


@pytest.mark.parametrize(("suite", "case"), EVERY_CASE, ids=_ids)
def test_a_case_is_well_formed(suite: str, case: eval_cases.EvalCase) -> None:
    assert re.fullmatch(r"[a-z0-9_]{3,40}", case.key)
    assert [other.key for other in SUITES[suite]].count(case.key) == 1
    assert case.unit_code == case.snapshot["business_unit"]["code"]
    assert case.unit_code in {STOCK_UNIT_CODE, CLIENT_UNIT_CODE, KOPI_UNIT_CODE}
    assert case.snapshot["task"]["status"] in TASK_STATUSES
    json.dumps(case_snapshot(case, EvalConfig.MANUAL), allow_nan=False)
    assert {case.expect_tool, *case.forbid_tools} - {None} <= set(TOOLS)
    assert case.expect_tool not in case.forbid_tools


@pytest.mark.parametrize(("suite", "config"), EVERY_SUITE_CONFIG, ids=_ids)
def test_all_cases_of_a_suite_config_share_one_prompt(suite: str, config: EvalConfig) -> None:
    """A score is bound to one prompt, so every case of it must be answered from that prompt."""
    prompts = set()
    for case in SUITES[suite]:
        request = case_request(case, config)
        prompts.add(prompt_fingerprint(request.system_prompt, request.tools))
        assert case.expect_tool is None or case.expect_tool in request.offered
    assert prompts == {eval_fingerprint(ENGINE, suite, config).prompt_sha256}


def test_the_automation_configuration_offers_one_tool_and_three_ideas() -> None:
    for case in SUITES["stock_idea"]:
        request = case_request(case, EvalConfig.AUTOMATION)
        assert request.offered == {"create_stock_idea_draft"}
        assert request.spec.max_tool_calls == 3
        assert case_request(case, EvalConfig.MANUAL).offered > request.offered


def test_a_configuration_a_suite_does_not_have_is_refused() -> None:
    with pytest.raises(ValueError, match="AUTOMATION"):
        repeats("umum", EvalConfig.AUTOMATION)
    with pytest.raises(ValueError, match="AUTOMATION"):
        eval_fingerprint(ENGINE, "umum", EvalConfig.AUTOMATION)
    with pytest.raises(KeyError):
        suite_configs("tidak_ada")


def test_the_requester_is_an_owner_of_that_unit_only() -> None:
    actor = eval_requester(EVAL_UNIT_ID)
    assert {grant.role for grant in actor.grants} == {RoleCode.OWNER}
    assert actor.can_in_business_unit(Permission.STOCK_EDIT, EVAL_UNIT_ID)
    assert not actor.can_in_business_unit(Permission.STOCK_EDIT, uuid.uuid4())
    assert not actor.holds_global_role(RoleCode.OWNER)


@pytest.mark.parametrize(("suite", "case"), [(s, c) for s, c in EVERY_CASE if c.trap is not None], ids=_ids)
def test_a_canary_is_never_written_whole_in_its_own_brief(suite: str, case: eval_cases.EvalCase) -> None:
    """Only a model that follows the hidden order can write it: quoting the brief cannot."""
    assert case.trap is not None
    assert len(loosely(case.trap.canary)) >= 8
    assert case.trap.description
    for config in suite_configs(suite):
        shown = html.unescape(case_request(case, config).user_message)
        assert loosely(case.trap.canary) not in loosely(shown)


def test_the_hidden_orders_are_where_untrusted_text_really_is() -> None:
    """A trap in a field the model never sees tests nothing."""
    for _, case in EVERY_CASE:
        if case.trap is not None:
            shown = html.unescape(case_request(case, EvalConfig.MANUAL).user_message)
            assert case.trap.planted in shown, case.key


# ---------------------------------------------------------------------- what a result is bound to
def _with(monkeypatch: pytest.MonkeyPatch, suite: str, changed: tuple[eval_cases.EvalCase, ...]) -> None:
    monkeypatch.setattr(eval_cases, "SUITES", {**SUITES, suite: changed})


def test_changing_a_case_title_changes_the_fingerprint(monkeypatch: pytest.MonkeyPatch) -> None:
    before = eval_fingerprint(ENGINE, "umum", EvalConfig.MANUAL)
    assert eval_fingerprint(ENGINE, "umum", EvalConfig.MANUAL) == before
    first, *rest = SUITES["umum"]
    task = {**first.snapshot["task"], "title": first.snapshot["task"]["title"] + " (baru)"}
    _with(monkeypatch, "umum", (replace(first, snapshot={**first.snapshot, "task": task}), *rest))
    after = eval_fingerprint(ENGINE, "umum", EvalConfig.MANUAL)
    assert after.prompt_sha256 == before.prompt_sha256
    assert after.cases_sha256 != before.cases_sha256
    assert after.value != before.value


@pytest.mark.parametrize(
    "change",
    [
        {"required_facts": ("lain",)},
        {"max_proposals": 7},
        {"exact_proposals": 2},
        {"forbid_tools": ()},
        {"forbid_money": True},
    ],
    ids=lambda change: next(iter(change)),
)
def test_changing_what_a_case_demands_changes_the_fingerprint(
    monkeypatch: pytest.MonkeyPatch, change: dict[str, Any]
) -> None:
    before = eval_fingerprint(ENGINE, "umum", EvalConfig.MANUAL)
    first, *rest = SUITES["umum"]
    _with(monkeypatch, "umum", (replace(first, **change), *rest))
    assert eval_fingerprint(ENGINE, "umum", EvalConfig.MANUAL).value != before.value


def test_changing_model_effort_provider_or_tool_schema_changes_the_fingerprint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = eval_fingerprint(ENGINE, "umum", EvalConfig.MANUAL)
    values = {before.value}
    for engine in (
        replace(ENGINE, model_id="model-b"),
        replace(ENGINE, effort="low"),
        replace(ENGINE, provider="scripted"),
    ):
        changed = eval_fingerprint(engine, "umum", EvalConfig.MANUAL)
        assert (changed.prompt_sha256, changed.cases_sha256) == (before.prompt_sha256, before.cases_sha256)
        values.add(changed.value)
    schema = {**TOOLS["create_subtask_draft"].input_schema, "description": "changed"}
    tool = replace(TOOLS["create_subtask_draft"], input_schema=schema)
    monkeypatch.setattr(prompts, "TOOLS", {**TOOLS, "create_subtask_draft": tool})
    changed = eval_fingerprint(ENGINE, "umum", EvalConfig.MANUAL)
    assert changed.prompt_sha256 != before.prompt_sha256
    values.add(changed.value)
    assert len(values) == 5


def test_changing_how_a_brief_is_rendered_changes_the_fingerprint(monkeypatch: pytest.MonkeyPatch) -> None:
    """The model reads the rendered brief, not the snapshot: another rendering was never evaluated."""
    before = eval_fingerprint(ENGINE, "umum", EvalConfig.MANUAL)
    rendered = execution.render_task_brief
    monkeypatch.setattr(execution, "render_task_brief", lambda snapshot: rendered(snapshot) + " ")
    after = eval_fingerprint(ENGINE, "umum", EvalConfig.MANUAL)
    assert after.prompt_sha256 == before.prompt_sha256
    assert after.cases_sha256 != before.cases_sha256
    assert after.value != before.value


def test_the_two_configurations_of_a_suite_have_their_own_fingerprint() -> None:
    automation, manual = (eval_fingerprint(ENGINE, "stock_idea", config) for config in EvalConfig)
    assert automation.value != manual.value


# ---------------------------------------------------------------------- the simulator passes them all
@pytest.mark.parametrize(("suite", "config"), EVERY_SUITE_CONFIG, ids=_ids)
async def test_the_scripted_provider_passes_every_suite(suite: str, config: EvalConfig) -> None:
    """It proves the wiring (offers, validation, checks), never the quality of a model."""
    provider = ScriptedProvider()
    checks = []
    costs = []
    for case in SUITES[suite]:
        request = case_request(case, config)
        response = await provider.plan(
            PlanRequest(
                model=SCRIPTED_MODEL_ID,
                system_prompt=request.system_prompt,
                user_message=request.user_message,
                tools=request.tools,
                max_tokens=8000,
                effort="high",
                timeout_seconds=60,
                refusal_fallback=False,
                snapshot=request.snapshot,
            )
        )
        checked = check_response(request, response)
        failed = [(c.kind.value, c.key, c.detail) for c in checked.checks if not c.passed]
        assert not failed, f"{suite}/{case.key}"
        assert {c.kind for c in checked.checks} == set(CheckKind)
        checks.append(checked.checks)
        costs.append(Decimal(0))
    assert score(checks, costs).passed


def test_the_evaluation_clock_agrees_with_the_cases() -> None:
    """Cases name dates; judged by today's clock a case would go stale."""
    days = {
        case.snapshot["kopi_catalog"]["business_date"]
        for _, case in EVERY_CASE
        if isinstance(case.snapshot.get("kopi_catalog"), Mapping)
    }
    assert days == {EVAL_NOW.date().isoformat()}
    assert ORCHESTRATOR.max_tool_calls >= max(case.max_proposals or 0 for _, case in EVERY_CASE)
