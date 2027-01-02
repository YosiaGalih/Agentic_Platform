"""Checks the worker repeats before every model call and every tool execution (fail closed): the kill
switch, the agent's enabled flag, the automation behind the run, if any, the run deadline and the requester's
*current* permissions."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.agents.narrowing import effective_spec
from app.domains.agents.registry import AGENTS, AgentSpec
from app.domains.agents.states import FailureCode
from app.domains.automations.stages import Stage
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Actor, effective_grants
from app.domains.identity.sessions import active_business_unit_ids, load_grants
from app.infrastructure.models import (
    AgentControl,
    AgentDefinition,
    AgentRun,
    Automation,
    AutomationFiring,
    User,
)


async def current_actor(session: AsyncSession, user_id: uuid.UUID, *, mfa: bool) -> Actor | None:
    """Someone's permissions now. MFA-only roles count only with ``mfa``. None when the user no longer exists
    or is not ACTIVE."""
    # Only the status: the worker's database role cannot read e-mail addresses or identity subjects.
    status = (await session.execute(select(User.status).where(User.id == user_id))).scalar_one_or_none()
    if status != "ACTIVE":
        return None
    grants = effective_grants(await load_grants(session, user_id), mfa_authenticated=mfa)
    return Actor(user_id, grants, await active_business_unit_ids(session))


async def requester_actor(session: AsyncSession, run: AgentRun) -> Actor | None:
    """The requester's permissions now (not at request time), with the MFA of the session that requested the
    run."""
    return await current_actor(session, run.requested_by, mfa=run.requester_mfa)


async def all_paused(session: AsyncSession) -> bool:
    """The kill switch of everything that asks a model."""
    return (
        await session.execute(select(AgentControl.all_runs_paused).where(AgentControl.id == 1))
    ).scalar_one()


async def switched_off(session: AsyncSession, agent_key: str) -> FailureCode | None:
    """Why this agent may not call the model now: the kill switch, its own switch, or a registry that is not
    the one this code was synchronised with."""
    if await all_paused(session):
        return FailureCode.AGENTS_PAUSED
    spec = AGENTS.get(agent_key)
    definition = (  # these two columns: the scheduler may read no more
        await session.execute(
            select(AgentDefinition.is_enabled, AgentDefinition.version).where(
                AgentDefinition.key == agent_key
            )
        )
    ).one_or_none()
    if spec is None or definition is None or not definition.is_enabled or definition.version != spec.version:
        return FailureCode.AGENT_DISABLED
    return None


async def _still_live(session: AsyncSession, firing_id: uuid.UUID) -> bool:
    stage = await session.execute(
        select(Automation.stage)
        .join(AutomationFiring, AutomationFiring.automation_key == Automation.key)
        .where(AutomationFiring.id == firing_id)
    )
    return Stage(stage.scalar_one_or_none() or Stage.OFF).live


async def preflight(
    session: AsyncSession, run: AgentRun, now: datetime
) -> tuple[FailureCode | None, AgentSpec | None, Actor | None]:
    off = await switched_off(session, run.agent_key)
    if off is not None:
        return off, None, None
    spec = AGENTS[run.agent_key]
    spec = effective_spec(spec, run.input_snapshot)  # an automated run does less than its agent
    if run.automation_firing_id is not None and not await _still_live(session, run.automation_firing_id):
        return FailureCode.AUTOMATION_STOPPED, spec, None
    if run.deadline_at is not None and now >= run.deadline_at:
        return FailureCode.DEADLINE_EXCEEDED, spec, None
    actor = await requester_actor(session, run)
    if actor is None or not actor.can_in_business_unit(Permission.AGENT_RUNS_CREATE, run.business_unit_id):
        return FailureCode.REQUESTER_NOT_AUTHORIZED, spec, None
    return None, spec, actor
