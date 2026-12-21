"""The client project board and project page (docs/phase-4/DESIGN.md sections 5.5, 5.6, 9 and 13).

Reading needs ``clients.summary.read`` in the project's unit: client display name, title, videos, due dates,
stages and revision usage. Contacts need ``clients.read``; money (contract total, outstanding) needs
``clients.invoices.read``; linked tasks need ``tasks.read``. Every stage is derived (``stages.py``) from the
money state and the studio status of each linked video, never stored.

Changes need an ``OPEN`` project (409 ``PROJECT_NOT_OPEN``; unlinking a task excepted):
* a video title: ``clients.edit`` or ``creative.edit``;
* milestones, closing the project and task links: ``clients.edit`` (links also ``tasks.update``).
Closing is refused 409 ``PROJECT_NOT_FINISHED`` until every video is approved (``DISETUJUI``/``TERKIRIM``)
and everything is paid (``all_paid``). Audit: ``client.milestone.changed``, ``client.project.completed``,
``client.task.linked``, ``client.task.unlinked`` (ids and the kind of change only, never titles).
"""

from __future__ import annotations

import builtins
import uuid
from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Row, delete, exists, func, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, NotFound, PermissionDenied
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.assets.views import user_names
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.money import MoneyState, money_states
from app.domains.clients.numbering import jakarta_today
from app.domains.clients.projects import PROJECT_RESOURCE_TYPE, ProjectLifecycle
from app.domains.clients.stages import ProjectStage, VideoStage, project_stage, video_stage
from app.domains.clients.text import clean_line
from app.domains.clients.units import require_permission, visible
from app.domains.clients.videos import RevisionUsage, revision_usages
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import (
    Client,
    ClientProject,
    ClientProjectMilestone,
    ClientProjectVideo,
    ClientTaskLink,
    CreativeProject,
    DeliveryLink,
    Task,
)

MAX_PAGE_SIZE = 100
MAX_MILESTONES = 50
TITLE_MAX = 120
_FINISHED = frozenset({VideoStage.DISETUJUI, VideoStage.TERKIRIM})


@dataclass(frozen=True, slots=True)
class StudioRef:
    id: uuid.UUID
    status: str


@dataclass(frozen=True, slots=True)
class VideoView:
    id: uuid.UUID
    sequence: int
    code: str
    title: str
    stage: VideoStage
    studio: StudioRef | None
    revisions: RevisionUsage
    version: int


@dataclass(frozen=True, slots=True)
class MilestoneView:
    id: uuid.UUID
    title: str
    due_on: date
    done_at: datetime | None
    overdue: bool
    version: int


@dataclass(frozen=True, slots=True)
class ClientContact:
    """``contact_name``, ``phone`` and ``email`` are ``None`` without ``clients.read``."""

    id: uuid.UUID
    display_name: str
    contact_name: str | None
    phone: str | None
    email: str | None


@dataclass(frozen=True, slots=True)
class TaskRef:
    id: uuid.UUID
    title: str
    status: str


@dataclass(frozen=True, slots=True)
class ProjectView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    code: str
    title: str
    client: ClientContact
    delivery_due: date
    overdue: bool
    lifecycle: str
    stage: ProjectStage
    dp_paid: bool
    all_paid: bool
    contract_total: Decimal | None  # None without clients.invoices.read
    outstanding: Decimal | None
    videos: list[VideoView]
    video_stages: dict[str, int]
    milestones: list[MilestoneView]
    milestones_overdue: int
    tasks: list[TaskRef]
    completed_at: datetime | None
    completed_by: uuid.UUID | None
    completed_by_name: str | None
    cancelled_at: datetime | None
    created_at: datetime
    updated_at: datetime
    version: int


@dataclass(frozen=True, slots=True)
class ProjectPage:
    items: list[ProjectView]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class MilestoneChange:
    title: str | None = None
    due_on: date | None = None
    done: bool | None = None


def _project_not_open() -> Conflict:
    return Conflict("The client project is no longer open.", code="PROJECT_NOT_OPEN")


def _task_already_linked() -> Conflict:
    return Conflict("The task is linked to another client project.", code="TASK_ALREADY_LINKED")


def _version_conflict(what: str) -> Conflict:
    return Conflict(f"The {what} was changed by someone else. Reload and try again.", code="VERSION_CONFLICT")


def project_event(
    principal: Principal, project: ClientProject, action: str, metadata: dict[str, Any]
) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type=PROJECT_RESOURCE_TYPE,
        resource_id=str(project.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=project.business_unit_id,
        metadata=metadata,
    )


