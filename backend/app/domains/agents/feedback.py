"""The buttons "used" and "not used" on the agent's drafts, and how much of each kind of draft is used
(docs/phase-6/DESIGN.md section 5.2). Ratings by action, and storage: ``ratings.py``.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, PermissionDenied, ValidationFailed
from app.domains.agents.approvals import user_names
from app.domains.agents.ratings import Rating, Reason, Source, Verdict, store
from app.domains.agents.registry import ORCHESTRATOR
from app.domains.agents.states import StepStatus
from app.domains.agents.tools import TOOLS, RiskLevel, ToolDefinition
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import AgentDraftFeedback, AgentRun, Task, ToolExecution

PERIODS = (30, 90)  # days
TASK_DRAFTS_LIMIT = 50
DRAFT_TOOLS = tuple(name for name in ORCHESTRATOR.allowed_tools if TOOLS[name].risk is RiskLevel.LOW)


@dataclass(frozen=True)
class RatingView:
    verdict: str
    reason: str | None
    note: str | None
    source: str
    decided_by_id: uuid.UUID
    decided_by_name: str
    decided_at: datetime
    version: int


@dataclass(frozen=True)
class TaskDraft:
    run_id: uuid.UUID
    step_id: uuid.UUID
    tool_name: str
    title: str | None  # as the model named it: untrusted text
    draft_id: uuid.UUID | None  # the client or Kopi draft it is, if it is one
    post_ids: list[uuid.UUID]  # the posts it left on the content calendar, if it did
    finished_at: datetime
    feedback: RatingView | None
    can_rate: bool


@dataclass(frozen=True)
class DraftUsage:
    tool_name: str
    days: int
    rated: int
    used: int
    unrated: int

    @property
    def used_percent(self) -> int | None:
        """Of the rated drafts; None while none is rated. Unrated drafts say nothing either way."""
        return (200 * self.used + self.rated) // (2 * self.rated) if self.rated else None


def drafted_posts(step: ToolExecution) -> list[uuid.UUID]:
    """The posts of the content calendar a step left there."""
    output = step.output or {}
    one, several = output.get("post_id"), output.get("post_ids")
    return [uuid.UUID(id_) for id_ in ([one] if one else several or [])]


def draft_tool(step: ToolExecution) -> ToolDefinition | None:
    """The tool of a step that wrote a draft; None for anything else: a proposal, a refusal, a failure, or a
    step with an effect people approve instead."""
    if step.status != StepStatus.SUCCEEDED.value or step.risk_level != RiskLevel.LOW.value:
        return None
    return TOOLS.get(step.tool_name)


def can_rate(principal: Principal, step: ToolExecution) -> bool:
    """Whoever may ask for this kind of draft in this unit may say whether it was used."""
    tool = draft_tool(step)
    return tool is not None and principal.can_in_business_unit(tool.permission, step.business_unit_id)


async def ratings_of(session: AsyncSession, step_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, RatingView]:
    rows = [
        *(
            await session.execute(select(AgentDraftFeedback).where(AgentDraftFeedback.step_id.in_(step_ids)))
        ).scalars()
    ]
    names = await user_names(session, {row.decided_by for row in rows})
    return {
        row.step_id: RatingView(
            verdict=row.verdict,
            reason=row.reason,
            note=row.note,
            source=row.source,
            decided_by_id=row.decided_by,
            decided_by_name=names.get(row.decided_by, "?"),
            decided_at=row.decided_at,
            version=row.version,
        )
        for row in rows
    }


def _checked(verdict: Verdict, reason: Reason | None, note: str | None) -> Rating:
    if verdict is Verdict.NOT_USED:
        if reason is None:
            raise ValidationFailed(field_errors=[FieldError(field="reason", code="required")])
        return Rating(verdict, reason, note)
    given = [name for name, value in (("reason", reason), ("note", note)) if value is not None]
    if given:
        raise ValidationFailed(
            field_errors=[FieldError(field=name, code="only_when_not_used") for name in given]
        )
    return Rating(verdict)


class FeedbackService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def rate(
        self,
        uow: UnitOfWork,
        principal: Principal,
        run_id: uuid.UUID,
        step_id: uuid.UUID,
        *,
        verdict: Verdict,
        reason: Reason | None,
        note: str | None,
        expected_version: int,
    ) -> RatingView:
        session = uow.session
        step = (
            await session.execute(
                select(ToolExecution).where(
                    ToolExecution.id == step_id,
                    ToolExecution.run_id == run_id,
                    ToolExecution.business_unit_id.in_(
                        principal.business_units_with(Permission.AGENT_RUNS_READ)
                    ),
                )
            )
        ).scalar_one_or_none()
        if step is None:
            raise NotFound()
        tool = draft_tool(step)
        if tool is None:
            raise Conflict("Only a draft the agent wrote can be rated.", code="NOT_A_DRAFT")
        if not can_rate(principal, step):
            raise await self._authorizer.deny(
                principal,
                action="agent.draft.feedback",
                reason="permission_denied",
                error=PermissionDenied(),
                permission=tool.permission,
                business_unit_id=step.business_unit_id,
                resource_type="tool_execution",
                resource_id=str(step.id),
            )
        await store(
            uow,
            principal,
            step,
            _checked(verdict, reason, note),
            source=Source.BUTTON,
            now=self._clock.now(),
            expected_version=expected_version,
        )
        return (await ratings_of(session, [step.id]))[step.id]

    async def for_task(self, uow: UnitOfWork, principal: Principal, task_id: uuid.UUID) -> list[TaskDraft]:
        """The drafts agent runs wrote for a task, newest first (at most ``TASK_DRAFTS_LIMIT``)."""
        session = uow.session
        readable = principal.business_units_with(Permission.AGENT_RUNS_READ)
        task = await session.execute(
            select(Task.id).where(Task.id == task_id, Task.business_unit_id.in_(readable))
        )
        if task.first() is None:
            raise NotFound()
        rows = await session.execute(
            select(ToolExecution)
            .join(AgentRun, AgentRun.id == ToolExecution.run_id)
            .where(
                AgentRun.task_id == task_id,
                ToolExecution.tool_name.in_(DRAFT_TOOLS),
                ToolExecution.status == StepStatus.SUCCEEDED.value,
                ToolExecution.risk_level == RiskLevel.LOW.value,
            )
            .order_by(ToolExecution.finished_at.desc(), ToolExecution.step_index.desc())
            .limit(TASK_DRAFTS_LIMIT)
        )
        steps = [*rows.scalars()]
        ratings = await ratings_of(session, [step.id for step in steps])
        return [
            TaskDraft(
                run_id=step.run_id,
                step_id=step.id,
                tool_name=step.tool_name,
                title=title if isinstance(title := step.input.get("title"), str) else None,
                draft_id=uuid.UUID(draft) if (draft := (step.output or {}).get("draft_id")) else None,
                post_ids=drafted_posts(step),
                finished_at=step.finished_at or step.created_at,
                feedback=ratings.get(step.id),
                can_rate=can_rate(principal, step),
            )
            for step in steps
        ]

    async def usage(self, uow: UnitOfWork, principal: Principal) -> list[DraftUsage]:
        """Every kind of draft over the last 30 and 90 days, in the order the agent lists its tools."""
        await self._authorizer.require_global(
            principal, Permission.AGENT_EVALS_READ, action="agent.draft_usage.read"
        )
        now = self._clock.now()
        usage = []
        for days in PERIODS:
            rows = (
                await uow.session.execute(
                    select(
                        ToolExecution.tool_name,
                        func.count().label("drafts"),
                        func.count(AgentDraftFeedback.id).label("rated"),
                        func.count().filter(AgentDraftFeedback.verdict == Verdict.USED.value).label("used"),
                    )
                    .outerjoin(AgentDraftFeedback, AgentDraftFeedback.step_id == ToolExecution.id)
                    .where(
                        ToolExecution.tool_name.in_(DRAFT_TOOLS),
                        ToolExecution.status == StepStatus.SUCCEEDED.value,
                        ToolExecution.risk_level == RiskLevel.LOW.value,
                        ToolExecution.finished_at >= now - timedelta(days=days),
                    )
                    .group_by(ToolExecution.tool_name)
                )
            ).all()
            counted = {row.tool_name: (row.drafts, row.rated, row.used) for row in rows}
            for name in DRAFT_TOOLS:
                drafts, rated, used = counted.get(name, (0, 0, 0))
                usage.append(DraftUsage(name, days, rated=rated, used=used, unrated=drafts - rated))
        return sorted(usage, key=lambda row: DRAFT_TOOLS.index(row.tool_name))
