"""The assets a storyboard may use: the current versions of the assets selected for its project.

Storyboards name asset *versions*. The catalog is read again whenever a storyboard is checked (when it is
written, and from Task 12 when a render is requested), so an asset archived or taken out of the selection
since then is noticed. Every asset of the catalog is in the project's business unit.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.models import Asset, AssetVersion, CreativeProject, ProjectAsset


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    asset_id: uuid.UUID
    version_id: uuid.UUID
    kind: str  # VIDEO, IMAGE or AUDIO (render outputs cannot be selected)
    duration_s: Decimal | None  # decoded duration; None for images
    display_width: int | None
    display_height: int | None
    has_audio: bool | None
    size_bytes: int
    source: str
    bound_project_id: uuid.UUID | None  # client material belongs to one project
    ready: bool  # READY asset whose version passed the media checks
    archived: bool


async def load_catalog(
    session: AsyncSession, project: CreativeProject, *, lock: bool = False
) -> dict[uuid.UUID, CatalogEntry]:
    """The project's catalog by version id. ``lock`` holds the assets ``FOR SHARE`` until the transaction
    ends, so an archive running at the same time is either seen or waits: what a storyboard was checked
    against stays true while it is written."""
    query = (
        select(Asset, AssetVersion)
        .join(ProjectAsset, ProjectAsset.asset_id == Asset.id)
        .join(AssetVersion, AssetVersion.id == Asset.current_version_id)
        .where(
            ProjectAsset.project_id == project.id,
            Asset.business_unit_id == project.business_unit_id,
            AssetVersion.asset_id == Asset.id,
        )
    )
    if lock:
        query = query.with_for_update(read=True, of=Asset).execution_options(populate_existing=True)
    rows = (await session.execute(query)).all()
    return {
        version.id: CatalogEntry(
            asset_id=asset.id,
            version_id=version.id,
            kind=asset.kind,
            duration_s=version.duration_seconds,
            display_width=version.display_width,
            display_height=version.display_height,
            has_audio=version.has_audio,
            size_bytes=version.size_bytes,
            source=asset.source,
            bound_project_id=asset.bound_project_id,
            ready=asset.status == "READY"
            and version.scan_status == "CLEAN"
            and version.storage_key is not None,
            archived=asset.archived_at is not None,
        )
        for asset, version in rows
    }
