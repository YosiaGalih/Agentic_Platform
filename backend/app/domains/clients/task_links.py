"""Linking a task to a client or a client project from the task page (docs/phase-4/DESIGN.md section 10).

A task is linked to at most one client, and to one of its projects or none (``client_task_links``). The link
decides what an agent run on the task may draft about; the model never names a client.

* Reading the link needs ``clients.summary.read`` in the task's unit; another unit's task is ``NotFound``.
* Linking and unlinking need ``clients.edit`` and ``tasks.update`` there (an audited 403 otherwise). A client
  link names an ``ACTIVE`` client of the task's unit (409 ``CLIENT_ARCHIVED``); a project link is
  ``ClientProjectService.link_task``: an ``OPEN`` project, and a client-only link of the same client becomes
  the project's link. The same link again changes nothing; any other link of a linked task is 409
  ``TASK_ALREADY_LINKED``: unlink it first.
* Audit: ``client.task.linked`` and ``client.task.unlinked`` with the task's id, on the client or project.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, PermissionDenied, ValidationFailed
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.clients import ClientStatus
from app.domains.clients.project_service import ClientProjectService, link_of, project_event
from app.domains.clients.units import require_permission, visible
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import Client, ClientProject, ClientTaskLink, Task

CLIENT_RESOURCE_TYPE = "client"


@dataclass(frozen=True, slots=True)
class TaskLinkView:
    task_id: uuid.UUID
    client_id: uuid.UUID | None
    client_name: str | None
    client_project_id: uuid.UUID | None
    project_code: str | None
    project_title: str | None


def _already_linked() -> Conflict:
    return Conflict("The task is already linked to another client or project.", code="TASK_ALREADY_LINKED")


class ClientTaskLinkService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock, projects: ClientProjectService) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._projects = projects

    async def get(self, uow: UnitOfWork, principal: Principal, task_id: uuid.UUID) -> TaskLinkView:
        task = await self._task(uow.session, principal, task_id, "client.task.read")
        return await self._view(uow.session, task.id)

    async def link(
        self,
        uow: UnitOfWork,
        principal: Principal,
        task_id: uuid.UUID,
        *,
        client_id: uuid.UUID | None,
        client_project_id: uuid.UUID | None,
    ) -> TaskLinkView:
        if client_id is not None and client_project_id is not None:
            raise ValidationFailed(field_errors=[FieldError(field="client_project_id", code="one_of")])
        if client_project_id is not None:
            await self._projects.link_task(uow, principal, client_project_id, task_id)
        elif client_id is not None:
            await self._link_client(uow, principal, client_id, task_id)
        else:
            raise ValidationFailed(field_errors=[FieldError(field="client_id", code="required")])
        return await self._view(uow.session, task_id)

    async def unlink(self, uow: UnitOfWork, principal: Principal, task_id: uuid.UUID) -> None:
        session = uow.session
        action = "client.task.unlink"
        task = await self._task(session, principal, task_id, action)
        link = await link_of(session, task.id)
        if link is None:
            raise NotFound()
        await self._require_editor(principal, task, action)
        removed = await session.execute(
            delete(ClientTaskLink).where(ClientTaskLink.task_id == task.id).returning(ClientTaskLink.task_id)
        )
        if removed.scalar_one_or_none() is None:  # pragma: no cover - removed by someone else meanwhile
            raise NotFound()
        metadata = {"task_id": str(task.id)}
        if link.client_project_id is not None:
            project = await session.get(ClientProject, link.client_project_id)
            if project is not None:
                uow.record(project_event(principal, project, "client.task.unlinked", metadata))
                return
        uow.record(self._client_event(principal, task, link.client_id, "client.task.unlinked", metadata))

    # ------------------------------------------------------------------ helpers
    async def _link_client(
        self, uow: UnitOfWork, principal: Principal, client_id: uuid.UUID, task_id: uuid.UUID
    ) -> None:
        session = uow.session
        action = "client.task.link"
        client = await visible(
            session,
            principal,
            Client,
            client_id,
            Permission.CLIENTS_SUMMARY_READ,
            authorizer=self._authorizer,
            action=action,
        )
        await require_permission(
            principal,
            client,
            Permission.CLIENTS_EDIT,
            resource_type=CLIENT_RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )
        task = (
            await session.execute(
                select(Task).where(Task.id == task_id, Task.business_unit_id == client.business_unit_id)
            )
        ).scalar_one_or_none()
        if task is None:
            raise NotFound()
        await self._require_editor(principal, task, action)
        if client.status != ClientStatus.ACTIVE.value:
            raise Conflict("An archived client takes no new work.", code="CLIENT_ARCHIVED")
        link = await link_of(session, task.id)
        if link is not None:
            if link.client_id == client.id and link.client_project_id is None:
                return
            raise _already_linked()
        try:
            async with session.begin_nested():
                session.add(
                    ClientTaskLink(
                        task_id=task.id,
                        business_unit_id=client.business_unit_id,
                        client_id=client.id,
                        client_project_id=None,
                        linked_by=principal.user_id,
                        linked_at=self._clock.now(),
                    )
                )
                await session.flush()
        except IntegrityError:
            raced = await link_of(session, task.id)
            if raced is not None and raced.client_id == client.id and raced.client_project_id is None:
                return
            raise _already_linked() from None
        uow.record(
            self._client_event(principal, task, client.id, "client.task.linked", {"task_id": str(task.id)})
        )

    async def _task(
        self, session: AsyncSession, principal: Principal, task_id: uuid.UUID, action: str
    ) -> Task:
        """A task of a unit where the principal reads clients; any other task is ``NotFound``."""
        readable = await self._authorizer.units_for(
            principal, Permission.CLIENTS_SUMMARY_READ, None, action=action
        )
        task = (
            await session.execute(select(Task).where(Task.id == task_id, Task.business_unit_id.in_(readable)))
        ).scalar_one_or_none()
        if task is None:
            raise NotFound()
        return task

    async def _require_editor(self, principal: Principal, task: Task, action: str) -> None:
        for permission in (Permission.CLIENTS_EDIT, Permission.TASKS_UPDATE):
            if not principal.can_in_business_unit(permission, task.business_unit_id):
                raise await self._authorizer.deny(
                    principal,
                    action=action,
                    reason="permission_denied",
                    error=PermissionDenied(),
                    permission=permission,
                    business_unit_id=task.business_unit_id,
                    resource_type="task",
                    resource_id=str(task.id),
                )

    @staticmethod
    def _client_event(
        principal: Principal, task: Task, client_id: uuid.UUID, action: str, metadata: dict[str, str]
    ) -> AuditEvent:
        return AuditEvent(
            action=action,
            resource_type=CLIENT_RESOURCE_TYPE,
            resource_id=str(client_id),
            outcome=Outcome.SUCCESS,
            actor_type=ActorType.USER,
            actor_user_id=principal.user_id,
            actor_session_id=principal.session.id,
            business_unit_id=task.business_unit_id,
            metadata=metadata,
        )

    @staticmethod
    async def _view(session: AsyncSession, task_id: uuid.UUID) -> TaskLinkView:
        link = await link_of(session, task_id)
        if link is None:
            return TaskLinkView(task_id, None, None, None, None, None)
        name = (
            await session.execute(select(Client.display_name).where(Client.id == link.client_id))
        ).scalar_one()
        project = (
            None
            if link.client_project_id is None
            else (
                await session.execute(
                    select(ClientProject.code, ClientProject.title).where(
                        ClientProject.id == link.client_project_id
                    )
                )
            ).one()
        )
        return TaskLinkView(
            task_id=task_id,
            client_id=link.client_id,
            client_name=name,
            client_project_id=link.client_project_id,
            project_code=None if project is None else project.code,
            project_title=None if project is None else project.title,
        )