class ClientProjectService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock) -> None:
        self._authorizer = authorizer
        self._clock = clock

    # ------------------------------------------------------------------ reading
    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        client_id: uuid.UUID | None,
        lifecycle: ProjectLifecycle | None,
        limit: int,
        cursor: str | None,
    ) -> ProjectPage:
        """Newest first (``created_at``, then id); the board groups the cards by ``stage``."""
        units = await self._authorizer.units_for(
            principal, Permission.CLIENTS_SUMMARY_READ, business_unit_id, action="client.project.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(ClientProject).where(ClientProject.business_unit_id.in_(units))
        if client_id is not None:
            statement = statement.where(ClientProject.client_id == client_id)
        if lifecycle is not None:
            statement = statement.where(ClientProject.lifecycle == lifecycle.value)
        if cursor:
            created_at, project_id = decode_cursor(cursor)
            statement = statement.where(
                tuple_(ClientProject.created_at, ClientProject.id) < tuple_(created_at, project_id)
            )
        statement = statement.order_by(ClientProject.created_at.desc(), ClientProject.id.desc())
        projects = builtins.list((await uow.session.execute(statement.limit(limit + 1))).scalars())
        page = projects[:limit]
        next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if len(projects) > limit else None
        return ProjectPage(items=await self._views(uow.session, principal, page), next_cursor=next_cursor)

    async def get(self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID) -> ProjectView:
        project = await self._visible(uow.session, principal, project_id, "client.project.get")
        return await self.view(uow.session, principal, project)

    # ------------------------------------------------------------------ videos
    async def rename_video(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        video_id: uuid.UUID,
        *,
        title: str,
        expected_version: int,
    ) -> ProjectView:
        session = uow.session
        action = "client.video.rename"
        project = await self._visible(session, principal, project_id, action, for_update=True)
        if not (
            principal.can_in_business_unit(Permission.CLIENTS_EDIT, project.business_unit_id)
            or principal.can_in_business_unit(Permission.CREATIVE_EDIT, project.business_unit_id)
        ):
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="permission_denied",
                error=PermissionDenied(),
                permission=Permission.CLIENTS_EDIT,
                business_unit_id=project.business_unit_id,
                resource_type=PROJECT_RESOURCE_TYPE,
                resource_id=str(project.id),
            )
        clean = clean_line(title, field="title", max_length=TITLE_MAX)
        self._require_open(project)
        video = (
            await session.execute(
                select(ClientProjectVideo)
                .where(ClientProjectVideo.id == video_id, ClientProjectVideo.client_project_id == project.id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if video is None:
            raise NotFound()
        if video.version != expected_version:
            raise _version_conflict("video")
        if video.title != clean:
            video.title = clean
            video.version += 1
            video.updated_at = self._clock.now()
            await session.flush()
        return await self.view(session, principal, project)

    # ------------------------------------------------------------------ milestones
    async def add_milestone(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID, *, title: str, due_on: date
    ) -> ProjectView:
        session = uow.session
        project = await self._editable(session, principal, project_id, "client.milestone.add")
        clean = clean_line(title, field="title", max_length=TITLE_MAX)
        self._require_open(project)
        count = (
            await session.execute(
                select(func.count())
                .select_from(ClientProjectMilestone)
                .where(ClientProjectMilestone.client_project_id == project.id)
            )
        ).scalar_one()
        if count >= MAX_MILESTONES:
            raise Conflict(
                f"A client project holds at most {MAX_MILESTONES} milestones.", code="TOO_MANY_MILESTONES"
            )
        now = self._clock.now()
        milestone = ClientProjectMilestone(
            id=uuid.uuid4(),
            business_unit_id=project.business_unit_id,
            client_project_id=project.id,
            title=clean,
            due_on=due_on,
            done_at=None,
            created_by=principal.user_id,
            created_at=now,
            updated_at=now,
            version=1,
        )
        session.add(milestone)
        await session.flush()
        uow.record(
            project_event(
                principal,
                project,
                "client.milestone.changed",
                {"milestone_id": str(milestone.id), "change": "ADDED"},
            )
        )
        return await self.view(session, principal, project)

    async def update_milestone(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        milestone_id: uuid.UUID,
        change: MilestoneChange,
        *,
        expected_version: int,
    ) -> ProjectView:
        session = uow.session
        project = await self._editable(session, principal, project_id, "client.milestone.update")
        clean = (
            None if change.title is None else clean_line(change.title, field="title", max_length=TITLE_MAX)
        )
        self._require_open(project)
        milestone = (
            await session.execute(
                select(ClientProjectMilestone)
                .where(
                    ClientProjectMilestone.id == milestone_id,
                    ClientProjectMilestone.client_project_id == project.id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if milestone is None:
            raise NotFound()
        if milestone.version != expected_version:
            raise _version_conflict("milestone")
        now = self._clock.now()
        fields: list[str] = []
        if clean is not None and clean != milestone.title:
            milestone.title = clean
            fields.append("title")
        if change.due_on is not None and change.due_on != milestone.due_on:
            milestone.due_on = change.due_on
            fields.append("due_on")
        if change.done is not None and change.done != (milestone.done_at is not None):
            milestone.done_at = now if change.done else None
            fields.append("done")
        if fields:
            milestone.version += 1
            milestone.updated_at = now
            await session.flush()
            uow.record(
                project_event(
                    principal,
                    project,
                    "client.milestone.changed",
                    {"milestone_id": str(milestone.id), "change": "UPDATED", "fields": fields},
                )
            )
        return await self.view(session, principal, project)

    # ------------------------------------------------------------------ closing
    async def complete(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID, *, expected_version: int
    ) -> ProjectView:
        session = uow.session
        project = await self._editable(session, principal, project_id, "client.project.complete")
        self._require_open(project)
        if project.version != expected_version:
            raise _version_conflict("client project")
        view = await self.view(session, principal, project)
        if not view.all_paid or not view.videos or any(video.stage not in _FINISHED for video in view.videos):
            raise Conflict(
                "Every video must be approved and every invoice paid before the project is closed.",
                code="PROJECT_NOT_FINISHED",
            )
        now = self._clock.now()
        project.lifecycle = ProjectLifecycle.COMPLETED.value
        project.completed_by = principal.user_id
        project.completed_at = now
        project.updated_at = now
        project.version += 1
        await session.flush()
        uow.record(project_event(principal, project, "client.project.completed", {}))
        return await self.view(session, principal, project)

    # ------------------------------------------------------------------ task links
    async def link_task(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID, task_id: uuid.UUID
    ) -> ProjectView:
        session = uow.session
        action = "client.task.link"
        project = await self._editable(session, principal, project_id, action)
        self._require_open(project)
        task = await self._task(session, principal, project, task_id, action)
        # The API role may not UPDATE links, so no row lock here: the primary key on task_id settles a race
        # between two projects (the project row itself is locked, so links to one project come one at a time).
        link = await _link_of(session, task.id)
        if link is not None and link.client_project_id == project.id:
            return await self.view(session, principal, project)
        if link is not None and not (link.client_id == project.client_id and link.client_project_id is None):
            raise _task_already_linked()
        if link is not None:  # linked to this project's client only: it now names the project too
            await session.execute(
                delete(ClientTaskLink).where(
                    ClientTaskLink.task_id == task.id, ClientTaskLink.client_project_id.is_(None)
                )
            )
        try:
            async with session.begin_nested():
                session.add(
                    ClientTaskLink(
                        task_id=task.id,
                        business_unit_id=project.business_unit_id,
                        client_id=project.client_id,
                        client_project_id=project.id,
                        linked_by=principal.user_id,
                        linked_at=self._clock.now(),
                    )
                )
                await session.flush()
        except IntegrityError:
            raced = await _link_of(session, task.id)
            if raced is not None and raced.client_project_id == project.id:
                return await self.view(session, principal, project)
            raise _task_already_linked() from None
        uow.record(project_event(principal, project, "client.task.linked", {"task_id": str(task.id)}))
        return await self.view(session, principal, project)

    async def unlink_task(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID, task_id: uuid.UUID
    ) -> ProjectView:
        session = uow.session
        action = "client.task.unlink"
        project = await self._editable(session, principal, project_id, action)
        task = await self._task(session, principal, project, task_id, action)
        removed = await session.execute(
            delete(ClientTaskLink)
            .where(ClientTaskLink.task_id == task.id, ClientTaskLink.client_project_id == project.id)
            .returning(ClientTaskLink.task_id)
        )
        if removed.scalar_one_or_none() is None:
            raise NotFound()
        uow.record(project_event(principal, project, "client.task.unlinked", {"task_id": str(task.id)}))
        return await self.view(session, principal, project)

    # ------------------------------------------------------------------ helpers
    async def _visible(
        self,
        session: AsyncSession,
        principal: Principal,
        project_id: uuid.UUID,
        action: str,
        *,
        for_update: bool = False,
    ) -> ClientProject:
        return await visible(
            session,
            principal,
            ClientProject,
            project_id,
            Permission.CLIENTS_SUMMARY_READ,
            authorizer=self._authorizer,
            action=action,
            for_update=for_update,
        )

    async def _editable(
        self, session: AsyncSession, principal: Principal, project_id: uuid.UUID, action: str
    ) -> ClientProject:
        project = await self._visible(session, principal, project_id, action, for_update=True)
        await require_permission(
            principal,
            project,
            Permission.CLIENTS_EDIT,
            resource_type=PROJECT_RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )
        return project

    async def _task(
        self,
        session: AsyncSession,
        principal: Principal,
        project: ClientProject,
        task_id: uuid.UUID,
        action: str,
    ) -> Task:
        """A task of the project's unit (another unit's task is ``NotFound``) the principal may update."""
        task = (
            await session.execute(
                select(Task).where(Task.id == task_id, Task.business_unit_id == project.business_unit_id)
            )
        ).scalar_one_or_none()
        if task is None:
            raise NotFound()
        if not principal.can_in_business_unit(Permission.TASKS_UPDATE, project.business_unit_id):
            raise await self._authorizer.deny(
                principal,
                action=action,
                reason="permission_denied",
                error=PermissionDenied(),
                permission=Permission.TASKS_UPDATE,
                business_unit_id=project.business_unit_id,
                resource_type=PROJECT_RESOURCE_TYPE,
                resource_id=str(project.id),
            )
        return task

    @staticmethod
    def _require_open(project: ClientProject) -> None:
        if project.lifecycle != ProjectLifecycle.OPEN.value:
            raise _project_not_open()

    async def view(self, session: AsyncSession, principal: Principal, project: ClientProject) -> ProjectView:
        """The project page of a project the caller has already read under ``clients.summary.read``."""
        return (await self._views(session, principal, [project], with_tasks=True))[0]

    async def _views(
        self,
        session: AsyncSession,
        principal: Principal,
        projects: Sequence[ClientProject],
        *,
        with_tasks: bool = False,
    ) -> builtins.list[ProjectView]:
        if not projects:
            return []
        ids = [project.id for project in projects]
        money = await money_states(session, ids)
        videos = await _videos(session, ids)
        usages = await revision_usages(session, [row.video.id for rows in videos.values() for row in rows])
        milestones = await _milestones(session, ids)
        clients = await _clients(session, {project.client_id for project in projects})
        tasks = await _tasks(session, ids) if with_tasks else {}
        names = await user_names(session, {p.completed_by for p in projects if p.completed_by is not None})
        today = jakarta_today(self._clock)
        views: list[ProjectView] = []
        for project in projects:
            unit = project.business_unit_id
            state = money.get(project.id, MoneyState(dp_paid=False, all_paid=False, outstanding=Decimal(0)))
            video_views = [
                VideoView(
                    id=row.video.id,
                    sequence=row.video.sequence,
                    code=row.video.code,
                    title=row.video.title,
                    stage=video_stage(
                        dp_paid=state.dp_paid,
                        linked=row.video.creative_project_id is not None,
                        studio_status=row.studio_status,
                        redeemed=row.redeemed,
                    ),
                    studio=(
                        None
                        if row.video.creative_project_id is None or row.studio_status is None
                        else StudioRef(id=row.video.creative_project_id, status=row.studio_status)
                    ),
                    revisions=usages.get(row.video.id, RevisionUsage(allowance=0, used=0, internal=0)),
                    version=row.video.version,
                )
                for row in videos.get(project.id, [])
            ]
            is_open = project.lifecycle == ProjectLifecycle.OPEN.value
            milestone_views = [
                MilestoneView(
                    id=m.id,
                    title=m.title,
                    due_on=m.due_on,
                    done_at=m.done_at,
                    overdue=is_open and m.done_at is None and m.due_on < today,
                    version=m.version,
                )
                for m in milestones.get(project.id, [])
            ]
            client = clients[project.client_id]
            contacts = principal.can_in_business_unit(Permission.CLIENTS_READ, unit)
            money_visible = principal.can_in_business_unit(Permission.CLIENTS_INVOICES_READ, unit)
            show_tasks = principal.can_in_business_unit(Permission.TASKS_READ, unit)
            views.append(
                ProjectView(
                    id=project.id,
                    business_unit_id=unit,
                    code=project.code,
                    title=project.title,
                    client=ClientContact(
                        id=client.id,
                        display_name=client.display_name,
                        contact_name=client.contact_name if contacts else None,
                        phone=client.phone if contacts else None,
                        email=client.email if contacts else None,
                    ),
                    delivery_due=project.delivery_due,
                    overdue=is_open and project.delivery_due < today,
                    lifecycle=project.lifecycle,
                    stage=project_stage(
                        lifecycle=project.lifecycle,
                        dp_paid=state.dp_paid,
                        all_paid=state.all_paid,
                        videos=[video.stage for video in video_views],
                    ),
                    dp_paid=state.dp_paid,
                    all_paid=state.all_paid,
                    contract_total=project.contract_total if money_visible else None,
                    outstanding=state.outstanding if money_visible else None,
                    videos=video_views,
                    video_stages=dict(Counter(video.stage.value for video in video_views)),
                    milestones=milestone_views,
                    milestones_overdue=sum(1 for m in milestone_views if m.overdue),
                    tasks=tasks.get(project.id, []) if show_tasks else [],
                    completed_at=project.completed_at,
                    completed_by=project.completed_by,
                    completed_by_name=None
                    if project.completed_by is None
                    else names.get(project.completed_by),
                    cancelled_at=project.cancelled_at,
                    created_at=project.created_at,
                    updated_at=project.updated_at,
                    version=project.version,
                )
            )
        return views


@dataclass(frozen=True, slots=True)
class _VideoRow:
    video: ClientProjectVideo
    studio_status: str | None
    redeemed: bool


async def _videos(
    session: AsyncSession, project_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[_VideoRow]]:
    """Each project's videos in order, with the status of the linked studio project and whether a delivery
    link of its approved version was redeemed."""
    redeemed = exists().where(
        DeliveryLink.project_id == CreativeProject.id,
        DeliveryLink.version_id == CreativeProject.approved_version_id,
        DeliveryLink.download_count > 0,
    )
    rows = await session.execute(
        select(ClientProjectVideo, CreativeProject.status, redeemed)
        .outerjoin(CreativeProject, CreativeProject.id == ClientProjectVideo.creative_project_id)
        .where(ClientProjectVideo.client_project_id.in_(project_ids))
        .order_by(ClientProjectVideo.client_project_id, ClientProjectVideo.sequence)
    )
    result: dict[uuid.UUID, list[_VideoRow]] = {}
    for video, status, was_redeemed in rows:
        result.setdefault(video.client_project_id, []).append(
            _VideoRow(video=video, studio_status=status, redeemed=bool(was_redeemed))
        )
    return result


async def _link_of(session: AsyncSession, task_id: uuid.UUID) -> Row[uuid.UUID, uuid.UUID | None] | None:
    """The client and project a task is linked to, read as columns (never a stale ORM object)."""
    return (
        await session.execute(
            select(ClientTaskLink.client_id, ClientTaskLink.client_project_id).where(
                ClientTaskLink.task_id == task_id
            )
        )
    ).one_or_none()


async def _milestones(
    session: AsyncSession, project_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[ClientProjectMilestone]]:
    rows = await session.execute(
        select(ClientProjectMilestone)
        .where(ClientProjectMilestone.client_project_id.in_(project_ids))
        .order_by(ClientProjectMilestone.due_on, ClientProjectMilestone.created_at, ClientProjectMilestone.id)
    )
    result: dict[uuid.UUID, list[ClientProjectMilestone]] = {}
    for milestone in rows.scalars():
        result.setdefault(milestone.client_project_id, []).append(milestone)
    return result


async def _clients(session: AsyncSession, client_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Client]:
    rows = await session.execute(select(Client).where(Client.id.in_(client_ids)))
    return {client.id: client for client in rows.scalars()}


async def _tasks(session: AsyncSession, project_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, list[TaskRef]]:
    rows = await session.execute(
        select(ClientTaskLink.client_project_id, Task.id, Task.title, Task.status)
        .join(Task, Task.id == ClientTaskLink.task_id)
        .where(ClientTaskLink.client_project_id.in_(project_ids))
        .order_by(ClientTaskLink.linked_at, Task.id)
    )
    result: dict[uuid.UUID, list[TaskRef]] = {}
    for project_id, task_id, title, status in rows:
        if project_id is not None:
            result.setdefault(project_id, []).append(TaskRef(id=task_id, title=title, status=status))
    return result
