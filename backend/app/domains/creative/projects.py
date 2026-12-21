"""Creative projects (docs/phase-2/DESIGN.md sections 5.2 and 5.5): create, list, read and rename them, and
choose the assets each one may use.

* Reading needs ``creative.read`` in the project's unit; another unit's project and a missing one are the same
  "not found" (no oracle across units). Changing anything finds the project that way, then checks the action's
  own permission in its unit; a denial is a 403, audited in its own transaction.
* Every change locks the project row first, ``FOR NO KEY UPDATE`` (rows that reference the project only take
  ``KEY SHARE``), so the changes of one project (selection, brief versions, status) happen one at a time.
* A project names at most one task, of its own unit, and a task has at most one project: an agent run on the
  task finds its project from the task, never from the model (Task 10).
* Selection: READY assets of the project's unit (with a clean current version), not archived, not render
  outputs, and client material only in the project it was uploaded for. Usage rights do not block selection;
  only delivery checks them (section 5.5). At most ``MAX_SELECTED_ASSETS``. Selecting changes the project's
  ``updated_at`` but not its ``version``, the optimistic lock of title edits. Not audited (section 14 lists
  the creative events): every render records the asset versions it used.
* An approved or delivered project's content (selection, briefs) is frozen until it is reopened; its title is
  not content.
* Reopening (section 5.2) needs ``creative.approve`` and a reason, and only an approved or delivered project
  is reopened: it goes back to ``EDITING`` for the next revision round, still naming the version approved
  before, whose delivery links keep working until another version is approved (Task 14). Each reopening is
  kept with its reason (``project_reopenings``); ``creative.read`` lists them, newest first.
* Audit metadata names fields, statuses and identifiers, never text (titles, descriptions and reasons are
  user text).
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, FieldError, NotFound, PermissionDenied, ValidationFailed
from app.core.pagination import decode_cursor, encode_cursor
from app.core.text import TextRejected, clean_multi_line, clean_single_line
from app.domains.assets.library import AssetLibrary
from app.domains.assets.views import AssetView, user_names
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.gates import check_revision
from app.domains.creative.status import (
    CONTENT_LOCKED,
    ProjectStatus,
    next_revision_round,
    parse_status,
    require_transition,
)
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import (
    Asset,
    AssetVersion,
    CreativeProject,
    ProjectAsset,
    ProjectReopening,
    Task,
)

MAX_PAGE_SIZE = 100
MAX_SELECTED_ASSETS = 50
TITLE_MAX_LENGTH = 200
DESCRIPTION_MAX_LENGTH = 4000
REOPEN_REASON_MAX_LENGTH = 500
EDITABLE_FIELDS = frozenset({"title", "description"})


@dataclass(frozen=True)
class NewProject:
    business_unit_id: uuid.UUID
    title: str
    description: str | None = None
    task_id: uuid.UUID | None = None


@dataclass(frozen=True)
class ProjectView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    title: str
    description: str | None
    status: str
    task_id: uuid.UUID | None
    revision_round: int
    approved_brief_id: uuid.UUID | None
    approved_version_id: uuid.UUID | None
    output_asset_id: uuid.UUID | None
    created_by_id: uuid.UUID
    created_by_name: str
    created_at: datetime
    updated_at: datetime
    version: int


@dataclass(frozen=True)
class ProjectPage:
    items: list[ProjectView]
    next_cursor: str | None


@dataclass(frozen=True)
class SelectedAsset:
    asset: AssetView
    added_by_id: uuid.UUID
    added_by_name: str
    added_at: datetime


@dataclass(frozen=True)
class Selection:
    entry: SelectedAsset
    created: bool  # False: the asset was already selected and nothing changed


@dataclass(frozen=True)
class ReopeningView:
    id: uuid.UUID
    project_id: uuid.UUID
    from_status: str
    approved_version_id: uuid.UUID
    approved_version_number: int
    revision_round: int  # the round the reopening started
    reason: str
    reopened_by_id: uuid.UUID
    reopened_by_name: str
    created_at: datetime


@dataclass(frozen=True)
class ReopeningPage:
    items: list[ReopeningView]
    next_cursor: str | None


@dataclass(frozen=True)
class Reopened:
    project: ProjectView
    reopening: ReopeningView


# ---------------------------------------------------------------------- shared with briefs (and storyboards)
async def visible_project(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    *,
    authorizer: Authorizer,
    action: str,
    for_update: bool = False,
) -> CreativeProject:
    """The project when the principal may read creative work in its unit. Without ``creative.read`` anywhere
    the request is a ``PERMISSION_DENIED`` audited as ``action`` (the same answer for every id); otherwise a
    missing project and another unit's project are the same ``NotFound``."""
    readable = await authorizer.units_for(principal, Permission.CREATIVE_READ, None, action=action)
    statement = select(CreativeProject).where(
        CreativeProject.id == project_id, CreativeProject.business_unit_id.in_(readable)
    )
    if for_update:
        statement = statement.with_for_update(key_share=True).execution_options(populate_existing=True)
    project = (await session.execute(statement)).scalar_one_or_none()
    if project is None:
        raise NotFound()
    return project


