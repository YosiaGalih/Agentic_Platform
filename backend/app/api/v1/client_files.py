"""Proofs of payment, of withholding (PPh 23) and of a client's acceptance (docs/phase-4/DESIGN.md section
5.8). A proof is sent as a raw ``application/octet-stream`` request body of at most 5 MiB (a JPEG, PNG or PDF
by its magic bytes), scanned by the media worker and handed out only when clean, as a short signed attachment
URL. Nothing here renders a proof."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Header, Request

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.assets import signed_url_out
from app.api.v1.client_schemas import DocumentFileOut, ProofPurposeName
from app.api.v1.schemas import SignedUrlOut, UserRef
from app.core.errors import UnsupportedMediaType
from app.domains.clients.proofs import ProofPurpose, ProofView

PATH = "/client-document-files"
router = APIRouter(prefix=PATH, tags=["clients"])

IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]
FILE_BODY: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "description": "The proof's bytes: a JPEG, PNG or PDF of at most 5 MiB (5,242,880 bytes).",
        "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
    }
}


def file_out(view: ProofView) -> DocumentFileOut:
    return DocumentFileOut(
        id=view.id,
        business_unit_id=view.business_unit_id,
        purpose=view.purpose,
        mime_type=view.mime_type,
        size_bytes=view.size_bytes,
        sha256=view.sha256,
        scan_status=view.scan_status,
        scanned_at=view.scanned_at,
        uploaded_by=UserRef(id=view.uploaded_by_id, display_name=view.uploaded_by_name or ""),
        created_at=view.created_at,
    )


@router.post("", response_model=DocumentFileOut, status_code=201, openapi_extra=FILE_BODY)
async def upload_proof(
    request: Request,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: IdempotencyKey,
    business_unit_id: uuid.UUID,
    purpose: ProofPurposeName,
) -> DocumentFileOut:
    """Store a proof, SCANNING until the media worker has scanned it. PAYMENT_PROOF and WITHHOLDING_PROOF need
    ``clients.payments.record``, ACCEPTANCE_PROOF ``clients.quotes.edit``, in a Client Services unit (409
    ``NOT_A_CLIENT_UNIT``). 400 field ``file`` ``required`` for an empty body; 413 ``PAYLOAD_TOO_LARGE`` above
    5 MiB; 415 ``UNSUPPORTED_MEDIA_TYPE`` for another content type or a file that is not a JPEG, PNG or PDF.
    The same Idempotency-Key with the same bytes returns the same file (409 ``IDEMPOTENCY_KEY_REUSED``
    otherwise)."""
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "application/octet-stream":
        raise UnsupportedMediaType("Send the file as an application/octet-stream request body.")
    view = await services.client_files.upload(
        uow,
        principal,
        business_unit_id=business_unit_id,
        purpose=ProofPurpose(purpose),
        body=await request.body(),
        idempotency_key=idempotency_key,
    )
    await uow.commit()
    return file_out(view)


@router.post("/{file_id}/download-url", response_model=SignedUrlOut)
async def proof_download_url(
    file_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> SignedUrlOut:
    """A 5-minute URL that saves a CLEAN proof as ``<purpose>-<id>.<ext>``, for its uploader and for holders
    of ``clients.payments.verify`` in its unit (403 for other readers). 409 ``PROOF_NOT_CLEAN`` while it is
    SCANNING, or when it is INFECTED or REJECTED. Audited; counts against the hourly URL quota."""
    signed = await services.client_files.download_url(uow, principal, file_id)
    await uow.commit()
    return signed_url_out(signed)
