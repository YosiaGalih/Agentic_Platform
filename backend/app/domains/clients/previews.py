"""Watermarked previews of client videos (docs/phase-4/DESIGN.md section 5.11).

The media worker makes them (``app.domains.media.preview``); this service lists them, asks again for a version
whose preview failed and hands out a URL to save a READY one:
* Every reader of the client project's summary (``clients.summary.read``) lists a video's previews, newest
  first, with the version each was made from.
* ``retry`` needs ``creative.edit`` in the project's unit (an audited 403 otherwise) and names a clean
rendered
  version of the output of the studio project linked to the video; any other version, or a video without a
  studio project, is 404. A version whose preview is live (QUEUED or READY) is 409 ``PREVIEW_EXISTS``, so a
  retry only replaces a FAILED one. Audit ``client.preview.requested``.
* ``download_url`` needs ``clients.previews.download`` (an audited 403 otherwise) and a READY preview (409
  ``PREVIEW_NOT_READY``). No payment is needed: the file is a watermarked 720p copy. The URL takes one unit of
  the hourly quota of full-resolution URLs, is an attachment named ``<video code>-PREVIEW-v<n>.mp4`` and is
  audited ``client.preview.downloaded`` (the ids, never the URL).
A project of another unit, a video of another project and a preview of another video are the same 404.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Row, Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import Conflict, NotFound
from app.domains.assets.media_urls import MediaUrlService
from app.domains.assets.views import SignedUrl, user_names
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.project_service import project_event
from app.domains.clients.projects import PROJECT_RESOURCE_TYPE
from app.domains.clients.units import require_permission, visible
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.media.client_previews import queue_preview
from app.infrastructure.models import (
    Asset,
    AssetVersion,
    ClientProject,
    ClientProjectVideo,
    ClientVideoPreview,
    CreativeProject,
)


@dataclass(frozen=True, slots=True)
class PreviewView:
    id: uuid.UUID
    video_id: uuid.UUID
    asset_version_id: uuid.UUID
    version_number: int
    status: str
    error_code: str | None
    size_bytes: int | None
    requested_by_id: uuid.UUID | None
    requested_by_name: str | None
    created_at: datetime
    updated_at: datetime


def preview_filename(video_code: str, version_number: int) -> str:
    """The name a saved preview gets: the video code (``PNW-…-V01``) is safe in a file name by its CHECK."""
    return f"{video_code}-PREVIEW-v{version_number}.mp4"


class PreviewService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock, media_urls: MediaUrlService) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._media_urls = media_urls

    async def list(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID, video_id: uuid.UUID
    ) -> builtins.list[PreviewView]:
        session = uow.session
        project = await self._project(session, principal, project_id, "client.preview.list")
        video = await _video(session, project, video_id)
        rows = (
            await session.execute(
                _previews()
                .where(ClientVideoPreview.client_video_id == video.id)
                .order_by(ClientVideoPreview.created_at.desc(), ClientVideoPreview.id.desc())
            )
        ).all()
        return await _views(session, rows)

    async def retry(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        video_id: uuid.UUID,
        asset_version_id: uuid.UUID,
    ) -> PreviewView:
        action = "client.preview.retry"
        session = uow.session
        project = await self._project(session, principal, project_id, action)
        await self._require(principal, project, Permission.CREATIVE_EDIT, action)
        video = await _video(session, project, video_id)
        if video.creative_project_id is None:
            raise NotFound()
        version = await session.scalar(
            select(AssetVersion.id)
            .join(Asset, Asset.id == AssetVersion.asset_id)
            .join(CreativeProject, CreativeProject.output_asset_id == Asset.id)
            .where(
                CreativeProject.id == video.creative_project_id,
                AssetVersion.id == asset_version_id,
                AssetVersion.render_job_id.is_not(None),
                AssetVersion.scan_status == "CLEAN",
            )
        )
        if not isinstance(version, uuid.UUID):
            raise NotFound()
        preview_id = await queue_preview(
            session,
            business_unit_id=project.business_unit_id,
            client_video_id=video.id,
            asset_version_id=version,
            requested_by=principal.user_id,
            now=self._clock.now(),
        )
        if preview_id is None:
            raise Conflict("This version already has a preview, made or on its way.", code="PREVIEW_EXISTS")
        uow.record(
            project_event(
                principal,
                project,
                "client.preview.requested",
                {"video_id": str(video.id), "preview_id": str(preview_id), "asset_version_id": str(version)},
            )
        )
        row = (await session.execute(_previews().where(ClientVideoPreview.id == preview_id))).one()
        return (await _views(session, [row]))[0]

    async def download_url(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        video_id: uuid.UUID,
        preview_id: uuid.UUID,
    ) -> SignedUrl:
        action = "client.preview.download_url"
        session = uow.session
        project = await self._project(session, principal, project_id, action)
        await self._require(principal, project, Permission.CLIENTS_PREVIEWS_DOWNLOAD, action)
        video = await _video(session, project, video_id)
        row = (
            await session.execute(
                _previews().where(
                    ClientVideoPreview.id == preview_id, ClientVideoPreview.client_video_id == video.id
                )
            )
        ).one_or_none()
        if row is None:
            raise NotFound()
        preview, version_number = row
        if preview.status != "READY" or preview.storage_key is None:
            raise Conflict("The preview is not ready.", code="PREVIEW_NOT_READY")
        signed = await self._media_urls.client_preview_url(
            principal, key=preview.storage_key, filename=preview_filename(video.code, version_number)
        )
        uow.record(
            project_event(
                principal,
                project,
                "client.preview.downloaded",
                # The ids only: never the URL or its signature (a bearer secret).
                {
                    "video_id": str(video.id),
                    "preview_id": str(preview.id),
                    "asset_version_id": str(preview.asset_version_id),
                },
            )
        )
        return signed

    async def _project(
        self, session: AsyncSession, principal: Principal, project_id: uuid.UUID, action: str
    ) -> ClientProject:
        return await visible(
            session,
            principal,
            ClientProject,
            project_id,
            Permission.CLIENTS_SUMMARY_READ,
            authorizer=self._authorizer,
            action=action,
        )

    async def _require(
        self, principal: Principal, project: ClientProject, permission: Permission, action: str
    ) -> None:
        await require_permission(
            principal,
            project,
            permission,
            resource_type=PROJECT_RESOURCE_TYPE,
            authorizer=self._authorizer,
            action=action,
        )


async def _video(session: AsyncSession, project: ClientProject, video_id: uuid.UUID) -> ClientProjectVideo:
    video = (
        await session.execute(
            select(ClientProjectVideo).where(
                ClientProjectVideo.id == video_id, ClientProjectVideo.client_project_id == project.id
            )
        )
    ).scalar_one_or_none()
    if video is None:
        raise NotFound()
    return video


def _previews() -> Select[ClientVideoPreview, int]:
    return select(ClientVideoPreview, AssetVersion.version_number).join(
        AssetVersion, AssetVersion.id == ClientVideoPreview.asset_version_id
    )


async def _views(
    session: AsyncSession, rows: Sequence[Row[ClientVideoPreview, int]]
) -> builtins.list[PreviewView]:
    names = await user_names(
        session, {row[0].requested_by for row in rows if row[0].requested_by is not None}
    )
    views = []
    for row in rows:
        preview, version_number = row
        views.append(
            PreviewView(
                id=preview.id,
                video_id=preview.client_video_id,
                asset_version_id=preview.asset_version_id,
                version_number=version_number,
                status=preview.status,
                error_code=preview.error_code,
                size_bytes=preview.size_bytes,
                requested_by_id=preview.requested_by,
                requested_by_name=(
                    None if preview.requested_by is None else names.get(preview.requested_by, "")
                ),
                created_at=preview.created_at,
                updated_at=preview.updated_at,
            )
        )
    return views


__all__ = ["PreviewService", "PreviewView", "preview_filename"]
