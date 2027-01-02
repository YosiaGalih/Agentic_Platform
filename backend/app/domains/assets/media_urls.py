"""Signed GET URLs for asset media (docs/phase-2/DESIGN.md section 5.6).

* Thumbnails and 480p previews need ``assets.read`` and are neither rate limited nor audited per URL.
* Full-resolution files (an upload's original, a render output) need their own permission
  (``assets.download_original``, ``creative.read``), take one unit of the per-user hourly quota (Redis; no
  URL without it) and are audited as ``asset.media_url_issued`` with the version and purpose, never the URL.
* A client video's watermarked preview (``client_preview_url``) takes the same quota; its caller
  (``app.domains.clients.previews``) checks ``clients.previews.download`` and audits it.
* So does an automatic video (``made_video_url``); its caller (``app.domains.video.projects``) checks
  ``stock.read`` and audits it as ``stock.video.watch_url_issued``.
* And the file of a publication (``publication_url``); its caller (``app.domains.publishing.publications``)
  checks who may have it and audits it as ``publication.file_url_issued``.
* Every URL is signed for one GET of one object for ``signed_url_ttl_seconds`` (5 minutes). The response type
  is the MIME type the upload was validated as (or the fixed type of a derivative), and the disposition
  header is built by ``content_disposition`` whatever the stored file name contains.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from enum import StrEnum

from app.core.clock import Clock
from app.core.config import Settings
from app.core.errors import Conflict, PermissionDenied, RateLimited, ServiceUnavailable
from app.core.logging import get_logger
from app.core.ratelimit import RateLimiter, RateLimiterUnavailable
from app.domains.assets.views import SignedUrl, current_version, visible_asset
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.infrastructure.models import Asset, AssetVersion
from app.infrastructure.storage import BUCKETS, Disposition, ObjectStorage

log = get_logger("kbt.assets.media_urls")

_RATE_BUCKET = "media_urls"
_RATE_WINDOW_SECONDS = 3600
_THUMBNAIL_TYPE = "image/jpeg"  # written by the sandbox (app.media_sandbox.derivatives)
_PREVIEW_TYPE = "video/mp4"


class PreviewVariant(StrEnum):
    THUMBNAIL = "thumbnail"
    PREVIEW = "preview"


class UrlPurpose(StrEnum):
    PLAY = "PLAY"  # inline, in the browser's player
    DOWNLOAD = "DOWNLOAD"  # attachment


class FullResolution(StrEnum):
    ORIGINAL = "ORIGINAL"  # an uploaded file as it was accepted
    RENDER_OUTPUT = "RENDER_OUTPUT"  # a render's output file (served from creative projects, Task 12)


_PERMISSION = {
    FullResolution.ORIGINAL: Permission.ASSETS_DOWNLOAD_ORIGINAL,
    FullResolution.RENDER_OUTPUT: Permission.CREATIVE_READ,
}


def full_resolution_permission(asset: Asset) -> Permission:
    """What a person needs to open the file itself, not a preview of it."""
    kind = FullResolution.RENDER_OUTPUT if asset.kind == "RENDER_OUTPUT" else FullResolution.ORIGINAL
    return _PERMISSION[kind]


def _disposition(purpose: UrlPurpose) -> Disposition:
    return "inline" if purpose is UrlPurpose.PLAY else "attachment"


def _not_ready() -> Conflict:
    return Conflict("The file is not ready yet.", code="ASSET_NOT_READY")


class MediaUrlService:
    def __init__(
        self,
        *,
        authorizer: Authorizer,
        storage: ObjectStorage,
        clock: Clock,
        settings: Settings,
        limiter: RateLimiter,
    ) -> None:
        self._authorizer = authorizer
        self._storage = storage
        self._clock = clock
        self._settings = settings
        self._limiter = limiter

    # ------------------------------------------------------------------ derivatives (assets.read)
    def thumbnail(self, version: AssetVersion | None) -> SignedUrl | None:
        """A thumbnail URL for a clean version that has one; None otherwise (audio, not ready)."""
        if version is None or version.scan_status != "CLEAN" or version.thumbnail_key is None:
            return None
        return self._sign(version.thumbnail_key, _THUMBNAIL_TYPE, "inline", None)

    async def preview_url(
        self, uow: UnitOfWork, principal: Principal, asset_id: uuid.UUID, variant: PreviewVariant
    ) -> SignedUrl:
        asset = await visible_asset(
            uow.session, principal, asset_id, authorizer=self._authorizer, action="asset.preview_url.issue"
        )
        version = await current_version(uow.session, asset)
        if version is None or version.scan_status != "CLEAN":
            raise _not_ready()
        if variant is PreviewVariant.THUMBNAIL:
            key, content_type = version.thumbnail_key, _THUMBNAIL_TYPE
        else:
            key, content_type = version.preview_key, _PREVIEW_TYPE
        if key is None:  # audio has no derivatives; an image has no preview
            raise Conflict("This asset has no such preview.", code="VARIANT_NOT_AVAILABLE")
        return self._sign(key, content_type, "inline", None)

    # ------------------------------------------------------------------ full resolution (audited)
    async def original_url(
        self, uow: UnitOfWork, principal: Principal, asset_id: uuid.UUID, purpose: UrlPurpose
    ) -> SignedUrl:
        """The uploaded file of an asset in the library."""
        asset = await visible_asset(
            uow.session, principal, asset_id, authorizer=self._authorizer, action="asset.media_url.issue"
        )
        if asset.kind == "RENDER_OUTPUT":
            raise Conflict("A render output is played from its creative project.", code="NOT_AN_UPLOAD")
        version = await current_version(uow.session, asset)
        return await self.issue(uow, principal, asset=asset, version=version, purpose=purpose)

    async def issue(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        asset: Asset,
        version: AssetVersion | None,
        purpose: UrlPurpose,
        filename: str | None = None,
    ) -> SignedUrl:
        """A full-resolution URL for ``version`` of ``asset``, which the caller found readable. Checks, in
        order: that the version is one of the asset's, the permission for what the asset is (an upload's
        original or a render output; denials audited), that the version is clean, the hourly quota; then signs
        and records ``asset.media_url_issued`` in ``uow``. The browser saves the file as ``filename``, by
        default the name it was uploaded with (a render output has none)."""
        if version is not None and version.asset_id != asset.id:
            # A caller's bug, not a client's request: an internal error, and no URL.
            raise RuntimeError("the version is not a version of the asset")
        kind = FullResolution.RENDER_OUTPUT if asset.kind == "RENDER_OUTPUT" else FullResolution.ORIGINAL
        permission = _PERMISSION[kind]
        if not principal.can_in_business_unit(permission, asset.business_unit_id):
            raise await self._authorizer.deny(
                principal,
                action="asset.media_url.issue",
                reason="permission_denied",
                error=PermissionDenied(),
                permission=permission,
                business_unit_id=asset.business_unit_id,
                resource_type="asset",
                resource_id=str(asset.id),
            )
        if version is None or version.scan_status != "CLEAN" or version.storage_key is None:
            raise _not_ready()
        await self._take_quota(principal)
        name = filename if filename is not None else asset.original_filename
        signed = self._sign(version.storage_key, version.mime_type, _disposition(purpose), name)
        uow.record(
            AuditEvent(
                action="asset.media_url_issued",
                resource_type="asset",
                resource_id=str(asset.id),
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                business_unit_id=asset.business_unit_id,
                # Who, which version, what for. Never the URL or its signature (a bearer secret).
                metadata={"version_id": str(version.id), "purpose": purpose.value, "kind": kind.value},
            )
        )
        return signed

    # ------------------------------------------------------------------ delivery links (no principal)
    def delivery_url(self, version: AssetVersion, filename: str) -> SignedUrl:
        """A render output saved as ``filename``, for a redeemed delivery link
        (``app.domains.delivery.redeem``). The caller has checked the link, that ``version`` is the one the
        project approved and the rights of its inputs, applies the links' own rate limits and audits the
        redeem. No other caller may use it: there is no permission check here."""
        if version.scan_status != "CLEAN" or version.storage_key is None:
            raise _not_ready()
        return self._sign(version.storage_key, version.mime_type, "attachment", filename)

    # ------------------------------------------------------------------ client previews (caller audits)
    async def client_preview_url(self, principal: Principal, *, key: str, filename: str) -> SignedUrl:
        """A watermarked client preview saved as ``filename`` (``app.domains.clients.previews``). The caller
        has checked ``clients.previews.download`` and that the preview is READY, and audits the URL. The URL
        takes one unit of the principal's hourly quota, like every full-resolution file."""
        await self._take_quota(principal)
        return self._sign(key, _PREVIEW_TYPE, "attachment", filename)

    async def client_document_url(
        self, principal: Principal, *, key: str, content_type: str, filename: str
    ) -> SignedUrl:
        """A clean client proof (payment, withholding, acceptance) saved as ``filename``
        (``app.domains.clients.proofs``). The caller has checked who may have it and that it is CLEAN, and
        audits the URL; it takes one unit of the hourly quota like every original file."""
        await self._take_quota(principal)
        return self._sign(key, content_type, "attachment", filename)

    async def publication_url(
        self, principal: Principal, *, key: str, content_type: str, purpose: UrlPurpose, filename: str
    ) -> SignedUrl:
        """Exactly one file of a publication: its video, or the copy of its photo. The caller has checked that
        the person may watch or upload it, and audits the URL; it takes one unit of the hourly quota."""
        await self._take_quota(principal)
        return self._sign(key, content_type, _disposition(purpose), filename)

    async def made_video_url(self, principal: Principal, *, key: str) -> SignedUrl:
        """An automatic video (``app.domains.video``), to be watched. The caller has checked ``stock.read``
        and that the video is there, and audits the URL; it takes one unit of the hourly quota."""
        await self._take_quota(principal)
        return self._sign(key, _PREVIEW_TYPE, "inline", None)

    async def _take_quota(self, principal: Principal) -> None:
        """Full-resolution URLs per user and hour; without Redis no URL is issued (fails closed)."""
        try:
            decision = await self._limiter.hit(
                _RATE_BUCKET,
                str(principal.user_id),
                limit=self._settings.media_url_rate_limit_per_hour,
                window_seconds=_RATE_WINDOW_SECONDS,
            )
        except RateLimiterUnavailable as exc:
            log.error("media_url_rate_limiter_unavailable", error=str(exc))
            raise ServiceUnavailable() from exc
        if not decision.allowed:
            raise RateLimited(headers={"Retry-After": str(decision.retry_after_seconds)})

    def _sign(self, key: str, content_type: str, disposition: Disposition, filename: str | None) -> SignedUrl:
        ttl = self._settings.signed_url_ttl_seconds
        url = self._storage.presign_get(
            BUCKETS.media,
            key,
            expires_in=ttl,
            content_type=content_type,
            disposition=disposition,
            filename=filename,
        )
        return SignedUrl(
            url=url, expires_at=self._clock.now() + timedelta(seconds=ttl), expires_in_seconds=ttl
        )
