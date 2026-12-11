"""Tasks: list, read, create and edit (optimistic locking, explicit status transitions).

Isolation is enforced twice: the service filters on the units the principal is authorized for,
and PostgreSQL row-level security limits every query to the units in the transaction's RLS context.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, tuple_

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, PermissionDenied, ValidationFailed
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.agents.lifecycle import ActorRef, cancel_active_run_for_task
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
TERMINAL_STATUSES = frozenset({"COMPLETED", "CANCELLED"})
# Explicit, reviewed transitions; anything else is a 409. FAILED can be reopened, the others cannot.
TRANSITIONS: dict[str, frozenset[str]] = {
    "DRAFT": frozenset({"QUEUED", "CANCELLED"}),
    "QUEUED": frozenset({"DRAFT", "IN_PROGRESS", "CANCELLED"}),
    "ASSIGNED": frozenset({"IN_PROGRESS", "QUEUED", "CANCELLED"}),
    "IN_PROGRESS": frozenset({"WAITING_APPROVAL", "BLOCKED", "COMPLETED", "FAILED", "CANCELLED"}),
    "WAITING_APPROVAL": frozenset({"IN_PROGRESS", "BLOCKED", "CANCELLED"}),
    "BLOCKED": frozenset({"IN_PROGRESS", "CANCELLED"}),
    "FAILED": frozenset({"QUEUED"}),
    "COMPLETED": frozenset(),
    "CANCELLED": frozenset(),
}
EDITABLE_FIELDS = frozenset({"title", "description", "priority", "due_at", "status"})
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
    assigned_agent_key: str | None
    parent_task_id: uuid.UUID | None
    due_at: datetime | None
    created_at: datetime
    updated_at: datetime
    version: int


@dataclass(frozen=True)
class TaskPage:
    items: list[TaskView]
    next_cursor: str | None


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
        assigned_agent_key=task.assigned_agent_key,
        parent_task_id=task.parent_task_id,
        due_at=task.due_at,
        created_at=task.created_at,
        updated_at=task.updated_at,
        version=task.version,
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
            version=1,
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

    async def update_task(
        self,
        uow: UnitOfWork,
        principal: Principal,
        task_id: uuid.UUID,
        *,
        expected_version: int,
        changes: dict[str, Any],
    ) -> TaskView:
        """Edit fields and/or move the status. ``changes`` holds only the fields the client sent.

        The task row is locked first (lock order: task, then its run), so an edit and a run creation on
        the same task serialise. Closing a task cancels its active agent run in the same transaction.
        """
        unknown = set(changes) - EDITABLE_FIELDS
        if unknown or not changes:
            raise ValidationFailed(
                field_errors=[FieldError(field=f, code="not_editable") for f in sorted(unknown)]
                or [FieldError(field="body", code="no_changes")]
            )
        readable = principal.business_units_with(Permission.TASKS_READ)
        # NO KEY UPDATE, not UPDATE: closing the task then locks its run, and a step holding that run may be
        # inserting a subtask whose foreign key takes KEY SHARE on this row (lock order in agents.lifecycle).
        task = (
            await uow.session.execute(
                select(Task)
                .where(Task.id == task_id, Task.business_unit_id.in_(readable))
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if task is None:
            raise NotFound()
        if not principal.can_in_business_unit(Permission.TASKS_UPDATE, task.business_unit_id):
            raise await self._authorizer.deny(
                principal,
                action="task.update",
                reason="permission_denied",
                error=PermissionDenied(),
                permission=Permission.TASKS_UPDATE,
                business_unit_id=task.business_unit_id,
                resource_type="task",
                resource_id=str(task.id),
            )
        if task.version != expected_version:
            raise Conflict(
                "The task was changed by someone else. Reload and try again.", code="VERSION_CONFLICT"
            )
        if task.status in TERMINAL_STATUSES:
            raise Conflict("The task is closed.", code="TASK_CLOSED")
        if "priority" in changes and not (
            isinstance(changes["priority"], int) and 1 <= changes["priority"] <= 5
        ):
            raise ValidationFailed(field_errors=[FieldError(field="priority", code="out_of_range")])
        if "title" in changes and not changes["title"]:
            raise ValidationFailed(field_errors=[FieldError(field="title", code="required")])
        previous_status = task.status
        target = changes.get("status", task.status)
        if target != task.status and target not in TRANSITIONS.get(task.status, frozenset()):
            raise Conflict(
                f"A task cannot move from {task.status} to {target}.", code="INVALID_STATUS_TRANSITION"
            )
        changed: list[str] = []
        for name in sorted(changes):
            value = changes[name]
            if name == "due_at" and value is not None:
                value = value.astimezone(UTC)
            if getattr(task, name) != value:
                setattr(task, name, value)
                changed.append(name)
        now = self._clock.now()
        cancelled_run: uuid.UUID | None = None
        if changed:
            task.version += 1
            task.updated_at = now
            if "status" in changed and target in CLOSED_STATUSES:
                cancelled_run = await cancel_active_run_for_task(
                    uow,
                    task.id,
                    now=now,
                    actor=ActorRef(ActorType.USER, principal.user_id, principal.session.id),
                    reason=f"task_{target.lower()}",
                )
            await uow.session.flush()
            uow.record(
                AuditEvent(
                    action="task.update",
                    resource_type="task",
                    resource_id=str(task.id),
                    outcome=Outcome.SUCCESS,
                    actor_type=ActorType.USER,
                    actor_user_id=principal.user_id,
                    actor_session_id=principal.session.id,
                    business_unit_id=task.business_unit_id,
                    metadata={
                        "fields": changed,
                        "status_from": previous_status,
                        "status_to": task.status,
                        "version": task.version,
                        "cancelled_run_id": str(cancelled_run) if cancelled_run else None,
                    },
                )
            )
        requester = (
            await uow.session.execute(select(User.display_name).where(User.id == task.requested_by))
        ).scalar_one()
        return _view(task, requester)
