"""Proofs a person sends in: of a payment, of a withholding (PPh 23) and of a client's acceptance
(docs/phase-4/DESIGN.md section 5.8).

* The API takes the raw bytes (``application/octet-stream``, at most 5 MiB) and keeps only a JPEG, a PNG or a
  PDF, recognised by their magic bytes; anything with HTML or SVG markup near its start is refused (415) like
  any other type, so no proof can become a page in a browser.
* The file row is SCANNING, its storage key random (``client-documents/<unit>/<file id>``), and its bytes wait
  in ``client_document_uploads`` until the media worker's ``SCAN_DOCUMENT`` job scans them: clean bytes go to
  the private media bucket under that key, infected ones nowhere (``app.domains.media.documents``). The API is
  not on the storage network (ADR-012), so the bytes travel through PostgreSQL, as the PDFs it makes do.
* Uploading a payment or withholding proof needs ``clients.payments.record``; an acceptance proof
  ``clients.quotes.edit`` (it is recorded with the quote). A retry with the same Idempotency-Key and the same
  bytes returns the same file; other bytes are 409 ``IDEMPOTENCY_KEY_REUSED``. Audit
  ``client.document.uploaded``.
* A proof is never rendered. It is handed out only CLEAN (else 409 ``PROOF_NOT_CLEAN``), as a five-minute
  signed attachment URL, to its uploader and to whoever holds ``clients.payments.verify`` in its unit (an
  audited 403 for any other reader). The URL takes one unit of the hourly quota of original files and is
  audited ``client.document.downloaded``, without the URL. The PDFs the API makes are not proofs: their ids
  are 404 here.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import (
    Conflict,
    FieldError,
    NotFound,
    PayloadTooLarge,
    RateLimited,
    ServiceUnavailable,
    UnsupportedMediaType,
    ValidationFailed,
)
from app.core.logging import get_logger
from app.core.ratelimit import RateLimiter, RateLimiterUnavailable
from app.domains.agents.canonical import payload_hash
from app.domains.assets.media_urls import MediaUrlService
from app.domains.assets.uploads import IDEMPOTENCY_KEY
from app.domains.assets.views import SignedUrl, user_names
from app.domains.audit.service import ActorType, AuditEvent, Outcome
from app.domains.audit.unit_of_work import UnitOfWork
from app.domains.clients.units import require_client_unit, require_permission, visible
from app.domains.identity.authz import Authorizer
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.media.jobs import MediaJobKind, enqueue_media_job
from app.domains.media.magic import has_markup, sniff
from app.infrastructure.models import ClientDocumentFile, ClientDocumentUpload

PROOF_MAX_BYTES = 5 * 1024 * 1024
_RATE_BUCKET = "client_proof_uploads"
_RATE_WINDOW_SECONDS = 3600

log = get_logger("kbt.clients.proofs")
RESOURCE_TYPE = "client_document_file"


class ProofPurpose(StrEnum):
    PAYMENT_PROOF = "PAYMENT_PROOF"
    WITHHOLDING_PROOF = "WITHHOLDING_PROOF"
    ACCEPTANCE_PROOF = "ACCEPTANCE_PROOF"


class ScanStatus(StrEnum):
    SCANNING = "SCANNING"
    CLEAN = "CLEAN"
    INFECTED = "INFECTED"
    REJECTED = "REJECTED"  # the scan job died, or the file is beyond what the scanner reads


UPLOAD_PERMISSION: dict[ProofPurpose, Permission] = {
    ProofPurpose.PAYMENT_PROOF: Permission.CLIENTS_PAYMENTS_RECORD,
    ProofPurpose.WITHHOLDING_PROOF: Permission.CLIENTS_PAYMENTS_RECORD,
    ProofPurpose.ACCEPTANCE_PROOF: Permission.CLIENTS_QUOTES_EDIT,
}
PROOF_PURPOSES = frozenset(purpose.value for purpose in ProofPurpose)
_EXTENSIONS = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg"}


@dataclass(frozen=True, slots=True)
class ProofView:
    id: uuid.UUID
    business_unit_id: uuid.UUID
    purpose: str
    mime_type: str
    size_bytes: int
    sha256: str
    scan_status: str
    scanned_at: datetime | None
    uploaded_by_id: uuid.UUID
    uploaded_by_name: str | None
    created_at: datetime


def document_type(head: bytes) -> str | None:
    """The MIME type of a proof from its first bytes; None for anything else, markup included."""
    if has_markup(head):
        return None
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    return {"png": "image/png", "jpeg": "image/jpeg"}.get(sniff(head) or "")


def proof_key(business_unit_id: uuid.UUID, file_id: uuid.UUID) -> str:
    return f"client-documents/{business_unit_id}/{file_id}"


def proof_filename(file: ClientDocumentFile) -> str:
    """The name a saved proof gets: its purpose and id, never the name the uploader's file had."""
    return f"{file.purpose}-{str(file.id)[:8]}.{_EXTENSIONS[file.mime_type]}"


