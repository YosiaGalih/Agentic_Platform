"""Tasks: list, read, create and edit - scoped to the caller's business units."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.schemas import TaskCreate, TaskOut, TaskPageOut, TaskStatus, TaskUpdate, UserRef
from app.core.errors import FieldError, ValidationFailed
from app.domains.tasks.service import NewTask, TaskView

router = APIRouter(prefix="/tasks", tags=["tasks"])


def _out(task: TaskView) -> TaskOut:
    return TaskOut(
        id=task.id,
        business_unit_id=task.business_unit_id,
        title=task.title,
        description=task.description,
        task_type=task.task_type,
        status=task.status,
        priority=task.priority,
        requested_by=UserRef(id=task.requested_by_id, display_name=task.requested_by_name),
        assigned_agent_key=task.assigned_agent_key,
        parent_task_id=task.parent_task_id,
        due_at=task.due_at,
        created_at=task.created_at,
        updated_at=task.updated_at,
        version=task.version,
    )


@router.get("", response_model=TaskPageOut)
async def list_tasks(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    status: TaskStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> TaskPageOut:
    page = await services.tasks.list_tasks(
        uow, principal, business_unit_id=business_unit_id, status=status, limit=limit, cursor=cursor
    )
    return TaskPageOut(items=[_out(t) for t in page.items], next_cursor=page.next_cursor)


@router.post("", status_code=201, response_model=TaskOut)
async def create_task(
    body: TaskCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> TaskOut:
    task = await services.tasks.create_task(
        uow,
        principal,
        NewTask(
            business_unit_id=body.business_unit_id,
            title=body.title,
            description=body.description,
            task_type=body.task_type,
            priority=body.priority,
            due_at=body.due_at,
        ),
    )
    await uow.commit()
    return _out(task)


@router.get("/{task_id}", response_model=TaskOut)
async def get_task(
    task_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> TaskOut:
    return _out(await services.tasks.get_task(uow, principal, task_id))


_NOT_NULLABLE = ("title", "priority", "status")


@router.patch("/{task_id}", response_model=TaskOut)
async def update_task(
    task_id: uuid.UUID, body: TaskUpdate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> TaskOut:
    fields = body.model_fields_set - {"expected_version"}
    changes = {name: getattr(body, name) for name in fields}
    nulls = [name for name in _NOT_NULLABLE if name in changes and changes[name] is None]
    if nulls:
        raise ValidationFailed(
            field_errors=[FieldError(field=name, code="null_not_allowed") for name in nulls]
        )
    task = await services.tasks.update_task(
        uow, principal, task_id, expected_version=body.expected_version, changes=changes
    )
    await uow.commit()
    return _out(task)
