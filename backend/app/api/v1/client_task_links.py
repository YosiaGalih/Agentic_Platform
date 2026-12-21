"""Linking a task to a client or a client project (docs/phase-4/DESIGN.md section 10).

A run drafts for a client only when its task is linked: the link is the one record the agent snapshot reads to
know which client (and project) the task is about. Linking needs ``clients.edit`` and ``tasks.update`` in the
task's unit; a task links to one client, upgraded to one of that client's projects, and is unlinked before it
can be linked elsewhere."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.schemas import RequestModel
from app.domains.clients.task_links import TaskLinkView

router = APIRouter(prefix="/client-task-links", tags=["clients"])


class TaskLinkIn(RequestModel):
    client_id: uuid.UUID | None = Field(default=None, description="Link the task to this client.")
    client_project_id: uuid.UUID | None = Field(
        default=None, description="Or to this client project (its client is linked too). Not both."
    )


class TaskLinkOut(BaseModel):
    task_id: uuid.UUID
    client_id: uuid.UUID | None
    client_name: str | None
    client_project_id: uuid.UUID | None
    project_code: str | None
    project_title: str | None


def _out(view: TaskLinkView) -> TaskLinkOut:
    return TaskLinkOut(
        task_id=view.task_id,
        client_id=view.client_id,
        client_name=view.client_name,
        client_project_id=view.client_project_id,
        project_code=view.project_code,
        project_title=view.project_title,
    )


@router.get("/{task_id}", response_model=TaskLinkOut)
async def get_task_link(
    task_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> TaskLinkOut:
    """The task's link; every field but ``task_id`` is null when the task is not linked."""
    return _out(await services.client_task_links.get(uow, principal, task_id))


@router.put("/{task_id}", response_model=TaskLinkOut)
async def put_task_link(
    task_id: uuid.UUID, body: TaskLinkIn, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> TaskLinkOut:
    """The same link again changes nothing; another link is 409 ``TASK_ALREADY_LINKED``."""
    view = await services.client_task_links.link(
        uow, principal, task_id, client_id=body.client_id, client_project_id=body.client_project_id
    )
    await uow.commit()
    return _out(view)


@router.delete("/{task_id}", status_code=204, response_class=Response)
async def delete_task_link(
    task_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> Response:
    await services.client_task_links.unlink(uow, principal, task_id)
    await uow.commit()
    return Response(status_code=204)
