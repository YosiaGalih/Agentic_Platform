"""The assets a storyboard may use: the current versions of the assets selected for its project.

Storyboards name asset *versions*. The catalog is read again whenever a storyboard is checked (when it is
written, and from Task 12 when a render is requested), so an asset archived or taken out of the selection
since then is noticed. Every asset of the catalog is in the project's business unit.

Only the columns below are read: the agent worker, which checks the storyboards its drafting tool writes,
may read nothing else of an asset (never a storage key, docs/phase-2/DESIGN.md section 9).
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
    title: str  # untrusted user text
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
    """The project's catalog by version id, in the order the assets were selected. ``lock`` holds the
    assets ``FOR SHARE`` until the transaction ends, so an archive running at the same time is either seen
    or waits: what a storyboard was checked against stays true while it is written."""
    query = (
        select(
            Asset.id,
            AssetVersion.id,
            Asset.kind,
            Asset.title,
            AssetVersion.duration_seconds,
            AssetVersion.display_width,
            AssetVersion.display_height,
            AssetVersion.has_audio,
            AssetVersion.size_bytes,
            Asset.source,
            Asset.bound_project_id,
            Asset.status,
            AssetVersion.scan_status,
            Asset.archived_at,
        )
        .join(ProjectAsset, ProjectAsset.asset_id == Asset.id)
        .join(AssetVersion, AssetVersion.id == Asset.current_version_id)
        .where(
            ProjectAsset.project_id == project.id,
            Asset.business_unit_id == project.business_unit_id,
            AssetVersion.asset_id == Asset.id,
        )
        .order_by(ProjectAsset.added_at, Asset.id)
    )
    if lock:
        query = query.with_for_update(read=True, of=Asset)
    rows = (await session.execute(query)).all()
    return {
        version_id: CatalogEntry(
            asset_id=asset_id,
            version_id=version_id,
            kind=kind,
            title=title,
            duration_s=duration,
            display_width=width,
            display_height=height,
            has_audio=has_audio,
            size_bytes=size_bytes,
            source=source,
            bound_project_id=bound_project_id,
            # A CLEAN version always has its stored original (ck_asset_versions_clean).
            ready=status == "READY" and scan_status == "CLEAN",
            archived=archived_at is not None,
        )
        for (
            asset_id,
            version_id,
            kind,
            title,
            duration,
            width,
            height,
            has_audio,
            size_bytes,
            source,
            bound_project_id,
            status,
            scan_status,
            archived_at,
        ) in rows
    }