async def proof_views(session: AsyncSession, files: list[ClientDocumentFile]) -> list[ProofView]:
    names = await user_names(session, {file.uploaded_by for file in files})
    return [
        ProofView(
            id=file.id,
            business_unit_id=file.business_unit_id,
            purpose=file.purpose,
            mime_type=file.mime_type,
            size_bytes=file.size_bytes,
            sha256=file.sha256,
            scan_status=file.scan_status,
            scanned_at=file.scanned_at,
            uploaded_by_id=file.uploaded_by,
            uploaded_by_name=names.get(file.uploaded_by),
            created_at=file.created_at,
        )
        for file in files
    ]


def _event(
    principal: Principal, file: ClientDocumentFile, action: str, metadata: dict[str, Any]
) -> AuditEvent:
    return AuditEvent(
        action=action,
        resource_type=RESOURCE_TYPE,
        resource_id=str(file.id),
        outcome=Outcome.SUCCESS,
        actor_type=ActorType.USER,
        actor_user_id=principal.user_id,
        actor_session_id=principal.session.id,
        business_unit_id=file.business_unit_id,
        metadata=metadata,
    )


def _key_reused() -> Conflict:
    return Conflict("This Idempotency-Key was used for a different request.", code="IDEMPOTENCY_KEY_REUSED")


