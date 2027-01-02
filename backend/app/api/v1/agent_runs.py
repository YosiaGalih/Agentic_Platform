"""Agent runs: start one for a task (``Idempotency-Key`` required), list, inspect, cancel."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Query, Response

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.agent_feedback import rating_out
from app.api.v1.approvals import approval_out
from app.api.v1.schemas import (
    AgentRunCancel,
    AgentRunCreate,
    AgentRunDetailOut,
    AgentRunOut,
    AgentRunPageOut,
    ModelUsageOut,
    RunDocumentOut,
    RunEventOut,
    RunStatusName,
    StepOut,
    UserRef,
)
from app.domains.agents.runs import NewRun, RunView
from app.domains.agents.states import RunMode

router = APIRouter(prefix="/agent-runs", tags=["agent-runs"])


def run_out(run: RunView) -> AgentRunOut:
    return AgentRunOut(
        id=run.id,
        business_unit_id=run.business_unit_id,
        task_id=run.task_id,
        task_title=run.task_title,
        agent_key=run.agent_key,
        agent_version=run.agent_version,
        mode=run.mode,
        status=run.status,
        requested_by=UserRef(id=run.requested_by_id, display_name=run.requested_by_name),
        model_alias=run.model_alias,
        model_id=run.model_id,
        prompt_version=run.prompt_version,
        plan_summary=run.plan_summary,
        result_summary=run.result_summary,
        failure_code=run.failure_code,
        model_calls=run.model_calls,
        tool_call_count=run.tool_call_count,
        input_tokens=run.input_tokens,
        output_tokens=run.output_tokens,
        cost_usd=run.cost_usd,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        updated_at=run.updated_at,
        can_cancel=run.can_cancel,
    )


@router.post("", status_code=202, response_model=AgentRunOut)
async def create_run(
    body: AgentRunCreate,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)],
) -> AgentRunOut:
    created = await services.agent_runs.create(
        uow,
        principal,
        NewRun(
            task_id=body.task_id,
            mode=RunMode(body.mode),
            agent_key=body.agent_key,
            idempotency_key=idempotency_key,
        ),
    )
    await uow.commit()
    if created.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return run_out(created.run)


@router.get("", response_model=AgentRunPageOut)
async def list_runs(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    task_id: uuid.UUID | None = None,
    status: RunStatusName | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> AgentRunPageOut:
    page = await services.agent_runs.list(
        uow,
        principal,
        business_unit_id=business_unit_id,
        task_id=task_id,
        status=status,
        limit=limit,
        cursor=cursor,
    )
    return AgentRunPageOut(items=[run_out(r) for r in page.items], next_cursor=page.next_cursor)


@router.get("/{run_id}", response_model=AgentRunDetailOut)
async def get_run(
    run_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> AgentRunDetailOut:
    detail = await services.agent_runs.get(uow, principal, run_id)
    return AgentRunDetailOut(
        run=run_out(detail.run),
        steps=[
            StepOut(**(vars(s) | {"feedback": rating_out(s.feedback) if s.feedback else None}))
            for s in detail.steps
        ],
        approvals=[approval_out(a) for a in detail.approvals],
        events=[RunEventOut(**vars(e)) for e in detail.events],
        usage=[ModelUsageOut(**vars(u)) for u in detail.usage],
        documents=[RunDocumentOut(**vars(d)) for d in detail.documents],
    )


@router.post("/{run_id}/cancel", response_model=AgentRunOut)
async def cancel_run(
    run_id: uuid.UUID, body: AgentRunCancel, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> AgentRunOut:
    view = await services.agent_runs.cancel(uow, principal, run_id, reason=body.reason)
    await uow.commit()
    return run_out(view)
