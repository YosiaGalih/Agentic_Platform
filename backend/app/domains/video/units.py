"""Access to videos: they belong to the Stock Video unit and follow the rules of its other records
(``app.domains.stock.units``). A row that changes is locked in one order everywhere: project, version,
step."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFound
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.stock.units import STOCK_UNIT_CODE, changeable_stock_row, visible_stock_row
from app.infrastructure.models import BusinessUnit, VideoProject, VideoVersion

RESOURCE = "video_project"


async def stock_unit_ids(session: AsyncSession) -> frozenset[uuid.UUID]:
    rows = await session.execute(select(BusinessUnit.id).where(BusinessUnit.code == STOCK_UNIT_CODE))
    return frozenset(rows.scalars())


async def visible_project(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID, *, authorizer: Authorizer, action: str
) -> VideoProject:
    return await visible_stock_row(
        session,
        principal,
        VideoProject,
        project_id,
        read=Permission.STOCK_READ,
        authorizer=authorizer,
        action=action,
    )


async def changeable_project(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID, *, authorizer: Authorizer, action: str
) -> VideoProject:
    """Locked, for someone who may make videos in its unit."""
    return await changeable_stock_row(
        session,
        principal,
        VideoProject,
        project_id,
        Permission.STOCK_VIDEOS_GENERATE,
        read=Permission.STOCK_READ,
        resource_type=RESOURCE,
        authorizer=authorizer,
        action=action,
    )


async def changeable_version(
    session: AsyncSession, principal: Principal, version_id: uuid.UUID, *, authorizer: Authorizer, action: str
) -> tuple[VideoProject, VideoVersion]:
    version = await visible_stock_row(
        session,
        principal,
        VideoVersion,
        version_id,
        read=Permission.STOCK_READ,
        authorizer=authorizer,
        action=action,
    )
    project = await changeable_project(
        session, principal, version.project_id, authorizer=authorizer, action=action
    )
    return project, await _locked_version(session, version_id)


async def lock_version(
    session: AsyncSession, project_id: uuid.UUID, version_id: uuid.UUID
) -> tuple[VideoProject, VideoVersion]:
    """For the workers, which know both ids."""
    project = (
        await session.execute(
            select(VideoProject)
            .where(VideoProject.id == project_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    return project, await _locked_version(session, version_id)


async def _locked_version(session: AsyncSession, version_id: uuid.UUID) -> VideoVersion:
    version = (
        await session.execute(
            select(VideoVersion)
            .where(VideoVersion.id == version_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if version is None:
        raise NotFound()
    return version
