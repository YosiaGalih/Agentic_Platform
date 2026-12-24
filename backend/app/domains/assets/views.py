"""Read models of assets and asset versions, shared by the upload, library and media URL services."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFound
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import Asset, AssetVersion, User
from app.media_sandbox.probe import WARNING_CODES


@dataclass(frozen=True)
class SignedUrl:
    """A signed GET URL: a bearer secret until ``expires_at``. Returned in response bodies only, never logged,
    audited or stored. ``expires_in_seconds`` is the same lifetime counted from signing, for a client whose
    clock need not agree with the server's."""

    url: str
    expires_at: datetime
    expires_in_seconds: int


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
    # Set once the version is CLEAN; null before that, and for facts that do not apply (no duration for a
    # still image, no size for audio).
    duration_seconds: float | None = None
    display_width: int | None = None
    display_height: int | None = None
    has_audio: bool | None = None
    warnings: tuple[str, ...] = ()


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
    rights_decided_by_id: uuid.UUID | None
    rights_decided_by_name: str | None
    rights_decided_at: datetime | None
    rights_note: str | None
    bound_project_id: uuid.UUID | None
    original_filename: str | None
    created_by_id: uuid.UUID | None
    created_by_name: str | None
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    version: int
    latest_version: AssetVersionView | None
    thumbnail: SignedUrl | None = None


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
        duration_seconds=float(version.duration_seconds) if version.duration_seconds is not None else None,
        display_width=version.display_width,
        display_height=version.display_height,
        has_audio=version.has_audio,
        warnings=_warnings(version),
    )


def _warnings(version: AssetVersion) -> tuple[str, ...]:
    """The ingest warnings the worker stored with the probe (``HDR_SOURCE``, ``DATA_STREAMS_IGNORED``). The
    probe comes from the media sandbox, so only the known codes are passed on, in a fixed order."""
    found = (version.probe or {}).get("warnings")
    if version.scan_status != "CLEAN" or not isinstance(found, list):
        return ()
    return tuple(code for code in WARNING_CODES if code in found)


def asset_view(
    asset: Asset,
    latest: AssetVersion | None,
    names: Mapping[uuid.UUID, str],
    thumbnail: SignedUrl | None = None,
) -> AssetView:
    """``names`` holds the display names of the asset's creator and rights decider (``user_names``)."""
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
        rights_decided_by_id=asset.rights_decided_by,
        rights_decided_by_name=_name(names, asset.rights_decided_by),
        rights_decided_at=asset.rights_decided_at,
        rights_note=asset.rights_note,
        bound_project_id=asset.bound_project_id,
        original_filename=asset.original_filename,
        created_by_id=asset.created_by,
        created_by_name=_name(names, asset.created_by),
        created_at=asset.created_at,
        updated_at=asset.updated_at,
        archived_at=asset.archived_at,
        version=asset.version,
        latest_version=version_view(latest) if latest is not None else None,
        thumbnail=thumbnail,
    )


def _name(names: Mapping[uuid.UUID, str], user_id: uuid.UUID | None) -> str | None:
    return names.get(user_id) if user_id is not None else None


def people_of(assets: Collection[Asset]) -> set[uuid.UUID]:
    """The users an asset view names: creators and rights deciders."""
    ids = {asset.created_by for asset in assets} | {asset.rights_decided_by for asset in assets}
    return {user_id for user_id in ids if user_id is not None}


async def user_names(session: AsyncSession, user_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not user_ids:
        return {}
    rows = await session.execute(select(User.id, User.display_name).where(User.id.in_(user_ids)))
    return {row.id: row.display_name for row in rows}


async def visible_asset(
    session: AsyncSession,
    principal: Principal,
    asset_id: uuid.UUID,
    *,
    authorizer: Authorizer,
    action: str,
    for_update: bool = False,
) -> Asset:
    """The asset when the principal may read assets in its unit.

    Without ``assets.read`` in any unit the request is a ``PERMISSION_DENIED``, audited as ``action`` like the
    list: the answer is the same for every id, so it reveals nothing. With it, a missing asset and another
    unit's asset are the same ``NotFound``, so the answer is no oracle for what other units hold.

    ``for_update`` takes ``FOR NO KEY UPDATE``: rows that reference the asset (selections, render inputs) only
    take ``KEY SHARE`` and are not blocked by a metadata change."""
    readable = await authorizer.units_for(principal, Permission.ASSETS_READ, None, action=action)
    statement = select(Asset).where(Asset.id == asset_id, Asset.business_unit_id.in_(readable))
    if for_update:
        statement = statement.with_for_update(key_share=True).execution_options(populate_existing=True)
    asset = (await session.execute(statement)).scalar_one_or_none()
    if asset is None:
        raise NotFound()
    return asset


async def current_version(session: AsyncSession, asset: Asset) -> AssetVersion | None:
    """The version the media worker accepted (CLEAN); None while none is."""
    if asset.current_version_id is None:
        return None
    return (
        await session.execute(
            select(AssetVersion).where(
                AssetVersion.id == asset.current_version_id,
                AssetVersion.business_unit_id == asset.business_unit_id,
            )
        )
    ).scalar_one_or_none()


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
    return asset_view(asset, latest, await user_names(session, people_of([asset])))
