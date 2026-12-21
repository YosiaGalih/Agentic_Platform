"""Versions of a creative project's output (docs/phase-2/DESIGN.md sections 5.3, 5.5 and 5.6).

Every successful render adds the next version (v1, v2, ...) of the project's output asset. The media worker
records it, with the inputs it used (``app.domains.media.render``); a version is never changed or deleted.

* Listing and reading need ``creative.read`` in the project's unit. Another unit's project and another
  project's version are a 404. Versions are listed newest first.
* The detail describes the inputs, which is reading the asset library, so it needs ``assets.read`` too (as
  listing the project's assets does). Each input carries its asset's rights status as it is now, which is
  what delivery checks (section 5.5), beside the source and licence note copied when the version was
  rendered (history only). Inputs come in the order the storyboard first uses them.
* ``active_links_to_supersede`` counts the project's active delivery links to other versions: the links that
  approving this version would revoke (``SUPERSEDED``, Task 14).
* A version's file is served through a signed URL from ``MediaUrlService.issue``: ``creative.read`` (a render
  output, never an upload's original), one unit of the hourly quota, audited as ``asset.media_url_issued``.
  The browser names the file "<project title> v<n>.mp4".
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Select, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import NotFound
from app.core.pagination import decode_cursor, encode_cursor
from app.domains.assets.media_urls import MediaUrlService, UrlPurpose
from app.domains.assets.views import SignedUrl, user_names
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.gates import FinalFilePurpose, require_final_file
from app.domains.creative.projects import require_permission, visible_project
from app.domains.creative.renders import input_versions
from app.domains.creative.storyboard import StoryboardSpec
from app.domains.delivery.links import links_to_supersede
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import (
    Asset,
    AssetVersion,
    CreativeProject,
    RenderJob,
    Storyboard,
    VersionInput,
)

MAX_PAGE_SIZE = 100


@dataclass(frozen=True, slots=True)
class VersionView:
    id: uuid.UUID
    project_id: uuid.UUID
    asset_id: uuid.UUID
    version_number: int
    render_id: uuid.UUID
    storyboard_id: uuid.UUID
    storyboard_version: int
    profile: str
    size_bytes: int
    duration_s: Decimal | None
    display_width: int | None
    display_height: int | None
    has_audio: bool | None
    approved: bool  # the project's approved version
    latest: bool  # the newest version (the output asset's current one)
    requested_by_id: uuid.UUID  # who requested the render that made it
    requested_by_name: str
    created_at: datetime
    thumbnail: SignedUrl | None


@dataclass(frozen=True, slots=True)
class VersionInputView:
    asset_id: uuid.UUID
    asset_title: str
    version_id: uuid.UUID
    version_number: int
    kind: str
    source: str  # copied when the version was rendered
    license_note: str | None  # copied when the version was rendered
    rights_status: str  # the asset's, now
    archived: bool  # the asset is archived now; it stays an input of this version


@dataclass(frozen=True, slots=True)
class VersionDetail:
    version: VersionView
    qa_report: dict[str, Any] | None  # as the media worker validated it (app.media_sandbox.qa.QaReport)
    tool_versions: dict[str, str]
    scanner_engine: str | None
    scanner_signatures: str | None
    scanner_signature_date: datetime | None
    inputs: list[VersionInputView]
    active_links_to_supersede: int


@dataclass(frozen=True, slots=True)
class VersionPage:
    items: list[VersionView]
    next_cursor: str | None


def output_filename(project_title: str, version_number: int) -> str:
    """The name a downloaded version is saved as. ``content_disposition`` makes any title safe in a header."""
    return f"{project_title} v{version_number}.mp4"


class VersionService:
    def __init__(self, *, authorizer: Authorizer, clock: Clock, media_urls: MediaUrlService) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._media_urls = media_urls

    async def list(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        *,
        limit: int,
        cursor: str | None,
    ) -> VersionPage:
        """Newest version first, ``limit`` at a time."""
        project = await visible_project(
            uow.session, principal, project_id, authorizer=self._authorizer, action="creative.version.list"
        )
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        after = decode_cursor(cursor) if cursor else None  # a malformed cursor is refused in any case
        if project.output_asset_id is None:  # nothing rendered yet
            return VersionPage(items=[], next_cursor=None)
        statement = _versions(project)
        if after is not None:
            statement = statement.where(tuple_(AssetVersion.created_at, AssetVersion.id) < tuple_(*after))
        statement = statement.order_by(AssetVersion.created_at.desc(), AssetVersion.id.desc()).limit(
            limit + 1
        )
        rows = [(version, render, number) for version, render, number in await uow.session.execute(statement)]
        page = rows[:limit]
        next_cursor = encode_cursor(page[-1][0].created_at, page[-1][0].id) if len(rows) > limit else None
        return VersionPage(items=await self._views(uow.session, project, page), next_cursor=next_cursor)

    async def get(
        self, uow: UnitOfWork, principal: Principal, project_id: uuid.UUID, version_id: uuid.UUID
    ) -> VersionDetail:
        action = "creative.version.get"
        project = await visible_project(
            uow.session, principal, project_id, authorizer=self._authorizer, action=action
        )
        await require_permission(
            principal, project, Permission.ASSETS_READ, authorizer=self._authorizer, action=action
        )
        session = uow.session
        if project.output_asset_id is None:
            raise NotFound()
        row = (await session.execute(_versions(project).where(AssetVersion.id == version_id))).one_or_none()
        if row is None:  # another project's version looks like a missing one
            raise NotFound()
        version, render, storyboard_number = row
        (view,) = await self._views(session, project, [(version, render, storyboard_number)])
        spec = await session.scalar(select(Storyboard.spec).where(Storyboard.id == render.storyboard_id))
        return VersionDetail(
            version=view,
            qa_report=render.qa_report,
            tool_versions=dict(render.tool_versions or {}),
            scanner_engine=version.scanner_engine,
            scanner_signatures=version.scanner_signatures,
            scanner_signature_date=version.scanner_signature_date,
            inputs=await _inputs(session, version.id, spec or {}),
            active_links_to_supersede=await links_to_supersede(
                session, project.id, version.id, self._clock.now()
            ),
        )

    async def media_url(
        self,
        uow: UnitOfWork,
        principal: Principal,
        project_id: uuid.UUID,
        version_id: uuid.UUID,
        purpose: UrlPurpose,
    ) -> SignedUrl:
        """A signed URL for the version's file: played inline (PLAY) or saved (DOWNLOAD)."""
        project = await visible_project(
            uow.session,
            principal,
            project_id,
            authorizer=self._authorizer,
            action="creative.version.media_url.issue",
        )
        session = uow.session
        if project.output_asset_id is None:
            raise NotFound()
        asset = (
            await session.execute(select(Asset).where(Asset.id == project.output_asset_id))
        ).scalar_one_or_none()
        version = (
            await session.execute(
                select(AssetVersion).where(
                    AssetVersion.id == version_id, AssetVersion.asset_id == project.output_asset_id
                )
            )
        ).scalar_one_or_none()
        if asset is None or version is None:
            raise NotFound()
        if purpose is UrlPurpose.DOWNLOAD:
            # The full-resolution file of a studio project linked to an unpaid client video (Phase 4).
            await require_final_file(
                uow, principal, project, purpose=FinalFilePurpose.DOWNLOAD, now=self._clock.now()
            )
        return await self._media_urls.issue(
            uow,
            principal,
            asset=asset,
            version=version,
            purpose=purpose,
            filename=output_filename(project.title, version.version_number),
        )

    async def _views(
        self,
        session: AsyncSession,
        project: CreativeProject,
        rows: Sequence[tuple[AssetVersion, RenderJob, int]],
    ) -> builtins.list[VersionView]:
        if not rows:
            return []
        names = await user_names(session, {render.requested_by for _, render, _ in rows})
        current = await session.scalar(
            select(Asset.current_version_id).where(Asset.id == project.output_asset_id)
        )
        return [
            VersionView(
                id=version.id,
                project_id=project.id,
                asset_id=version.asset_id,
                version_number=version.version_number,
                render_id=render.id,
                storyboard_id=render.storyboard_id,
                storyboard_version=storyboard_number,
                profile=render.profile,
                size_bytes=version.size_bytes,
                duration_s=version.duration_seconds,
                display_width=version.display_width,
                display_height=version.display_height,
                has_audio=version.has_audio,
                approved=version.id == project.approved_version_id,
                latest=version.id == current,
                requested_by_id=render.requested_by,
                requested_by_name=names.get(render.requested_by, ""),
                created_at=version.created_at,
                thumbnail=self._media_urls.thumbnail(version),
            )
            for version, render, storyboard_number in rows
        ]


