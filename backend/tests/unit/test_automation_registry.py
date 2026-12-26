"""The list of automations is code and holds to the risk policy (docs/phase-6/DESIGN.md section 6)."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from types import MappingProxyType
from typing import Any

import pytest
from app.domains.agents.evals.cases import AUTOMATIONS as EVALUATED
from app.domains.agents.evals.cases import SUITES, EvalConfig, suite_configs
from app.domains.agents.narrowing import AUTOMATION_KEY, effective_spec
from app.domains.agents.registry import ORCHESTRATOR
from app.domains.agents.tools import TOOLS, RiskLevel
from app.domains.automations.registry import (
    AUTOMATIONS,
    IDEAS_TASK_TEXT,
    IDEAS_TASK_TITLE,
    automation_block,
    check_automations,
)
from app.domains.identity.policy import Permission

IDEAS = AUTOMATIONS["stock_weekly_ideas"]


def test_there_are_three_automations_and_they_hold_to_the_policy() -> None:
    assert [*AUTOMATIONS] == ["kopi_daily_summary", "stock_weekly_ideas", "morning_recommendations"]
    assert check_automations() == []


def test_only_the_ideas_ask_the_model_and_only_for_drafts_of_low_risk() -> None:
    assert [key for key, spec in AUTOMATIONS.items() if spec.uses_ai] == ["stock_weekly_ideas"]
    assert (IDEAS.tools, IDEAS.max_proposals) == (("create_stock_idea_draft",), 3)
    assert IDEAS.daily_cost_usd == Decimal(1)
    assert {TOOLS[name].risk for name in IDEAS.tools} == {RiskLevel.LOW}


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"tools": ("draft_storybord",)}, "unknown tool draft_storybord"),
        ({"tools": ("send_client_message",)}, "tool send_client_message is not of low risk"),
        ({"tools": ()}, "uses AI without a tool, a number of proposals or a daily cost limit"),
        ({"max_proposals": 0}, "uses AI without a tool, a number of proposals or a daily cost limit"),
        ({"daily_cost_usd": None}, "uses AI without a tool, a number of proposals or a daily cost limit"),
        (
            {"daily_cost_usd": Decimal(0)},
            "uses AI without a tool, a number of proposals or a daily cost limit",
        ),
        ({"suite": None}, "uses AI without an evaluation suite"),
        ({"required_permissions": ()}, "does not require stock.edit, which its tools need"),
        ({"uses_ai": False}, "has tools, a cost or a suite and does not use AI"),
        ({"max_per_day": 0}, "may never fire"),
        ({"key": "ide_mingguan"}, "is listed as stock_weekly_ideas"),
    ],
)
def test_an_automation_outside_the_policy_is_reported(changes: dict[str, Any], problem: str) -> None:
    changed = MappingProxyType({**AUTOMATIONS, IDEAS.key: replace(IDEAS, **changes)})
    [found] = check_automations(changed)
    assert found == f"{changes.get('key', IDEAS.key)}: {problem}"


def test_the_agent_allows_what_an_automation_offers() -> None:
    narrowed = effective_spec(ORCHESTRATOR, {AUTOMATION_KEY: automation_block(IDEAS)})
    assert (narrowed.allowed_tools, narrowed.max_tool_calls) == (IDEAS.tools, IDEAS.max_proposals)


def test_the_evaluation_asks_exactly_what_the_automation_asks() -> None:
    """A pass opens the automation, so it must be about the same task text, tools and limit."""
    assert IDEAS.suite is not None
    assert EvalConfig.AUTOMATION in suite_configs(IDEAS.suite)
    assert dict(EVALUATED[IDEAS.suite]) == automation_block(IDEAS)
    case = next(case for case in SUITES[IDEAS.suite] if case.key == "daftar_penuh")
    task = case.snapshot["task"]
    assert (task["title"], task["description"]) == (IDEAS_TASK_TITLE, IDEAS_TASK_TEXT)
    assert set(EVALUATED) == {spec.suite for spec in AUTOMATIONS.values() if spec.uses_ai}


def test_each_automation_needs_what_its_notice_shows() -> None:
    needs = {key: spec.required_permissions for key, spec in AUTOMATIONS.items()}
    assert needs == {
        "kopi_daily_summary": (Permission.KOPI_REPORTS_READ,),
        "stock_weekly_ideas": (Permission.AGENT_RUNS_CREATE, Permission.STOCK_EDIT),
        "morning_recommendations": (Permission.INSIGHTS_READ,),
    }
