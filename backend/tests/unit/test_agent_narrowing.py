"""An automated run offers and accepts less than an ordinary one: only its automation's tools and proposals
(docs/phase-6/DESIGN.md section 5.4), in one place for the prompt, the policy check and the executor."""

from __future__ import annotations

from typing import Any

import pytest
from app.domains.agents.narrowing import effective_spec
from app.domains.agents.registry import ORCHESTRATOR

WEEKLY = {"key": "stock_weekly_ideas", "tools": ["create_stock_idea_draft"], "max_proposals": 3}


def test_an_automated_run_offers_only_its_tools_and_three_proposals() -> None:
    narrowed = effective_spec(ORCHESTRATOR, {"automation": WEEKLY})
    assert (narrowed.allowed_tools, narrowed.max_tool_calls) == (("create_stock_idea_draft",), 3)
    assert (narrowed.version, narrowed.prompt_version) == (ORCHESTRATOR.version, ORCHESTRATOR.prompt_version)


def test_an_ordinary_run_is_not_narrowed() -> None:
    assert effective_spec(ORCHESTRATOR, {}) is ORCHESTRATOR


def test_narrowing_never_adds_a_tool_the_agent_lacks_nor_a_proposal() -> None:
    block = {"key": "x", "tools": ["delete_everything", "create_stock_idea_draft"], "max_proposals": 99}
    narrowed = effective_spec(ORCHESTRATOR, {"automation": block})
    assert narrowed.allowed_tools == ("create_stock_idea_draft",)
    assert narrowed.max_tool_calls == ORCHESTRATOR.max_tool_calls


@pytest.mark.parametrize(
    "block",
    [
        None,
        "stock_weekly_ideas",
        {},
        {**WEEKLY, "tools": "create_stock_idea_draft"},
        {**WEEKLY, "tools": [["create_stock_idea_draft"]]},
        {**WEEKLY, "max_proposals": None},
        {**WEEKLY, "max_proposals": "3"},
        {**WEEKLY, "max_proposals": True},
        {**WEEKLY, "max_proposals": 0},
        {**WEEKLY, "max_proposals": -1},
    ],
)
def test_an_unreadable_automation_block_offers_nothing(block: Any) -> None:
    narrowed = effective_spec(ORCHESTRATOR, {"automation": block})
    assert (narrowed.allowed_tools, narrowed.max_tool_calls) == ((), 0)
