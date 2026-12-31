"""Whether people used the agent's drafts: the last word on each, from a button or from what they did with it
(docs/phase-6/DESIGN.md section 5.2).

This module only stores and reads ratings, so that the domains whose actions rate a draft can call it; who may
press the button is in ``feedback.py``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from sqlalchemy import ColumnElement, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict
from app.domains.agents.states import StepStatus
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.principal import Principal
from app.infrastructure.models import AgentDraftFeedback, AgentRun, AutomationFiring, ToolExecution


class Verdict(StrEnum):
    USED = "USED"
    NOT_USED = "NOT_USED"


class Reason(StrEnum):
    INACCURATE = "INACCURATE"
    STYLE = "STYLE"
    DUPLICATE = "DUPLICATE"
    NOT_NEEDED = "NOT_NEEDED"
    OTHER = "OTHER"


class Source(StrEnum):
    BUTTON = "BUTTON"
    ACTION = "ACTION"


@dataclass(frozen=True)
class Rating:
    verdict: Verdict
    reason: Reason | None = None  # why it was not used; set exactly then
    note: str | None = None


async def store(
    uow: UnitOfWork,
    principal: Principal,
    step: ToolExecution,
    rating: Rating,
    *,
    source: Source,
    now: datetime,
    expected_version: int | None = None,
) -> None:
    """Write the last word on a draft, with its audit event. ``expected_version``: what the person saw (0: not
    rated yet); an action has seen none, and overrules whatever was said before."""
    session = uow.session
    values = {
        "verdict": rating.verdict.value,
        "reason": rating.reason.value if rating.reason else None,
        "note": rating.note,
        "source": source.value,
        "decided_by": principal.user_id,
        "decided_at": now,
    }
    existing = await _locked(session, step.id)
    if existing is None and not expected_version:
        # Two people may be first at the same time: the one who comes second finds the other's row.
        inserted = await session.execute(
            insert(AgentDraftFeedback)
            .values(
                id=uuid.uuid4(),
                business_unit_id=step.business_unit_id,
                step_id=step.id,
                version=1,
                **values,
            )
            .on_conflict_do_nothing(index_elements=[AgentDraftFeedback.step_id])
            .returning(AgentDraftFeedback.id)
        )
        if inserted.first() is not None:
            _record(uow, principal, step, rating, source, previous=None, version=1)
            return
        existing = await _locked(session, step.id)
    if expected_version is not None and (existing is None or existing.version != expected_version):
        raise Conflict(
            "The rating was changed by someone else. Reload and try again.", code="VERSION_CONFLICT"
        )
    if existing is None:  # an action, and the row it met is gone: ratings are never removed
        raise RuntimeError("a rating disappeared")
    previous = existing.verdict
    if source is Source.ACTION and previous == rating.verdict.value:
        return  # it says the same; what a person gave as the reason is worth more
    for column, value in values.items():
        setattr(existing, column, value)
    existing.version += 1
    await session.flush()
    _record(uow, principal, step, rating, source, previous=previous, version=existing.version)


async def _locked(session: AsyncSession, step_id: uuid.UUID) -> AgentDraftFeedback | None:
    return (
        await session.execute(
            select(AgentDraftFeedback)
            .where(AgentDraftFeedback.step_id == step_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


def _record(
    uow: UnitOfWork,
    principal: Principal,
    step: ToolExecution,
    rating: Rating,
    source: Source,
    *,
    previous: str | None,
    version: int,
) -> None:
    uow.record(
        AuditEvent(
            action="agent.draft.feedback",
            resource_type="tool_execution",
            resource_id=str(step.id),
            outcome=Outcome.SUCCESS,
            actor_type=ActorType.USER,
            actor_user_id=principal.user_id,
            actor_session_id=principal.session.id,
            business_unit_id=step.business_unit_id,
            run_id=step.run_id,
            metadata={  # that there is a note shows in the rating itself
                "tool": step.tool_name,
                "verdict": rating.verdict.value,
                "reason": rating.reason.value if rating.reason else None,
                "source": source.value,
                "previous_verdict": previous,
                "version": version,
            },
        )
    )


async def record_action(
    uow: UnitOfWork,
    principal: Principal,
    *,
    run_id: uuid.UUID | None,
    tool_name: str,
    output_key: str,
    object_id: uuid.UUID,
    verdict: Verdict,
    now: datetime,
) -> None:
    """Rate the draft that ``object_id`` is, because of what the person just did with it, in the transaction
    of that action. Nothing happens for a record no agent drafted (no ``run_id``, or no step wrote it)."""
    if run_id is None:
        return
    step = await step_that_wrote(
        uow.session, run_id, tool_name, ToolExecution.output[output_key].astext == str(object_id)
    )
    if step is not None:
        await rate_by_action(uow, principal, step, verdict, now=now)


async def step_that_wrote(
    session: AsyncSession, run_id: uuid.UUID, tool_name: str, output: ColumnElement[bool]
) -> ToolExecution | None:
    """The step of a run whose output matches ``output``."""
    step: ToolExecution | None = await session.scalar(
        select(ToolExecution).where(
            ToolExecution.run_id == run_id,
            ToolExecution.tool_name == tool_name,
            ToolExecution.status == StepStatus.SUCCEEDED.value,
            output,
        )
    )
    return step


async def rate_by_action(
    uow: UnitOfWork, principal: Principal, step: ToolExecution, verdict: Verdict, *, now: datetime
) -> None:
    reason = Reason.NOT_NEEDED if verdict is Verdict.NOT_USED else None
    await store(uow, principal, step, Rating(verdict, reason), source=Source.ACTION, now=now)


@dataclass(frozen=True)
class Author:
    """Who wrote a draft: the model that answered, and the prompt with its tools it answered."""

    model_id: str
    prompt_sha256: str


async def rated_since(
    session: AsyncSession,
    automation_key: str,
    since: datetime,
    limit: int | None = None,
    *,
    author: Author | None = None,
) -> list[Verdict]:
    """What people said about the newest drafts of an automation, newest draft first; only drafts of runs
    created since ``since`` (and by ``author``), and only the rated ones."""
    query = (
        select(AgentDraftFeedback.verdict)
        .join(ToolExecution, ToolExecution.id == AgentDraftFeedback.step_id)
        .join(AgentRun, AgentRun.id == ToolExecution.run_id)
        .join(AutomationFiring, AutomationFiring.id == AgentRun.automation_firing_id)
        .where(AutomationFiring.automation_key == automation_key, AgentRun.created_at >= since)
        .order_by(ToolExecution.finished_at.desc(), ToolExecution.step_index.desc())
        .limit(limit)
    )
    if author is not None:
        query = query.where(
            AgentRun.model_id == author.model_id, AgentRun.prompt_sha256 == author.prompt_sha256
        )
    return [Verdict(verdict) for verdict in (await session.execute(query)).scalars()]