class ProofService:
    def __init__(
        self,
        *,
        authorizer: Authorizer,
        clock: Clock,
        media_urls: MediaUrlService,
        limiter: RateLimiter,
        uploads_per_hour: int,
    ) -> None:
        self._authorizer = authorizer
        self._clock = clock
        self._media_urls = media_urls
        self._limiter = limiter
        self._uploads_per_hour = uploads_per_hour

    # ------------------------------------------------------------------ upload
    async def upload(
        self,
        uow: UnitOfWork,
        principal: Principal,
        *,
        business_unit_id: uuid.UUID,
        purpose: ProofPurpose,
        body: bytes,
        idempotency_key: str,
    ) -> ProofView:
        """Key (400) → permission and unit (403, 409) → body (400, 413, 415) → replay → hourly quota (429, 503
        without Redis) → file, bytes, job. A replay stores nothing and takes no quota."""
        action = "client.document.upload"
        if not IDEMPOTENCY_KEY.match(idempotency_key):
            raise ValidationFailed(field_errors=[FieldError(field="Idempotency-Key", code="invalid")])
        await self._authorizer.units_for(
            principal, UPLOAD_PERMISSION[purpose], business_unit_id, action=action
        )
        session = uow.session
        await require_client_unit(session, business_unit_id)
        if not body:
            raise ValidationFailed(field_errors=[FieldError(field="file", code="required")])
        if len(body) > PROOF_MAX_BYTES:
            raise PayloadTooLarge()
        mime_type = document_type(body[:4096])
        if mime_type is None:
            raise UnsupportedMediaType("A proof is a JPEG, PNG or PDF file.")
        sha256 = hashlib.sha256(body).hexdigest()
        fingerprint = payload_hash(
            {"business_unit_id": str(business_unit_id), "purpose": purpose.value, "sha256": sha256}
        )
        replay = await self._replay(session, principal, idempotency_key, fingerprint)
        if replay is not None:
            return replay
        await self._take_quota(principal)
        now = self._clock.now()
        file_id = uuid.uuid4()
        file = ClientDocumentFile(
            id=file_id,
            business_unit_id=business_unit_id,
            purpose=purpose.value,
            storage_key=proof_key(business_unit_id, file_id),
            mime_type=mime_type,
            sha256=sha256,
            size_bytes=len(body),
            scan_status=ScanStatus.SCANNING.value,
            scanned_at=None,
            uploaded_by=principal.user_id,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            created_at=now,
            updated_at=now,
        )
        try:
            async with session.begin_nested():
                session.add(file)
                await session.flush()
        except IntegrityError:
            # The same key committed by a concurrent request.
            replay = await self._replay(session, principal, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            raise
        # A Core insert: the bytes never sit in the session's identity map.
        await session.execute(
            insert(ClientDocumentUpload).values(
                file_id=file.id, business_unit_id=business_unit_id, content=body, created_at=now
            )
        )
        await enqueue_media_job(
            session,
            kind=MediaJobKind.SCAN_DOCUMENT,
            business_unit_id=business_unit_id,
            target_id=file.id,
            now=now,
        )
        uow.record(
            _event(
                principal,
                file,
                "client.document.uploaded",
                {"purpose": purpose.value, "mime_type": mime_type, "size_bytes": len(body), "sha256": sha256},
            )
        )
        return (await proof_views(session, [file]))[0]

    async def _take_quota(self, principal: Principal) -> None:
        """Proofs stored per person and hour: each is up to 5 MiB in PostgreSQL until its scan. Fails
        closed."""
        try:
            decision = await self._limiter.hit(
                _RATE_BUCKET,
                str(principal.user_id),
                limit=self._uploads_per_hour,
                window_seconds=_RATE_WINDOW_SECONDS,
            )
        except RateLimiterUnavailable as exc:
            log.error("proof_rate_limiter_unavailable", error=str(exc))
            raise ServiceUnavailable() from exc
        if not decision.allowed:
            raise RateLimited(headers={"Retry-After": str(decision.retry_after_seconds)})

    # ------------------------------------------------------------------ download
    async def download_url(self, uow: UnitOfWork, principal: Principal, file_id: uuid.UUID) -> SignedUrl:
        action = "client.document.download_url"
        session = uow.session
        file = await visible(
            session,
            principal,
            ClientDocumentFile,
            file_id,
            Permission.CLIENTS_READ,
            authorizer=self._authorizer,
            action=action,
        )
        if file.purpose not in PROOF_PURPOSES or file.storage_key is None:
            raise NotFound()  # a PDF the API made is read through its quote, invoice or receipt
        if file.uploaded_by != principal.user_id:
            await require_permission(
                principal,
                file,
                Permission.CLIENTS_PAYMENTS_VERIFY,
                resource_type=RESOURCE_TYPE,
                authorizer=self._authorizer,
                action=action,
            )
        if file.scan_status != ScanStatus.CLEAN.value:
            raise Conflict("The file has not passed its scan.", code="PROOF_NOT_CLEAN")
        signed = await self._media_urls.client_document_url(
            principal, key=file.storage_key, content_type=file.mime_type, filename=proof_filename(file)
        )
        # The purpose only: never the URL or its signature (a bearer secret).
        uow.record(_event(principal, file, "client.document.downloaded", {"purpose": file.purpose}))
        return signed

    @staticmethod
    async def _replay(
        session: AsyncSession, principal: Principal, idempotency_key: str, fingerprint: str
    ) -> ProofView | None:
        existing = (
            await session.execute(
                select(ClientDocumentFile)
                .where(
                    ClientDocumentFile.uploaded_by == principal.user_id,
                    ClientDocumentFile.idempotency_key == idempotency_key,
                )
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if existing is None:
            return None
        if existing.request_fingerprint != fingerprint:
            raise _key_reused()
        return (await proof_views(session, [existing]))[0]
