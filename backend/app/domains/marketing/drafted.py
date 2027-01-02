"""What people do with the posts and ideas an agent left on the calendar says whether its draft was of use
(``agents/ratings.py``): each is recorded in the transaction of the action itself."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select

from app.domains.agents.ratings import Verdict, rate_by_action, record_action, step_that_wrote
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.principal import Principal
from app.infrastructure.models import SocialPost, ToolExecution


async def draft_was_sent(uow: UnitOfWork, principal: Principal, post: SocialPost, now: datetime) -> None:
    """For approval: the draft was used, however much of its text was changed."""
    await _rate_draft(uow, principal, post, Verdict.USED, now)


async def idea_was_picked(uow: UnitOfWork, principal: Principal, post: SocialPost, now: datetime) -> None:
    """It became a draft: the list of ideas was used."""
    if (step := await _ideas_step(uow, post)) is not None:
        await rate_by_action(uow, principal, step, Verdict.USED, now=now)


async def post_was_discarded(uow: UnitOfWork, principal: Principal, post: SocialPost, now: datetime) -> None:
    """One idea of several says nothing yet: the list was of no use when none of it is left."""
    await _rate_draft(uow, principal, post, Verdict.NOT_USED, now)
    step = await _ideas_step(uow, post)
    if step is None:
        return
    left = await uow.session.scalar(
        select(func.count())
        .select_from(SocialPost)
        .where(
            SocialPost.id.in_([uuid.UUID(id_) for id_ in (step.output or {}).get("post_ids", [])]),
            SocialPost.discarded_at.is_(None),
        )
    )
    if not left:
        await rate_by_action(uow, principal, step, Verdict.NOT_USED, now=now)


async def _rate_draft(
    uow: UnitOfWork, principal: Principal, post: SocialPost, verdict: Verdict, now: datetime
) -> None:
    await record_action(
        uow,
        principal,
        run_id=post.created_by_run_id,
        tool_name="draft_social_post",
        output_key="post_id",
        object_id=post.id,
        verdict=verdict,
        now=now,
    )


async def _ideas_step(uow: UnitOfWork, post: SocialPost) -> ToolExecution | None:
    if post.created_by_run_id is None:
        return None
    return await step_that_wrote(
        uow.session,
        post.created_by_run_id,
        "draft_content_ideas",
        ToolExecution.output["post_ids"].contains([str(post.id)]),
    )