async def require_permission(
    principal: Principal,
    project: CreativeProject,
    permission: Permission,
    *,
    authorizer: Authorizer,
    action: str,
) -> None:
    """``permission`` in the project's unit, or an audited ``PERMISSION_DENIED``."""
    if not principal.can_in_business_unit(permission, project.business_unit_id):
        raise await authorizer.deny(
            principal,
            action=action,
            reason="permission_denied",
            error=PermissionDenied(),
            permission=permission,
            business_unit_id=project.business_unit_id,
            resource_type="creative_project",
            resource_id=str(project.id),
        )


async def changeable_project(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    permission: Permission,
    *,
    authorizer: Authorizer,
    action: str,
) -> CreativeProject:
    """The project, locked (lock order: the project row, then what it owns), when the principal holds
    ``permission`` in its unit."""
    project = await visible_project(
        session, principal, project_id, authorizer=authorizer, action=action, for_update=True
    )
    await require_permission(principal, project, permission, authorizer=authorizer, action=action)
    return project


def require_open_content(project: CreativeProject) -> None:
    """Refuse changes to what an approved or delivered project shows; reopening it (Task 14) lifts this. A
    status this code does not know is treated the same way (fail closed)."""
    status = parse_status(project.status)
    if status is None or status in CONTENT_LOCKED:
        raise Conflict(
            "The project's work is approved. Reopen the project to change it.", code="PROJECT_FINALIZED"
        )


async def project_views(session: AsyncSession, projects: Sequence[CreativeProject]) -> list[ProjectView]:
    names = await user_names(session, {project.created_by for project in projects})
    return [
        ProjectView(
            id=project.id,
            business_unit_id=project.business_unit_id,
            title=project.title,
            description=project.description,
            status=project.status,
            task_id=project.task_id,
            revision_round=project.revision_round,
            approved_brief_id=project.approved_brief_id,
            approved_version_id=project.approved_version_id,
            output_asset_id=project.output_asset_id,
            created_by_id=project.created_by,
            created_by_name=names.get(project.created_by, ""),
            created_at=project.created_at,
            updated_at=project.updated_at,
            version=project.version,
        )
        for project in projects
    ]


def project_event(
    principal: Principal, project: CreativeProject, action: str, metadata: dict[str, Any]
) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type="creative_project",
        resource_id=str(project.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=project.business_unit_id,
        metadata=metadata,
    )


def _clean_title(value: str) -> str:
    try:
        return clean_single_line(value, max_length=TITLE_MAX_LENGTH)
    except TextRejected as exc:
        raise ValidationFailed(field_errors=[FieldError(field="title", code=exc.code)]) from exc


