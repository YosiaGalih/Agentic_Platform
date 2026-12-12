"""Read models of assets and asset versions, shared by the upload and library services."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFound
from app.infrastructure.models import Asset, AssetVersion, User


@dataclass(frozen=True)
class AssetVersionView:
    id: uuid.UUID
    version_number: int
    scan_status: str
    reason_code: str | None
    mime_type: str
    size_bytes: int
    created_at: datetime
    processed_at: datetime | None


@dataclass(frozen=True)
class AssetView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    kind: str
    title: str
    description: str | None
    tags: list[str]
    status: str
    source: str
    license_note: str | None
    rights_status: str
    bound_project_id: uuid.UUID | None
    original_filename: str | None
    created_by_id: uuid.UUID | None
    created_by_name: str | None
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    version: int
    latest_version: AssetVersionView | None


def version_view(version: AssetVersion) -> AssetVersionView:
    return AssetVersionView(
        id=version.id,
        version_number=version.version_number,
        scan_status=version.scan_status,
        reason_code=version.reason_code,
        mime_type=version.mime_type,
        size_bytes=version.size_bytes,
        created_at=version.created_at,
        processed_at=version.processed_at,
    )


def asset_view(asset: Asset, latest: AssetVersion | None, creator_name: str | None) -> AssetView:
    return AssetView(
        id=asset.id,
        business_unit_id=asset.business_unit_id,
        kind=asset.kind,
        title=asset.title,
        description=asset.description,
        tags=list(asset.tags),
        status=asset.status,
        source=asset.source,
        license_note=asset.license_note,
        rights_status=asset.rights_status,
        bound_project_id=asset.bound_project_id,
        original_filename=asset.original_filename,
        created_by_id=asset.created_by,
        created_by_name=creator_name,
        created_at=asset.created_at,
        updated_at=asset.updated_at,
        archived_at=asset.archived_at,
        version=asset.version,
        latest_version=version_view(latest) if latest is not None else None,
    )


async def load_asset_view(session: AsyncSession, asset_id: uuid.UUID) -> AssetView:
    """The asset with its newest version. Callers have already authorized access to the asset."""
    asset = (await session.execute(select(Asset).where(Asset.id == asset_id))).scalar_one_or_none()
    if asset is None:
        raise NotFound()
    latest = (
        await session.execute(
            select(AssetVersion)
            .where(AssetVersion.asset_id == asset.id)
            .order_by(AssetVersion.version_number.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    creator = None
    if asset.created_by is not None:
        creator = (
            await session.execute(select(User.display_name).where(User.id == asset.created_by))
        ).scalar_one_or_none()
    return asset_view(asset, latest, creator)
