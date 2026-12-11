"""Tasks: the Phase 0 vehicle for business-unit isolation (list/get/create of draft tasks).

Isolation is enforced twice: the service filters on the units the principal is authorized for,
and PostgreSQL row-level security limits every query to the units in the transaction's RLS context.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, tuple_

from app.core.clock import Clock
from app.core.errors import FieldError, NotFound, ValidationFailed
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import Task, User

TASK_STATUSES = (
    "DRAFT",
    "QUEUED",
    "ASSIGNED",
    "IN_PROGRESS",
    "WAITING_APPROVAL",
    "BLOCKED",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
)
CLOSED_STATUSES = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
TASK_TYPES = ("GENERAL",)
MAX_PAGE_SIZE = 100


@dataclass(frozen=True)
class NewTask:
    business_unit_id: uuid.UUID
    title: str
    description: str | None
    task_type: str
    priority: int
    due_at: datetime | None


@dataclass(frozen=True)
class TaskView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    title: str
    description: str | None
    task_type: str
    status: str
    priority: int
    requested_by_id: uuid.UUID
    requested_by_name: str
    due_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class TaskPage:
    items: list[TaskView]
    next_cursor: str | None


def encode_cursor(created_at: datetime, task_id: uuid.UUID) -> str:
    raw = json.dumps({"t": created_at.astimezone(UTC).isoformat(), "i": str(task_id)}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).rstrip(b"=").decode()


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    invalid = ValidationFailed(field_errors=[FieldError(field="cursor", code="invalid_cursor")])
    if len(cursor) > 200:
        raise invalid
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        created_at = datetime.fromisoformat(data["t"])
        task_id = uuid.UUID(data["i"])
    except (ValueError, KeyError, TypeError, UnicodeEncodeError, binascii.Error) as exc:
        raise invalid from exc
    if created_at.tzinfo is None:
        raise invalid
    return created_at, task_id


def _view(task: Task, requester_name: str) -> TaskView:
    return TaskView(
        id=task.id,
        business_unit_id=task.business_unit_id,
        title=task.title,
        description=task.description,
        task_type=task.task_type,
        status=task.status,
        priority=task.priority,
        requested_by_id=task.requested_by,
        requested_by_name=requester_name,
        due_at=task.due_at,
        created_at=task.created_at,
        updated_at=task.updated_at,
    )


class TaskService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    async def list_tasks(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        status: str | None,
        limit: int,
        cursor: str | None,
    ) -> TaskPage:
        units = await self._authorizer.units_for(
            principal, Permission.TASKS_READ, business_unit_id, action="task.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        stmt = (
            select(Task, User.display_name)
            .join(User, User.id == Task.requested_by)
            .where(Task.business_unit_id.in_(units))
        )
        if status is not None:
            stmt = stmt.where(Task.status == status)
        if cursor:
            created_at, task_id = decode_cursor(cursor)
            stmt = stmt.where(tuple_(Task.created_at, Task.id) < tuple_(created_at, task_id))
        stmt = stmt.order_by(Task.created_at.desc(), Task.id.desc()).limit(limit + 1)
        rows = (await uow.session.execute(stmt)).all()
        items = [_view(task, name) for task, name in rows[:limit]]
        next_cursor = (
            encode_cursor(items[-1].created_at, items[-1].id) if len(rows) > limit and items else None
        )
        return TaskPage(items=items, next_cursor=next_cursor)

    async def get_task(self, uow: UnitOfWork, principal: Principal, task_id: uuid.UUID) -> TaskView:
        units = principal.business_units_with(Permission.TASKS_READ)
        if not units:
            await self._authorizer.units_for(principal, Permission.TASKS_READ, None, action="task.get")
        row = (
            await uow.session.execute(
                select(Task, User.display_name)
                .join(User, User.id == Task.requested_by)
                .where(Task.id == task_id, Task.business_unit_id.in_(units))
            )
        ).one_or_none()
        if row is None:
            # Out-of-scope and non-existent look identical (no existence oracle across units).
            raise NotFound()
        return _view(*row)

    async def create_task(self, uow: UnitOfWork, principal: Principal, new: NewTask) -> TaskView:
        await self._authorizer.units_for(
            principal, Permission.TASKS_CREATE, new.business_unit_id, action="task.create"
        )
        if new.task_type not in TASK_TYPES:
            raise ValidationFailed(field_errors=[FieldError(field="task_type", code="unsupported")])
        if not 1 <= new.priority <= 5:
            raise ValidationFailed(field_errors=[FieldError(field="priority", code="out_of_range")])
        now = self._clock.now()
        task = Task(
            id=uuid.uuid4(),
            business_unit_id=new.business_unit_id,
            title=new.title,
            description=new.description,
            task_type=new.task_type,
            status="DRAFT",
            priority=new.priority,
            requested_by=principal.user_id,
            assigned_agent_key=None,
            parent_task_id=None,
            due_at=new.due_at.astimezone(UTC) if new.due_at else None,
            created_at=now,
            updated_at=now,
        )
        uow.session.add(task)
        await uow.session.flush()
        uow.record(
            AuditEvent(
                action="task.create",
                resource_type="task",
                resource_id=str(task.id),
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                business_unit_id=task.business_unit_id,
                metadata={"task_type": task.task_type, "priority": task.priority, "status": task.status},
            )
        )
        return _view(task, principal.display_name)