def _clean_description(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return clean_multi_line(value, max_length=DESCRIPTION_MAX_LENGTH) or None
    except TextRejected as exc:
        raise ValidationFailed(field_errors=[FieldError(field="description", code=exc.code)]) from exc


def _clean_reason(value: str) -> str:
    try:
        return clean_single_line(value, max_length=REOPEN_REASON_MAX_LENGTH)
    except TextRejected as exc:
        raise ValidationFailed(field_errors=[FieldError(field="reason", code=exc.code)]) from exc


async def _reopening_views(
    session: AsyncSession, reopenings: Sequence[ProjectReopening]
) -> list[ReopeningView]:
    names = await user_names(session, {reopening.reopened_by for reopening in reopenings})
    numbers: dict[uuid.UUID, int] = {}
    if reopenings:
        numbers = {
            row.id: row.version_number
            for row in await session.execute(
                select(AssetVersion.id, AssetVersion.version_number).where(
                    AssetVersion.id.in_({reopening.approved_version_id for reopening in reopenings})
                )
            )
        }
    return [
        ReopeningView(
            id=reopening.id,
            project_id=reopening.project_id,
            from_status=reopening.from_status,
            approved_version_id=reopening.approved_version_id,
            approved_version_number=numbers.get(reopening.approved_version_id, 0),
            revision_round=reopening.revision_round,
            reason=reopening.reason,
            reopened_by_id=reopening.reopened_by,
            reopened_by_name=names.get(reopening.reopened_by, ""),
            created_at=reopening.created_at,
        )
        for reopening in reopenings
    ]


class ProjectService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock, asset_library: AssetLibrary) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._asset_library = asset_library

    # ------------------------------------------------------------------ projects
    async def create(self, uow: UnitOfWork, principal: Principal, new: NewProject) -> ProjectView:
        await self._authorizer.units_for(
            principal, Permission.CREATIVE_EDIT, new.business_unit_id, action="creative.project.create"
        )
        title = _clean_title(new.title)
        description = _clean_description(new.description)
        if new.task_id is not None:
            await self._claim_task(uow.session, principal, new.business_unit_id, new.task_id)
        now = self._clock.now()
        project = CreativeProject(
            id=uuid.uuid4(),
            business_unit_id=new.business_unit_id,
            title=title,
            description=description,
            status=ProjectStatus.DRAFT.value,
            task_id=new.task_id,
            revision_round=0,
            output_asset_id=None,
            approved_brief_id=None,
            approved_version_id=None,
            created_by=principal.user_id,
            created_at=now,
            updated_at=now,
            version=1,
        )
        uow.session.add(project)
        await uow.session.flush()
        uow.record(
            project_event(
                principal,
                project,
                "creative.project.created",
                {"status": project.status, "task_id": str(project.task_id) if project.task_id else None},
            )
        )
        return (await project_views(uow.session, [project]))[0]

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID | None,
        status: str | None,
        limit: int,
        cursor: str | None,
    ) -> ProjectPage:
        """Newest change first (``updated_at``, then id), ``limit`` at a time."""
        units = await self._authorizer.units_for(
            principal, Permission.CREATIVE_READ, business_unit_id, action="creative.project.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(CreativeProject).where(CreativeProject.business_unit_id.in_(units))
        if status is not None:
            statement = statement.where(CreativeProject.status == status)
        if cursor:
            updated_at, project_id = decode_cursor(cursor)
            statement = statement.where(
                tuple_(CreativeProject.updated_at, CreativeProject.id) < tuple_(updated_at, project_id)
            )
        statement = statement.order_by(CreativeProject.updated_at.desc(), CreativeProject.id.desc())
        projects = list((await uow.session.execute(statement.limit(limit + 1))).scalars())
        page = projects[:limit]
        next_cursor = encode_cursor(page[-1].updated_at, page[-1].id) if len(projects) > limit else None
        return ProjectPage(items=await project_views(uow.session, page), next_cursor=next_cursor)

    async def get(self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID) -> ProjectView:
        project = await visible_project(
            uow.session, principal, project_id, authorizer=self._authorizer, action="creative.project.get"
        )
        return (await project_views(uow.session, [project]))[0]

    async def update(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        *,
        expected_version: int,
        changes: dict[str, Any],
    ) -> ProjectView:
        """Change the fields in ``changes`` (only those the client sent; ``description`` may be None)."""
        unknown = set(changes) - EDITABLE_FIELDS
        if unknown or not changes:
            raise ValidationFailed(
                field_errors=[FieldError(field=f, code="not_editable") for f in sorted(unknown)]
                or [FieldError(field="body", code="no_changes")]
            )
        if "title" in changes:
            if changes["title"] is None:
                raise ValidationFailed(field_errors=[FieldError(field="title", code="null_not_allowed")])
            changes = {**changes, "title": _clean_title(changes["title"])}
        if "description" in changes:
            changes = {**changes, "description": _clean_description(changes["description"])}
        project = await changeable_project(
            uow.session,
            principal,
            project_id,
            Permission.CREATIVE_EDIT,
            authorizer=self._authorizer,
            action="creative.project.update",
        )
        if project.version != expected_version:
            raise Conflict(
                "The project was changed by someone else. Reload and try again.", code="VERSION_CONFLICT"
            )
        changed = [name for name in sorted(changes) if getattr(project, name) != changes[name]]
        if changed:
            for name in changed:
                setattr(project, name, changes[name])
            project.version += 1
            project.updated_at = self._clock.now()
            await uow.session.flush()
            uow.record(
                project_event(
                    principal,
                    project,
                    "creative.project.updated",
                    {"changed": changed, "version": project.version},
                )
            )
        return (await project_views(uow.session, [project]))[0]

    # ------------------------------------------------------------------ reopening
    async def reopen(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        *,
        reason: str,
        client_requested: bool | None = None,
    ) -> Reopened:
        """Reopen an approved or delivered project for the next revision round. A project linked to a client
        video says whether the client asked for it, and client rounds are held to the video's allowance."""
        reason = _clean_reason(reason)
        project = await changeable_project(
            uow.session,
            principal,
            project_id,
            Permission.CREATIVE_APPROVE,
            authorizer=self._authorizer,
            action="creative.project.reopen",
        )
        status = parse_status(project.status)
        if status not in CONTENT_LOCKED or project.approved_version_id is None:
            raise Conflict(
                "Only an approved or delivered project can be reopened.", code="PROJECT_NOT_FINALIZED"
            )
        require_transition(project.status, ProjectStatus.EDITING)
        revision_round = next_revision_round(project.revision_round)
        now = self._clock.now()
        revision = await check_revision(uow, principal, project, client_requested=client_requested, now=now)
        status_from = project.status
        project.status = ProjectStatus.EDITING.value
        project.revision_round = revision_round
        project.version += 1
        project.updated_at = now
        reopening = ProjectReopening(
            id=uuid.uuid4(),
            business_unit_id=project.business_unit_id,
            project_id=project.id,
            from_status=status_from,
            approved_version_id=project.approved_version_id,
            revision_round=revision_round,
            reason=reason,
            reopened_by=principal.user_id,
            created_at=now,
            client_requested=revision.client_requested,
        )
        uow.session.add(reopening)
        await uow.session.flush()
        uow.record(
            project_event(
                principal,
                project,
                "creative.project.reopened",
                {
                    "reopening_id": str(reopening.id),
                    "status_from": status_from,
                    "status_to": project.status,
                    "revision_round": revision_round,
                    "approved_version_id": str(project.approved_version_id),
                    "client_requested": revision.client_requested,
                    "override_id": None if revision.override is None else str(revision.override.id),
                },
            )
        )
        return Reopened(
            project=(await project_views(uow.session, [project]))[0],
            reopening=(await _reopening_views(uow.session, [reopening]))[0],
        )

    async def list_reopenings(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID, *, limit: int, cursor: str | None
    ) -> ReopeningPage:
        """The project's reopenings with their reasons, newest first, ``limit`` at a time."""
        project = await visible_project(
            uow.session,
            principal,
            project_id,
            authorizer=self._authorizer,
            action="creative.project.reopening.list",
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        statement = select(ProjectReopening).where(ProjectReopening.project_id == project.id)
        if cursor:
            created_at, reopening_id = decode_cursor(cursor)
            statement = statement.where(
                tuple_(ProjectReopening.created_at, ProjectReopening.id) < tuple_(created_at, reopening_id)
            )
        statement = statement.order_by(ProjectReopening.created_at.desc(), ProjectReopening.id.desc())
        reopenings = list((await uow.session.execute(statement.limit(limit + 1))).scalars())
        page = reopenings[:limit]
        next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if len(reopenings) > limit else None
        return ReopeningPage(items=await _reopening_views(uow.session, page), next_cursor=next_cursor)

    # ------------------------------------------------------------------ asset selection
    async def list_assets(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID
    ) -> builtins.list[SelectedAsset]:
        """The selection in the order it was made. The entries are asset views (with a signed thumbnail), so
        the caller also needs ``assets.read`` in the project's unit."""
        action = "creative.project.asset.list"
        project = await visible_project(
            uow.session, principal, project_id, authorizer=self._authorizer, action=action
        )
        await require_permission(
            principal, project, Permission.ASSETS_READ, authorizer=self._authorizer, action=action
        )
        rows = (
            await uow.session.execute(
                select(ProjectAsset, Asset)
                .join(Asset, Asset.id == ProjectAsset.asset_id)
                .where(ProjectAsset.project_id == project.id)
                .order_by(ProjectAsset.added_at, ProjectAsset.asset_id)
            )
        ).all()
        return await self._entries(uow.session, [(selection, asset) for selection, asset in rows])

    async def select_asset(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID, asset_id: uuid.UUID
    ) -> Selection:
        """Add the asset to the project's selection; selecting it again changes nothing."""
        action = "creative.project.asset.select"
        project = await changeable_project(
            uow.session,
            principal,
            project_id,
            Permission.CREATIVE_EDIT,
            authorizer=self._authorizer,
            action=action,
        )
        # Choosing assets by id is reading the library: the error codes below tell what an asset is.
        await require_permission(
            principal, project, Permission.ASSETS_READ, authorizer=self._authorizer, action=action
        )
        require_open_content(project)
        session = uow.session
        existing = (
            await session.execute(
                select(ProjectAsset, Asset)
                .join(Asset, Asset.id == ProjectAsset.asset_id)
                .where(ProjectAsset.project_id == project.id, ProjectAsset.asset_id == asset_id)
            )
        ).one_or_none()
        if existing is not None:
            chosen, chosen_asset = existing
            entries = await self._entries(session, [(chosen, chosen_asset)])
            return Selection(entry=entries[0], created=False)
        asset = await self._selectable(session, project, asset_id)
        selected = (
            await session.execute(
                select(func.count()).select_from(ProjectAsset).where(ProjectAsset.project_id == project.id)
            )
        ).scalar_one()
        if selected >= MAX_SELECTED_ASSETS:
            raise Conflict(
                f"A project uses at most {MAX_SELECTED_ASSETS} assets. Remove one first.",
                code="PROJECT_ASSET_LIMIT",
            )
        now = self._clock.now()
        selection = ProjectAsset(
            project_id=project.id,
            asset_id=asset.id,
            business_unit_id=project.business_unit_id,
            added_by=principal.user_id,
            added_at=now,
        )
        session.add(selection)
        project.updated_at = now
        await session.flush()
        return Selection(entry=(await self._entries(session, [(selection, asset)]))[0], created=True)

    async def remove_asset(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID, asset_id: uuid.UUID
    ) -> None:
        """Take the asset out of the selection; an asset that is not selected changes nothing. Storyboards
        and renders that used it keep their own record of it."""
        project = await changeable_project(
            uow.session,
            principal,
            project_id,
            Permission.CREATIVE_EDIT,
            authorizer=self._authorizer,
            action="creative.project.asset.remove",
        )
        require_open_content(project)
        removed = await uow.session.execute(
            delete(ProjectAsset).where(
                ProjectAsset.project_id == project.id, ProjectAsset.asset_id == asset_id
            )
        )
        if removed.rowcount:  # type: ignore[attr-defined]
            project.updated_at = self._clock.now()
            await uow.session.flush()

    # ------------------------------------------------------------------ helpers
    @staticmethod
    async def _claim_task(
        session: AsyncSession, principal: Principal, business_unit_id: uuid.UUID, task_id: uuid.UUID
    ) -> None:
        """The task must be one the principal can read, in the project's unit, without a project. Its row is
        locked so that two projects created at once for the same task are one success and one 409."""
        task = None
        if principal.can_in_business_unit(Permission.TASKS_READ, business_unit_id):
            task = (
                await session.execute(
                    select(Task.id)
                    .where(Task.id == task_id, Task.business_unit_id == business_unit_id)
                    .with_for_update(key_share=True)
                )
            ).scalar_one_or_none()
        if task is None:  # another unit's task and a missing one look the same
            raise NotFound()
        taken = (
            await session.execute(select(CreativeProject.id).where(CreativeProject.task_id == task_id))
        ).first()
        if taken is not None:
            raise Conflict("The task already has a creative project.", code="TASK_ALREADY_HAS_PROJECT")

    @staticmethod
    async def _selectable(session: AsyncSession, project: CreativeProject, asset_id: uuid.UUID) -> Asset:
        """The asset when the project may use it. ``FOR SHARE`` waits for an archive or a rights decision
        being made on it and then reads the result, so an asset archived at this moment is not selected."""
        asset = (
            await session.execute(
                select(Asset)
                .where(Asset.id == asset_id, Asset.business_unit_id == project.business_unit_id)
                .with_for_update(read=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if asset is None:  # another unit's asset and a missing one look the same
            raise NotFound()
        if asset.kind == "RENDER_OUTPUT":
            raise Conflict(
                "A rendered video cannot be used as an input in this phase.",
                code="RENDER_OUTPUT_NOT_SELECTABLE",
            )
        if asset.archived_at is not None:
            raise Conflict("The asset is archived.", code="ASSET_ARCHIVED")
        if asset.status != "READY" or asset.current_version_id is None:
            raise Conflict("The asset has not passed the media checks.", code="ASSET_NOT_READY")
        if asset.bound_project_id is not None and asset.bound_project_id != project.id:
            raise Conflict(
                "Client material can only be used in the project it was uploaded for.",
                code="ASSET_BOUND_TO_OTHER_PROJECT",
            )
        return asset

    async def _entries(
        self, session: AsyncSession, rows: Sequence[tuple[ProjectAsset, Asset]]
    ) -> builtins.list[SelectedAsset]:
        if not rows:
            return []
        views = await self._asset_library.views(session, [asset for _, asset in rows])
        names = await user_names(session, {selection.added_by for selection, _ in rows})
        return [
            SelectedAsset(
                asset=view,
                added_by_id=selection.added_by,
                added_by_name=names.get(selection.added_by, ""),
                added_at=selection.added_at,
            )
            for (selection, _), view in zip(rows, views, strict=True)
        ]
