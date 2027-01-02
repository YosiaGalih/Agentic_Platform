"""Used / not used: rate a draft of the agent, and how much of each kind of draft is used."""

from __future__ import annotations

import uuid

from fastapi import APIRouter

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.autonomy_schemas import (
    DraftRatingIn,
    DraftUsageOut,
    DraftUsageRow,
    TaskDraftListOut,
    TaskDraftOut,
)
from app.api.v1.schemas import DraftRatingOut, UserRef
from app.domains.agents.feedback import RatingView

router = APIRouter(tags=["agent-feedback"])


def rating_out(view: RatingView) -> DraftRatingOut:
    return DraftRatingOut(
        verdict=view.verdict,
        reason=view.reason,
        note=view.note,
        source=view.source,
        decided_by=UserRef(id=view.decided_by_id, display_name=view.decided_by_name),
        decided_at=view.decided_at,
        version=view.version,
    )


@router.put("/agent-runs/{run_id}/steps/{step_id}/feedback", response_model=DraftRatingOut)
async def rate_draft(
    run_id: uuid.UUID,
    step_id: uuid.UUID,
    body: DraftRatingIn,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> DraftRatingOut:
    rating = await services.agent_feedback.rate(
        uow,
        principal,
        run_id,
        step_id,
        verdict=body.verdict,
        reason=body.reason,
        note=body.note,
        expected_version=body.expected_version,
    )
    await uow.commit()
    return rating_out(rating)


@router.get("/agent-draft-ratings", response_model=TaskDraftListOut)
async def task_drafts(
    task_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> TaskDraftListOut:
    """What the agent drafted for a task and whether it was used, newest first (at most 50)."""
    drafts = await services.agent_feedback.for_task(uow, principal, task_id)
    return TaskDraftListOut(
        items=[
            TaskDraftOut(
                run_id=draft.run_id,
                step_id=draft.step_id,
                tool_name=draft.tool_name,
                title=draft.title,
                draft_id=draft.draft_id,
                post_ids=draft.post_ids,
                finished_at=draft.finished_at,
                feedback=rating_out(draft.feedback) if draft.feedback else None,
                can_rate=draft.can_rate,
            )
            for draft in drafts
        ]
    )


@router.get("/agent-draft-usage", response_model=DraftUsageOut)
async def draft_usage(principal: PrincipalDep, services: ServicesDep, uow: UowDep) -> DraftUsageOut:
    rows = await services.agent_feedback.usage(uow, principal)
    return DraftUsageOut(
        items=[
            DraftUsageRow(
                tool_name=row.tool_name,
                days=row.days,
                rated=row.rated,
                used=row.used,
                unrated=row.unrated,
                used_percent=row.used_percent,
            )
            for row in rows
        ]
    )