def _versions(project: CreativeProject) -> Select[AssetVersion, RenderJob, int]:
    """The versions of the project's output with the render that made each and its storyboard's number."""
    return (
        select(AssetVersion, RenderJob, Storyboard.version_number)
        .join(RenderJob, RenderJob.id == AssetVersion.render_job_id)
        .join(Storyboard, Storyboard.id == RenderJob.storyboard_id)
        .where(AssetVersion.asset_id == project.output_asset_id, RenderJob.project_id == project.id)
    )


async def _inputs(
    session: AsyncSession, version_id: uuid.UUID, spec: dict[str, Any]
) -> builtins.list[VersionInputView]:
    rows = (
        await session.execute(
            select(VersionInput, Asset, AssetVersion.version_number)
            .join(Asset, Asset.id == VersionInput.input_asset_id)
            .join(AssetVersion, AssetVersion.id == VersionInput.input_version_id)
            .where(VersionInput.output_version_id == version_id)
        )
    ).all()
    try:
        used = input_versions(StoryboardSpec.model_validate(spec))
    except ValidationError:  # a stored storyboard was valid when written; by id should the rules tighten
        used = []
    first_use = {version: index for index, version in enumerate(used)}

    def order(row: Any) -> tuple[int, str]:
        recorded: VersionInput = row[0]
        return first_use.get(recorded.input_version_id, len(first_use)), str(recorded.input_version_id)

    return [
        VersionInputView(
            asset_id=asset.id,
            asset_title=asset.title,
            version_id=recorded.input_version_id,
            version_number=number,
            kind=recorded.input_kind,
            source=recorded.source_at_render,
            license_note=recorded.license_note_at_render,
            rights_status=asset.rights_status,
            archived=asset.archived_at is not None,
        )
        for recorded, asset, number in sorted(rows, key=order)
    ]


__all__ = [
    "VersionDetail",
    "VersionInputView",
    "VersionPage",
    "VersionService",
    "VersionView",
    "output_filename",
]
