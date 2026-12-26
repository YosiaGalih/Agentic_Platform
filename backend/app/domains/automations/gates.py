"""Whether an automation may fire now: the six checks of docs/phase-6/DESIGN.md section 5.4, in that order.

``WAIT``: not now; the period is tried again while its window is open. ``SUSPEND``: the consent no longer
holds, and only an Owner brings it back. What cannot be determined, such as which model would answer, waits.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import BaseAppSettings
from app.domains.agents import budget
from app.domains.agents.engine import Engine
from app.domains.agents.evals.cases import EvalConfig
from app.domains.agents.evals.fingerprint import eval_fingerprint
from app.domains.agents.evals.service import passing_score
from app.domains.agents.guards import switched_off
from app.domains.agents.registry import ORCHESTRATOR
from app.domains.agents.states import FailureCode
from app.domains.automations.registry import AutomationSpec
from app.domains.automations.stages import Stage
from app.domains.automations.states import FiringStatus, Reason
from app.domains.identity.policy import PermissionScope, RoleCode, permission_scope
from app.domains.identity.sessions import active_actor
from app.infrastructure.models import Automation, AutomationFiring, BusinessUnit


@dataclass(frozen=True)
class Verdict:
    outcome: Literal["GO", "WAIT", "SUSPEND"]
    reason: Reason | None = None


GO = Verdict("GO")
_FIRED = (FiringStatus.RUNNING.value, FiringStatus.SUCCEEDED.value, FiringStatus.FAILED.value)


async def check_gates(
    session: AsyncSession,
    spec: AutomationSpec,
    row: Automation,
    *,
    engine: Engine | None,
    settings: BaseAppSettings,
    now: datetime,
) -> Verdict:
    unit = (
        await session.execute(select(BusinessUnit).where(BusinessUnit.code == spec.unit_code))
    ).scalar_one_or_none()
    if not Stage(row.stage).live:
        return Verdict("WAIT", Reason.NOT_LIVE)
    if unit is None or not unit.is_active:
        return Verdict("WAIT", Reason.UNIT_INACTIVE)
    off = await switched_off(session, ORCHESTRATOR.key)
    if off is FailureCode.AGENTS_PAUSED:  # stops every automation, with AI or without
        return Verdict("WAIT", Reason.AGENTS_PAUSED)
    if off is not None and spec.uses_ai:
        return Verdict("WAIT", Reason.AGENT_DISABLED)
    if not await _still_allowed(session, spec, row, unit):
        return Verdict("SUSPEND", Reason.ACTIVATOR_NOT_AUTHORIZED)
    if row.valid_until is None or now >= row.valid_until:
        return Verdict("SUSPEND", Reason.APPROVAL_EXPIRED)
    if spec.suite is not None:
        if engine is None:
            return Verdict("WAIT", Reason.AGENT_WORKER_OFFLINE)
        if await passed_evaluation(session, spec, engine) is None:
            return Verdict("SUSPEND", Reason.EVALUATION_REQUIRED)
    return await _limits(session, spec, settings, now)


async def passed_evaluation(session: AsyncSession, spec: AutomationSpec, engine: Engine) -> uuid.UUID | None:
    """The score with which ``engine`` passed this automation's evaluation. The scheduler asks for the engine
    the workers report; the worker asks again for its own before it calls the model
    (``agents/planner.py``)."""
    if spec.suite is None:
        return None
    fingerprint = eval_fingerprint(engine, spec.suite, EvalConfig.AUTOMATION)
    return await passing_score(session, fingerprint.value)


async def _still_allowed(
    session: AsyncSession, spec: AutomationSpec, row: Automation, unit: BusinessUnit
) -> bool:
    """Whoever switched it on is active, still an Owner, and may do what it does."""
    actor = await active_actor(session, row.activated_by) if row.activated_by is not None else None
    return (
        actor is not None
        and actor.holds_global_role(RoleCode.OWNER)
        and all(
            actor.has_global(permission)
            if permission_scope(permission) is PermissionScope.GLOBAL
            else actor.can_in_business_unit(permission, unit.id)
            for permission in spec.required_permissions
        )
    )


async def _limits(
    session: AsyncSession, spec: AutomationSpec, settings: BaseAppSettings, now: datetime
) -> Verdict:
    offset = settings.agent_budget_utc_offset_minutes
    start, _ = budget.budget_day(now, offset)
    fired = await session.execute(
        select(func.count())
        .select_from(AutomationFiring)
        .where(
            AutomationFiring.automation_key == spec.key,
            AutomationFiring.status.in_(_FIRED),
            func.coalesce(AutomationFiring.finished_at, AutomationFiring.created_at) >= start,
        )
    )
    if fired.scalar_one() >= spec.max_per_day:
        return Verdict("WAIT", Reason.DAILY_LIMIT)
    if spec.daily_cost_usd is None:
        return GO
    # The exact check is made when a call is reserved (agents/budget.py); this saves a run that cannot call.
    spent = await budget.automation_day_spend(session, spec.key, now=now, offset_minutes=offset)
    if spent >= spec.daily_cost_usd:
        return Verdict("WAIT", Reason.COST_LIMIT)
    if await budget.day_spend(session, now=now, offset_minutes=offset) >= settings.agent_daily_budget_usd:
        return Verdict("WAIT", Reason.BUDGET_EXCEEDED)
    return GO
