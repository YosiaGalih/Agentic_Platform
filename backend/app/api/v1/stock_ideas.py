"""Stock ideas: the backlog of a Stock Video unit (docs/phase-3/DESIGN.md sections 5.1 and 11)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.schemas import UserRef
from app.api.v1.stock_schemas import (
    IdeaStatusName,
    StockIdeaCreate,
    StockIdeaMove,
    StockIdeaOut,
    StockIdeaPageOut,
    StockIdeaUpdate,
)
from app.domains.stock.ideas import IdeaIn, IdeaStatus, IdeaView

router = APIRouter(prefix="/stock/ideas", tags=["stock"])


def idea_out(idea: IdeaView) -> StockIdeaOut:
    return StockIdeaOut(
        id=idea.id,
        business_unit_id=idea.business_unit_id,
        title=idea.title,
        concept=idea.concept,
        shot_notes=idea.shot_notes,
        keywords_seed=list(idea.keywords_seed),
        target_platforms=list(idea.target_platforms),
        priority=idea.priority,
        status=idea.status,
        source=idea.source,
        rationale=idea.rationale,
        task_id=idea.task_id,
        created_by=(
            None
            if idea.created_by_id is None
            else UserRef(id=idea.created_by_id, display_name=idea.created_by_name or "")
        ),
        created_by_run_id=idea.created_by_run_id,
        created_at=idea.created_at,
        updated_at=idea.updated_at,
        version=idea.version,
    )


@router.get("", response_model=StockIdeaPageOut)
async def list_ideas(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    status: IdeaStatusName | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> StockIdeaPageOut:
    page = await services.stock_ideas.list(
        uow, principal, business_unit_id=business_unit_id, status=status, limit=limit, cursor=cursor
    )
    return StockIdeaPageOut(items=[idea_out(idea) for idea in page.items], next_cursor=page.next_cursor)


@router.post("", status_code=201, response_model=StockIdeaOut)
async def create_idea(
    body: StockIdeaCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> StockIdeaOut:
    """A person's idea starts ACCEPTED."""
    idea = await services.stock_ideas.create(
        uow,
        principal,
        IdeaIn(
            business_unit_id=body.business_unit_id,
            title=body.title,
            concept=body.concept,
            shot_notes=body.shot_notes,
            keywords_seed=body.keywords_seed,
            target_platforms=body.target_platforms,
            priority=body.priority,
            task_id=body.task_id,
        ),
    )
    await uow.commit()
    return idea_out(idea)


@router.get("/{idea_id}", response_model=StockIdeaOut)
async def get_idea(
    idea_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> StockIdeaOut:
    return idea_out(await services.stock_ideas.get(uow, principal, idea_id))


@router.patch("/{idea_id}", response_model=StockIdeaOut)
async def update_idea(
    idea_id: uuid.UUID, body: StockIdeaUpdate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> StockIdeaOut:
    """Edit a PROPOSED or ACCEPTED idea (409 ``IDEA_NOT_EDITABLE`` otherwise)."""
    fields = body.model_fields_set - {"expected_version"}
    idea = await services.stock_ideas.update(
        uow,
        principal,
        idea_id,
        expected_version=body.expected_version,
        changes={name: getattr(body, name) for name in fields},
    )
    await uow.commit()
    return idea_out(idea)


async def _move(
    target: IdeaStatus,
    idea_id: uuid.UUID,
    body: StockIdeaMove,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> StockIdeaOut:
    idea = await services.stock_ideas.transition(
        uow, principal, idea_id, target, expected_version=body.expected_version
    )
    await uow.commit()
    return idea_out(idea)


@router.post("/{idea_id}/accept", response_model=StockIdeaOut)
async def accept_idea(
    idea_id: uuid.UUID, body: StockIdeaMove, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> StockIdeaOut:
    """PROPOSED -> ACCEPTED (409 ``INVALID_IDEA_TRANSITION`` from any other status)."""
    return await _move(IdeaStatus.ACCEPTED, idea_id, body, principal, services, uow)


@router.post("/{idea_id}/discard", response_model=StockIdeaOut)
async def discard_idea(
    idea_id: uuid.UUID, body: StockIdeaMove, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> StockIdeaOut:
    """PROPOSED, ACCEPTED or IN_PRODUCTION -> DISCARDED."""
    return await _move(IdeaStatus.DISCARDED, idea_id, body, principal, services, uow)


@router.post("/{idea_id}/done", response_model=StockIdeaOut)
async def finish_idea(
    idea_id: uuid.UUID, body: StockIdeaMove, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> StockIdeaOut:
    """IN_PRODUCTION -> DONE."""
    return await _move(IdeaStatus.DONE, idea_id, body, principal, services, uow)
