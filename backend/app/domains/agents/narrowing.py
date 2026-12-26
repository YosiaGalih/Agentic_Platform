"""What an automated run may do (docs/phase-6/DESIGN.md section 5.4): less than the agent it runs on.

The run's frozen snapshot names its automation, with the tools and the number of proposals that automation
allows. ``effective_spec`` is the only place that applies it: ``guards.preflight`` hands the narrowed agent to
the planner (what is offered, what a proposal is checked against) and to the executor. A block that cannot be
read allows nothing.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # the registry knows the tools, whose domains rate drafts (ratings.py) by AUTOMATION_KEY
    from app.domains.agents.registry import AgentSpec

AUTOMATION_KEY = "automation"


def effective_spec(spec: AgentSpec, snapshot: Mapping[str, Any]) -> AgentSpec:
    """``spec`` for a run with this snapshot; never more tools or proposals than ``spec`` itself has."""
    if AUTOMATION_KEY not in snapshot:
        return spec
    block = snapshot[AUTOMATION_KEY]
    tools = block.get("tools") if isinstance(block, Mapping) else None
    limit = block.get("max_proposals") if isinstance(block, Mapping) else None
    readable = (
        isinstance(tools, list | tuple)
        and all(isinstance(name, str) for name in tools)
        and isinstance(limit, int)
        and not isinstance(limit, bool)
        and limit > 0
    )
    if not readable or tools is None or limit is None:
        return replace(spec, allowed_tools=(), max_tool_calls=0)
    return replace(
        spec,
        allowed_tools=tuple(name for name in spec.allowed_tools if name in tools),
        max_tool_calls=min(spec.max_tool_calls, limit),
    )
