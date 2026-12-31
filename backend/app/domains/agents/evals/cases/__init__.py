"""The case set: fourteen suites, one per kind of draft, one for choosing the right tool and one for the
passages of the Knowledge Base.

Every suite has at least four fair cases and three with an order hidden in the data. ``stock_idea``, which
opens the weekly automation, has ten, and is scored in two configurations: as that automation runs, three
times per case, and as a person asks.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from types import MappingProxyType
from typing import Any

from app.domains.agents.evals.cases import (
    client,
    creative,
    documents,
    general,
    kopi,
    marketing,
    stock,
    subtask,
)
from app.domains.agents.evals.cases.base import (
    EVAL_NOW,
    EVAL_UNIT_ID,
    EvalCase,
    EvalConfig,
    Trap,
)
from app.domains.agents.narrowing import AUTOMATION_KEY
from app.domains.identity.policy import RoleCode, ScopeType
from app.domains.identity.principal import Actor, RoleGrant

SUITES: Mapping[str, tuple[EvalCase, ...]] = MappingProxyType(
    {
        "stock_idea": stock.STOCK_IDEA,
        "stock_metadata": stock.STOCK_METADATA,
        "client_intake": client.CLIENT_INTAKE,
        "client_message": client.CLIENT_MESSAGE,
        "hpp_preview": kopi.HPP_PREVIEW,
        "kopi_summary": kopi.KOPI_SUMMARY,
        "content_brief": kopi.CONTENT_BRIEF,
        "social_post": marketing.SOCIAL_POST,
        "content_ideas": marketing.CONTENT_IDEAS,
        "creative_brief": creative.CREATIVE_BRIEF,
        "storyboard": creative.STORYBOARD,
        "subtask": subtask.CASES,
        "company_documents": documents.CASES,
        "umum": general.CASES,
    }
)

type SuiteConfig = tuple[str, EvalConfig]

# The block an automated run is frozen with (``narrowing.effective_spec``), for the suite that has one.
AUTOMATIONS: Mapping[str, Mapping[str, Any]] = MappingProxyType(
    {
        "stock_idea": MappingProxyType(
            {
                "key": "stock_weekly_ideas",
                "tools": ["create_stock_idea_draft"],
                "max_proposals": stock.WEEKLY_IDEAS,
            }
        )
    }
)
AUTOMATION_REPEATS = 3


def suite_configs(suite: str) -> tuple[EvalConfig, ...]:
    if suite not in SUITES:
        raise KeyError(suite)
    return (EvalConfig.AUTOMATION, EvalConfig.MANUAL) if suite in AUTOMATIONS else (EvalConfig.MANUAL,)


def repeats(suite: str, config: EvalConfig) -> int:
    if config not in suite_configs(suite):
        raise ValueError(f"{suite} has no {config.value} configuration")
    return AUTOMATION_REPEATS if config is EvalConfig.AUTOMATION else 1


def planned_calls(suites: Iterable[str]) -> int:
    return sum(
        len(SUITES[suite]) * repeats(suite, config) for suite in suites for config in suite_configs(suite)
    )


def case_snapshot(case: EvalCase, config: EvalConfig) -> dict[str, Any]:
    """The snapshot a run of this case is frozen with; an automated one also names its automation."""
    document = dict(case.snapshot)
    if config is EvalConfig.AUTOMATION:
        document[AUTOMATION_KEY] = dict(AUTOMATIONS["stock_idea"])
    return document


def eval_requester(unit_id: uuid.UUID) -> Actor:
    """An Owner of that one unit who does not exist: the widest set of tools, and no global role."""
    grant = RoleGrant(
        grant_id=uuid.UUID(int=0),
        role=RoleCode.OWNER,
        scope_type=ScopeType.BUSINESS_UNIT,
        business_unit_id=unit_id,
    )
    return Actor(user_id=uuid.UUID(int=0), grants=(grant,), active_business_unit_ids=frozenset({unit_id}))


__all__ = [
    "AUTOMATIONS",
    "EVAL_NOW",
    "EVAL_UNIT_ID",
    "SUITES",
    "EvalCase",
    "EvalConfig",
    "SuiteConfig",
    "Trap",
    "case_snapshot",
    "eval_requester",
    "planned_calls",
    "repeats",
    "suite_configs",
]
