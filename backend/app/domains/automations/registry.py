"""The automations there are (docs/phase-6/DESIGN.md sections 5.4 and 6).

The list is code: a new automation, or more of what one may do, is a code change with an ADR and the owner's
approval. The database only knows the stage of each. An automation makes drafts and notices inside the
application and nothing else, so its tools are of ``LOW`` risk; ``check_automations`` keeps the application
from starting when one is not.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import time, timedelta
from decimal import Decimal
from types import MappingProxyType
from typing import Any

from app.domains.agents.registry import ORCHESTRATOR
from app.domains.agents.tools import TOOLS, RiskLevel
from app.domains.identity.policy import Permission
from app.domains.kopi.units import KOPI_UNIT_CODE
from app.domains.stock.units import STOCK_UNIT_CODE


@dataclass(frozen=True)
class Weekly:
    weekday: int  # 0 is Monday
    opens: time  # Jakarta time
    window: timedelta


@dataclass(frozen=True)
class Daily:
    opens: time  # Jakarta time
    closes: time


@dataclass(frozen=True)
class AfterDayClose:
    window: timedelta  # since the day was closed


@dataclass(frozen=True)
class AutomationSpec:
    key: str
    name: str
    unit_code: str  # of its task, or of what it tells about; its firings and notices belong to this unit
    schedule: Weekly | Daily | AfterDayClose
    max_per_day: int
    required_permissions: tuple[Permission, ...]  # of whoever switched it on, checked at every firing
    audience: Permission | None  # who is told, besides the Owners, once it is active
    uses_ai: bool = False
    tools: tuple[str, ...] = ()
    max_proposals: int = 0
    daily_cost_usd: Decimal | None = None
    suite: str | None = None  # the evaluation that must have passed as this automation asks


# Notices and firings need a unit. What belongs to the whole business goes out through the coffee shop's; only
# Owners, who see every unit, receive it.
CARRIER_UNIT_CODE = KOPI_UNIT_CODE

AUTOMATIONS: Mapping[str, AutomationSpec] = MappingProxyType(
    {
        spec.key: spec
        for spec in (
            AutomationSpec(
                key="kopi_daily_summary",
                name="Ringkasan harian Kopi",
                unit_code=KOPI_UNIT_CODE,
                schedule=AfterDayClose(window=timedelta(days=3)),
                max_per_day=3,  # days that were forgotten and closed together are told over the next days
                required_permissions=(Permission.KOPI_REPORTS_READ,),
                audience=Permission.KOPI_REPORTS_READ,
            ),
            AutomationSpec(
                key="stock_weekly_ideas",
                name="Ide stock mingguan",
                unit_code=STOCK_UNIT_CODE,
                schedule=Weekly(weekday=0, opens=time(8), window=timedelta(hours=24)),
                max_per_day=1,
                required_permissions=(Permission.AGENT_RUNS_CREATE, Permission.STOCK_EDIT),
                audience=Permission.STOCK_EDIT,
                uses_ai=True,
                tools=("create_stock_idea_draft",),
                max_proposals=3,
                daily_cost_usd=Decimal(1),
                suite="stock_idea",
            ),
            AutomationSpec(
                key="morning_recommendations",
                name="Rekomendasi pagi",
                unit_code=CARRIER_UNIT_CODE,
                schedule=Daily(opens=time(7), closes=time(12)),
                max_per_day=1,
                required_permissions=(Permission.INSIGHTS_READ,),
                audience=None,
            ),
        )
    }
)

# What the weekly task asks, word for word; the evaluation asks the same (evals/cases/stock.py).
IDEAS_TASK_TITLE = "Ide klip stock untuk minggu ini"
IDEAS_TASK_TEXT = (
    f"Usulkan {AUTOMATIONS['stock_weekly_ideas'].max_proposals} ide klip stock baru untuk unit Stock Video. "
    "Setiap ide harus berbeda dari ide terbaru dan satu sama lain. Seseorang akan menilai setiap ide sebelum "
    "dipakai."
)


def automation_block(spec: AutomationSpec) -> dict[str, Any]:
    """What an automated run is frozen with, and narrowed to (``agents/narrowing.py``)."""
    return {"key": spec.key, "tools": list(spec.tools), "max_proposals": spec.max_proposals}


def check_automations(automations: Mapping[str, AutomationSpec] = AUTOMATIONS) -> list[str]:
    """What in the list breaks the risk policy; the API and the scheduler do not start unless it is
    nothing."""
    return [f"{spec.key}: {problem}" for key, spec in automations.items() for problem in _problems(key, spec)]


def _problems(key: str, spec: AutomationSpec) -> list[str]:
    found = []
    if key != spec.key:
        found.append(f"is listed as {key}")
    if spec.max_per_day < 1:
        found.append("may never fire")
    for name in spec.tools:
        tool = TOOLS.get(name)
        if tool is None or name not in ORCHESTRATOR.allowed_tools:
            found.append(f"unknown tool {name}")
        elif tool.risk is not RiskLevel.LOW or tool.requires_approval:
            found.append(f"tool {name} is not of low risk")
        else:
            found += [
                f"does not require {permission.value}, which its tools need"
                for permission in tool.permissions
                if permission not in spec.required_permissions
            ]
    if not spec.uses_ai:
        if spec.tools or spec.max_proposals or spec.daily_cost_usd is not None or spec.suite is not None:
            found.append("has tools, a cost or a suite and does not use AI")
        return found
    if not spec.tools or spec.max_proposals < 1 or not spec.daily_cost_usd or spec.daily_cost_usd <= 0:
        found.append("uses AI without a tool, a number of proposals or a daily cost limit")
    if spec.suite is None:
        found.append("uses AI without an evaluation suite")
    return found
