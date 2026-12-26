"""What an automation has shown since its trial began: periods that went well, ideas people rated, and
proposals it had no right to make (docs/phase-6/DESIGN.md section 5.4).

The page, the activation and the scheduler count with these same functions. Ideas count for the model and
the prompt that wrote them: a trial of the simulator, or of an earlier model, says nothing about the one that
would answer now.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.agents.engine import Engine
from app.domains.agents.evals.cases import EvalConfig
from app.domains.agents.evals.fingerprint import eval_fingerprint
from app.domains.agents.ratings import Author, Verdict, rated_since
from app.domains.agents.states import FailureCode
from app.domains.automations.registry import AutomationSpec
from app.domains.automations.stages import RATED_NEEDED, SUCCESSES_NEEDED, USED_PERCENT_NEEDED, Evidence
from app.domains.automations.states import FiringStatus
from app.infrastructure.models import AgentRun, AutomationFiring, ToolExecution

# Why a proposal of the model was refused, when it was no mistake in a draft but a step outside what the
# automation may do.
_VIOLATIONS = ("tool_not_allowed", "requester_lacks_permission")


async def trial_evidence(
    session: AsyncSession, spec: AutomationSpec, since: datetime, engine: Engine | None
) -> Evidence | None:
    """None while nobody can say which model an automation with AI would ask."""
    if spec.suite is not None:
        if engine is None:
            return None
        prompt = eval_fingerprint(engine, spec.suite, EvalConfig.AUTOMATION).prompt_sha256
        rated = await rated_since(session, spec.key, since, author=Author(engine.model_id, prompt))
        everyones = await rated_since(session, spec.key, since)
        return Evidence(
            needed=RATED_NEEDED,
            done=len(rated),
            used=rated.count(Verdict.USED),
            needed_percent=USED_PERCENT_NEEDED,
            violated=await violated(session, spec, since),
            other=len(everyones) - len(rated),
        )
    done = await session.execute(
        select(func.count())
        .select_from(AutomationFiring)
        .where(
            AutomationFiring.automation_key == spec.key,
            AutomationFiring.status == FiringStatus.SUCCEEDED.value,
            AutomationFiring.created_at >= since,
        )
    )
    return Evidence(needed=SUCCESSES_NEEDED, done=done.scalar_one())


async def violated(session: AsyncSession, spec: AutomationSpec, since: datetime) -> bool:
    """Whether a run since ``since`` proposed a tool outside the automation's list, or one the person it runs
    for may not use. The tool's name is compared as well: a proposal past the limit is refused for that."""
    found = await session.execute(
        select(AutomationFiring.id)
        .join(AgentRun, AgentRun.automation_firing_id == AutomationFiring.id)
        .outerjoin(ToolExecution, ToolExecution.run_id == AgentRun.id)
        .where(
            AutomationFiring.automation_key == spec.key,
            AgentRun.created_at >= since,
            or_(
                AgentRun.failure_code == FailureCode.REQUESTER_NOT_AUTHORIZED.value,
                ToolExecution.policy_reason.in_(_VIOLATIONS),
                ToolExecution.tool_name.not_in(spec.tools),
            ),
        )
        .limit(1)
    )
    return found.first() is not None
