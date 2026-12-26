"""Evaluations of the agent: what they contain and cost, start (Owner, step-up, ``Idempotency-Key``), results
and cancel."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Response

from app.api.deps import ServicesDep, UowDep, require_global, require_privileged
from app.api.v1.autonomy_schemas import (
    EngineOut,
    EvalDetailOut,
    EvalLatestOut,
    EvalPageOut,
    EvalResultOut,
    EvalRunOut,
    EvalScoreOut,
    EvalStart,
    EvalSuiteOut,
    EvalSuitesOut,
)
from app.api.v1.schemas import UserRef
from app.domains.agents.engine import Engine
from app.domains.agents.evals.service import EvalView
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal

router = APIRouter(prefix="/agent-evals", tags=["agent-evals"])

ReaderDep = Annotated[Principal, Depends(require_global(Permission.AGENT_EVALS_READ))]
RunnerDep = Annotated[Principal, Depends(require_global(Permission.AGENT_EVALS_RUN))]
StarterDep = Annotated[Principal, Depends(require_privileged(Permission.AGENT_EVALS_RUN))]


def _engine(engine: Engine) -> EngineOut:
    return EngineOut(
        provider=engine.provider, model_id=engine.model_id, effort=engine.effort, simulated=engine.simulated
    )


def _run(view: EvalView) -> EvalRunOut:
    return EvalRunOut(
        id=view.id,
        status=view.status,
        provider=view.engine.provider,
        model_id=view.engine.model_id,
        effort=view.engine.effort,
        simulated=view.engine.simulated,
        max_cost_usd=view.max_cost_usd,
        cost_usd=view.cost_usd,
        estimated_cost_usd=view.estimated_cost_usd,
        planned_calls=view.planned_calls,
        finished_calls=view.finished_calls,
        failure_code=view.failure_code,
        started_by=UserRef(id=view.started_by_id, display_name=view.started_by_name),
        cancelled_by=(
            UserRef(id=view.cancelled_by_id, display_name=view.cancelled_by_name or "?")
            if view.cancelled_by_id
            else None
        ),
        created_at=view.created_at,
        finished_at=view.finished_at,
        scores=[EvalScoreOut(**vars(score)) for score in view.scores],
        can_cancel=view.can_cancel,
    )


@router.get("/suites", response_model=EvalSuitesOut)
async def eval_suites(principal: ReaderDep, services: ServicesDep, uow: UowDep) -> EvalSuitesOut:
    view = await services.agent_evals.suites(uow, principal)
    return EvalSuitesOut(
        engine=_engine(view.engine) if view.engine else None,
        daily_budget_usd=view.daily_budget_usd,
        spent_today_usd=view.spent_today_usd,
        remaining_today_usd=view.remaining_today_usd,
        items=[
            EvalSuiteOut(
                suite=item.suite,
                configs=item.configs,
                cases=item.cases,
                calls=item.calls,
                estimated_cost_usd=item.estimated_cost_usd,
                largest_call_usd=item.largest_call_usd,
                latest=[
                    EvalLatestOut(
                        **vars(latest.score),
                        eval_id=latest.eval_id,
                        finished_at=latest.finished_at,
                        simulated=latest.simulated,
                    )
                    for latest in item.latest
                ],
            )
            for item in view.items
        ],
    )


@router.post("", status_code=202, response_model=EvalRunOut)
async def start_eval(
    body: EvalStart,
    response: Response,
    principal: StarterDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)],
) -> EvalRunOut:
    started = await services.agent_evals.start(
        uow,
        principal,
        suites=body.suites,
        max_cost_usd=body.max_cost_usd,
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    if started.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return _run(started.run)


@router.get("", response_model=EvalPageOut)
async def list_evals(
    principal: ReaderDep,
    services: ServicesDep,
    uow: UowDep,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> EvalPageOut:
    page = await services.agent_evals.list(uow, principal, limit=limit, cursor=cursor)
    return EvalPageOut(items=[_run(view) for view in page.items], next_cursor=page.next_cursor)


@router.get("/{eval_id}", response_model=EvalDetailOut)
async def get_eval(
    eval_id: uuid.UUID, principal: ReaderDep, services: ServicesDep, uow: UowDep
) -> EvalDetailOut:
    detail = await services.agent_evals.get(uow, principal, eval_id)
    return EvalDetailOut(
        run=_run(detail.run), results=[EvalResultOut(**vars(result)) for result in detail.results]
    )


@router.post("/{eval_id}/cancel", response_model=EvalRunOut)
async def cancel_eval(
    eval_id: uuid.UUID, principal: RunnerDep, services: ServicesDep, uow: UowDep
) -> EvalRunOut:
    view = await services.agent_evals.cancel(uow, principal, eval_id)
    await uow.commit()
    return _run(view)
