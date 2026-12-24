"""Uploads (docs/phase-2/DESIGN.md sections 5.1, 5.5 and 6): an upload intent hands the browser one signed PUT
URL into the incoming bucket; completing the intent creates the asset, its first version and an INGEST job.

* The declaration (extension, MIME type, kind, size, SHA-256) is checked before any URL is signed. The URL
  signs ``Content-Length`` and the canonical ``Content-Type``, so storage refuses any other length or type.
* Creating an intent needs ``assets.upload`` in the unit and an ``Idempotency-Key``. Authorization is checked
  before an idempotent replay too, because a replay issues a fresh signed URL (for the same object, size
  and type). A new intent also takes one unit of the per-user hourly quota; replays do not.
* The API never connects to storage (it only signs), so ``complete`` cannot look at the object: the media
  worker checks presence, size and SHA-256 before anything is scanned or kept, and rejects the version
  otherwise. Storage keys are the intent's UUID, never the client's file name.
* A signed URL is a bearer secret for its lifetime: it is returned in the response body only, never logged,
  audited or stored.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.clock import Clock
from app.core.config import Settings
from app.core.errors import (
    Conflict,
    FieldError,
    NotFound,
    PermissionDenied,
    RateLimited,
    ServiceUnavailable,
    ValidationFailed,
)
from app.core.logging import get_logger
from app.core.ratelimit import RateLimiter, RateLimiterUnavailable
from app.domains.assets.views import AssetView, asset_view, load_asset_view
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.media.declarations import FileDeclaration, MediaKind, validate_declaration
from app.domains.media.jobs import MediaJobKind, enqueue_media_job
from app.infrastructure.models import Asset, AssetVersion, CreativeProject, UploadIntent
from app.infrastructure.storage import BUCKETS, ObjectStorage

log = get_logger("kbt.assets.uploads")

IDEMPOTENCY_KEY = re.compile(r"\A[A-Za-z0-9._:-]{8,100}\Z")
_RATE_BUCKET = "upload_intents"
_RATE_WINDOW_SECONDS = 3600


class UploadSource(StrEnum):
    OWN = "OWN"
    CLIENT_PROVIDED = "CLIENT_PROVIDED"
    LICENSED = "LICENSED"
    AI_GENERATED = "AI_GENERATED"


class IntentStatus(StrEnum):
    PENDING = "PENDING"
    COMPLETED = "COMPLETED"
    EXPIRED = "EXPIRED"


@dataclass(frozen=True)
class NewUpload:
    """An upload request after schema validation (title and license note are already clean text)."""

    business_unit_id: uuid.UUID
    kind: MediaKind
    filename: str
    mime_type: str
    size_bytes: int
    sha256: str
    title: str
    source: UploadSource
    license_note: str | None
    project_id: uuid.UUID | None
    idempotency_key: str


@dataclass(frozen=True)
class UploadIntentView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    kind: str
    status: str
    filename: str
    mime_type: str
    size_bytes: int
    upload_url: str
    upload_url_expires_at: datetime
    expires_at: datetime  # deadline for ``complete``
    created_at: datetime


@dataclass(frozen=True)
class CreatedIntent:
    intent: UploadIntentView
    replayed: bool


def request_fingerprint(new: NewUpload, declaration: FileDeclaration) -> str:
    """SHA-256 of the normalized request: a key reused with a different body is a conflict, while
    spellings that mean the same upload (MIME alias, case of the extension) replay the same intent."""
    payload = {
        "business_unit_id": str(new.business_unit_id),
        "kind": declaration.kind.value,
        "filename": declaration.filename,
        "mime_type": declaration.mime,
        "size_bytes": declaration.size_bytes,
        "sha256": declaration.sha256,
        "title": new.title,
        "source": new.source.value,
        "license_note": new.license_note,
        "project_id": str(new.project_id) if new.project_id else None,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class UploadService:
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

    # ------------------------------------------------------------------ create
    async def create_intent(self, uow: UnitOfWork, principal: Principal, new: NewUpload) -> CreatedIntent:
        if not IDEMPOTENCY_KEY.match(new.idempotency_key):
            raise ValidationFailed(field_errors=[FieldError(field="Idempotency-Key", code="invalid")])
        declaration = self._declaration(new)
        await self._authorizer.units_for(
            principal, Permission.ASSETS_UPLOAD, new.business_unit_id, action="asset.upload_intent.create"
        )
        fingerprint = request_fingerprint(new, declaration)
        replay = await self._replay(uow, principal, new.idempotency_key, fingerprint)
        if replay is not None:
            return replay
        if new.project_id is not None:
            await self._require_project(uow, new.business_unit_id, new.project_id)
        # Last check before the intent is written: a request refused for any other reason uses no quota.
        await self._take_quota(principal)

        now = self._clock.now()
        intent = UploadIntent(
            id=uuid.uuid4(),
            business_unit_id=new.business_unit_id,
            kind=declaration.kind.value,
            status=IntentStatus.PENDING.value,
            filename=declaration.filename,
            extension=declaration.extension,
            mime_type=declaration.mime,
            size_bytes=declaration.size_bytes,
            sha256=declaration.sha256,
            title=new.title,
            source=new.source.value,
            license_note=new.license_note,
            project_id=new.project_id,
            idempotency_key=new.idempotency_key,
            request_fingerprint=fingerprint,
            asset_id=None,
            created_by=principal.user_id,
            created_at=now,
            expires_at=now + timedelta(seconds=self._settings.upload_intent_ttl_seconds),
            completed_at=None,
            incoming_purged_at=None,
        )
        try:
            async with uow.session.begin_nested():
                uow.session.add(intent)
        except IntegrityError:
            # A concurrent request with the same key committed first: replay it (or refuse a different body).
            replay = await self._replay(uow, principal, new.idempotency_key, fingerprint)
            if replay is not None:
                return replay
            raise
        uow.record(
            AuditEvent(
                action="asset.upload_intent.created",
                resource_type="upload_intent",
                resource_id=str(intent.id),
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                business_unit_id=intent.business_unit_id,
                # No file name or title: they are user text and may name people (personal data).
                metadata={
                    "kind": intent.kind,
                    "size_bytes": intent.size_bytes,
                    "mime_type": intent.mime_type,
                    "source": intent.source,
                    "has_project": intent.project_id is not None,
                },
            )
        )
        return CreatedIntent(intent=self._intent_view(intent), replayed=False)

    def _declaration(self, new: NewUpload) -> FileDeclaration:
        project_errors: list[FieldError] = []
        if new.source is UploadSource.CLIENT_PROVIDED and new.project_id is None:
            # Client material belongs to the project it is uploaded for (section 5.5).
            project_errors.append(FieldError(field="project_id", code="required"))
        try:
            declaration = validate_declaration(
                kind=new.kind,
                filename=new.filename,
                mime_type=new.mime_type,
                size_bytes=new.size_bytes,
                sha256=new.sha256,
                limits=self._settings.media_limits,
            )
        except ValidationFailed as exc:
            raise ValidationFailed(field_errors=[*(exc.field_errors or []), *project_errors]) from None
        if project_errors:
            raise ValidationFailed(field_errors=project_errors)
        return declaration

    async def _take_quota(self, principal: Principal) -> None:
        """Signed upload URLs per user and hour; without Redis no URL is issued (fails closed)."""
        try:
            decision = await self._limiter.hit(
                _RATE_BUCKET,
                str(principal.user_id),
                limit=self._settings.upload_intents_per_user_per_hour,
                window_seconds=_RATE_WINDOW_SECONDS,
            )
        except RateLimiterUnavailable as exc:
            log.error("upload_rate_limiter_unavailable", error=str(exc))
            raise ServiceUnavailable() from exc
        if not decision.allowed:
            raise RateLimited(headers={"Retry-After": str(decision.retry_after_seconds)})

    async def _replay(
        self, uow: UnitOfWork, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> CreatedIntent | None:
        existing = (
            await uow.session.execute(
                select(UploadIntent)
                .where(
                    UploadIntent.created_by == principal.user_id,
                    UploadIntent.idempotency_key == idempotency_key,
                )
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if existing is None:
            return None
        if existing.request_fingerprint != fingerprint:
            raise Conflict(
                "This Idempotency-Key was used for a different request.", code="IDEMPOTENCY_KEY_REUSED"
            )
        if existing.status == IntentStatus.COMPLETED:
            raise Conflict("This upload is already complete.", code="UPLOAD_ALREADY_COMPLETED")
        if self._expired(existing):
            raise Conflict(
                "This upload intent has expired; start a new upload.", code="UPLOAD_INTENT_EXPIRED"
            )
        return CreatedIntent(intent=self._intent_view(existing), replayed=True)

    @staticmethod
    async def _require_project(uow: UnitOfWork, business_unit_id: uuid.UUID, project_id: uuid.UUID) -> None:
        found = (
            await uow.session.execute(
                select(CreativeProject.id).where(
                    CreativeProject.id == project_id, CreativeProject.business_unit_id == business_unit_id
                )
            )
        ).first()
        if found is None:  # another unit's project and a missing one look the same
            raise NotFound()

    def _expired(self, intent: UploadIntent) -> bool:
        return intent.status == IntentStatus.EXPIRED or self._clock.now() >= intent.expires_at

    def _intent_view(self, intent: UploadIntent) -> UploadIntentView:
        ttl = self._settings.upload_url_ttl_seconds
        url = self._storage.presign_put(
            BUCKETS.incoming,
            str(intent.id),
            size=intent.size_bytes,
            content_type=intent.mime_type,
            expires_in=ttl,
        )
        return UploadIntentView(
            id=intent.id,
            business_unit_id=intent.business_unit_id,
            kind=intent.kind,
            status=intent.status,
            filename=intent.filename,
            mime_type=intent.mime_type,
            size_bytes=intent.size_bytes,
            upload_url=url,
            upload_url_expires_at=self._clock.now() + timedelta(seconds=ttl),
            expires_at=intent.expires_at,
            created_at=intent.created_at,
        )

    # ------------------------------------------------------------------ complete
    async def complete(self, uow: UnitOfWork, principal: Principal, intent_id: uuid.UUID) -> AssetView:
        session = uow.session
        # Only the uploader may complete an intent; anyone else's (or a missing one) is "not found".
        intent = (
            await session.execute(
                select(UploadIntent)
                .where(UploadIntent.id == intent_id, UploadIntent.created_by == principal.user_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if intent is None:
            raise NotFound()
        if not principal.can_in_business_unit(Permission.ASSETS_UPLOAD, intent.business_unit_id):
            raise await self._authorizer.deny(
                principal,
                action="asset.upload.complete",
                reason="permission_denied",
                error=PermissionDenied(),
                permission=Permission.ASSETS_UPLOAD,
                business_unit_id=intent.business_unit_id,
                resource_type="upload_intent",
                resource_id=str(intent.id),
            )
        if intent.status == IntentStatus.COMPLETED and intent.asset_id is not None:
            return await load_asset_view(session, intent.asset_id)  # completing twice is harmless
        if self._expired(intent):
            raise Conflict(
                "This upload intent has expired; start a new upload.", code="UPLOAD_INTENT_EXPIRED"
            )

        now = self._clock.now()
        client_material = intent.source == UploadSource.CLIENT_PROVIDED
        asset = Asset(
            id=uuid.uuid4(),
            business_unit_id=intent.business_unit_id,
            kind=intent.kind,
            title=intent.title,
            description=None,
            tags=[],
            status="PROCESSING",
            current_version_id=None,  # set by the media worker once the version is CLEAN
            source=intent.source,
            license_note=intent.license_note,
            rights_status="UNCONFIRMED",
            rights_decided_by=None,
            rights_decided_at=None,
            rights_note=None,
            bound_project_id=intent.project_id if client_material else None,
            original_filename=intent.filename,
            created_by=principal.user_id,
            archived_at=None,
            archived_by=None,
            archive_reason=None,
            created_at=now,
            updated_at=now,
            version=1,
        )
        session.add(asset)
        await session.flush()  # the ORM models declare no foreign keys between these rows: flush in order
        version = AssetVersion(
            id=uuid.uuid4(),
            business_unit_id=intent.business_unit_id,
            asset_id=asset.id,
            version_number=1,
            provenance="UPLOAD",
            upload_intent_id=intent.id,
            render_job_id=None,
            sha256=intent.sha256,
            size_bytes=intent.size_bytes,
            mime_type=intent.mime_type,
            extension=intent.extension,
            scan_status="SCANNING",
            reason_code=None,
            probe=None,
            duration_seconds=None,
            display_width=None,
            display_height=None,
            has_audio=None,
            hdr=None,
            storage_key=None,
            thumbnail_key=None,
            preview_key=None,
            quarantine_key=None,
            scanner_engine=None,
            scanner_signatures=None,
            scanner_signature_date=None,
            ffmpeg_version=None,
            created_at=now,
            updated_at=now,
            processed_at=None,
        )
        session.add(version)
        await session.flush()
        intent.status = IntentStatus.COMPLETED.value
        intent.asset_id = asset.id
        intent.completed_at = now
        await session.flush()
        await enqueue_media_job(
            session,
            kind=MediaJobKind.INGEST,
            business_unit_id=intent.business_unit_id,
            target_id=version.id,
            now=now,
        )
        uow.record(
            AuditEvent(
                action="asset.upload.completed",
                resource_type="asset",
                resource_id=str(asset.id),
                outcome=Outcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=principal.user_id,
                actor_session_id=principal.session.id,
                business_unit_id=asset.business_unit_id,
                metadata={
                    "upload_intent_id": str(intent.id),
                    "version_id": str(version.id),
                    "kind": asset.kind,
                    "size_bytes": version.size_bytes,
                    "source": asset.source,
                },
            )
        )
        return asset_view(asset, version, {principal.user_id: principal.display_name})
