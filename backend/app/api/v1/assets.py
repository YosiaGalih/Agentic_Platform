"""Asset library: upload intents (``Idempotency-Key`` required) and their completion; browsing, metadata,
archiving and rights decisions; signed media URLs (docs/phase-2/DESIGN.md sections 5.5, 5.6 and 14)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Query, Response

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.schemas import (
    AssetArchive,
    AssetKindName,
    AssetOut,
    AssetPageOut,
    AssetStatusName,
    AssetUpdate,
    AssetVersionOut,
    OriginalUrlIn,
    PreviewVariantName,
    RightsDecisionIn,
    SignedUrlOut,
    UploadIntentCreate,
    UploadIntentOut,
    UserRef,
)
from app.domains.assets.library import AssetFilter, RightsDecision
from app.domains.assets.media_urls import PreviewVariant, UrlPurpose
from app.domains.assets.uploads import NewUpload, UploadIntentView, UploadSource
from app.domains.assets.views import AssetView, SignedUrl
from app.domains.media.declarations import MediaKind

router = APIRouter(prefix="/assets", tags=["assets"])


def signed_url_out(signed: SignedUrl) -> SignedUrlOut:
    return SignedUrlOut(
        url=signed.url, expires_at=signed.expires_at, expires_in_seconds=signed.expires_in_seconds
    )


def asset_out(asset: AssetView) -> AssetOut:
    latest = asset.latest_version
    return AssetOut(
        id=asset.id,
        business_unit_id=asset.business_unit_id,
        kind=asset.kind,
        title=asset.title,
        description=asset.description,
        tags=asset.tags,
        status=asset.status,
        source=asset.source,
        license_note=asset.license_note,
        rights_status=asset.rights_status,
        rights_decided_by=(
            UserRef(id=asset.rights_decided_by_id, display_name=asset.rights_decided_by_name or "")
            if asset.rights_decided_by_id is not None
            else None
        ),
        rights_decided_at=asset.rights_decided_at,
        rights_note=asset.rights_note,
        bound_project_id=asset.bound_project_id,
        original_filename=asset.original_filename,
        created_by=(
            UserRef(id=asset.created_by_id, display_name=asset.created_by_name or "")
            if asset.created_by_id is not None
            else None
        ),
        created_at=asset.created_at,
        updated_at=asset.updated_at,
        archived_at=asset.archived_at,
        version=asset.version,
        latest_version=(
            AssetVersionOut(
                id=latest.id,
                version_number=latest.version_number,
                scan_status=latest.scan_status,
                reason_code=latest.reason_code,
                mime_type=latest.mime_type,
                size_bytes=latest.size_bytes,
                created_at=latest.created_at,
                processed_at=latest.processed_at,
                duration_seconds=latest.duration_seconds,
                display_width=latest.display_width,
                display_height=latest.display_height,
                has_audio=latest.has_audio,
                warnings=list(latest.warnings),
            )
            if latest is not None
            else None
        ),
        thumbnail=signed_url_out(asset.thumbnail) if asset.thumbnail is not None else None,
    )


def upload_intent_out(intent: UploadIntentView) -> UploadIntentOut:
    return UploadIntentOut(
        id=intent.id,
        business_unit_id=intent.business_unit_id,
        kind=intent.kind,
        status=intent.status,
        filename=intent.filename,
        mime_type=intent.mime_type,
        size_bytes=intent.size_bytes,
        upload_url=intent.upload_url,
        method="PUT",
        # The signed headers: storage refuses a PUT with another Content-Type (or length).
        headers={"Content-Type": intent.mime_type},
        upload_url_expires_at=intent.upload_url_expires_at,
        expires_at=intent.expires_at,
        created_at=intent.created_at,
    )


@router.post("/upload-intents", status_code=201, response_model=UploadIntentOut)
async def create_upload_intent(
    body: UploadIntentCreate,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)],
) -> UploadIntentOut:
    created = await services.uploads.create_intent(
        uow,
        principal,
        NewUpload(
            business_unit_id=body.business_unit_id,
            kind=MediaKind(body.kind),
            filename=body.filename,
            mime_type=body.mime_type,
            size_bytes=body.size_bytes,
            sha256=body.sha256,
            title=body.title,
            source=UploadSource(body.source),
            license_note=body.license_note,
            project_id=body.project_id,
            idempotency_key=idempotency_key,
        ),
    )
    await uow.commit()
    if created.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return upload_intent_out(created.intent)


@router.post("/upload-intents/{intent_id}/complete", response_model=AssetOut)
async def complete_upload(
    intent_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> AssetOut:
    asset = await services.uploads.complete(uow, principal, intent_id)
    await uow.commit()
    return asset_out(asset)


# ---------------------------------------------------------------------- library
@router.get("", response_model=AssetPageOut)
async def list_assets(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    kind: AssetKindName | None = None,
    status: AssetStatusName | None = None,
    q: Annotated[str | None, Query(max_length=400)] = None,
    include_archived: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> AssetPageOut:
    page = await services.asset_library.list_assets(
        uow,
        principal,
        filters=AssetFilter(
            business_unit_id=business_unit_id,
            kind=kind,
            status=status,
            query=q,
            include_archived=include_archived,
        ),
        limit=limit,
        cursor=cursor,
    )
    return AssetPageOut(items=[asset_out(a) for a in page.items], next_cursor=page.next_cursor)


@router.get("/{asset_id}", response_model=AssetOut)
async def get_asset(
    asset_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> AssetOut:
    return asset_out(await services.asset_library.get_asset(uow, principal, asset_id))


@router.patch("/{asset_id}", response_model=AssetOut)
async def update_asset(
    asset_id: uuid.UUID, body: AssetUpdate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> AssetOut:
    fields = body.model_fields_set - {"expected_version"}
    asset = await services.asset_library.update_metadata(
        uow,
        principal,
        asset_id,
        expected_version=body.expected_version,
        changes={name: getattr(body, name) for name in fields},
    )
    await uow.commit()
    return asset_out(asset)


@router.post("/{asset_id}/archive", response_model=AssetOut)
async def archive_asset(
    asset_id: uuid.UUID, body: AssetArchive, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> AssetOut:
    asset = await services.asset_library.archive(uow, principal, asset_id, reason=body.reason)
    await uow.commit()
    return asset_out(asset)


@router.post("/{asset_id}/rights", response_model=AssetOut)
async def decide_asset_rights(
    asset_id: uuid.UUID,
    body: RightsDecisionIn,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> AssetOut:
    asset = await services.asset_library.decide_rights(
        uow,
        principal,
        asset_id,
        decision=RightsDecision(body.decision),
        note=body.note,
        expected_version=body.expected_version,
    )
    await uow.commit()
    return asset_out(asset)


# ---------------------------------------------------------------------- media URLs
@router.get("/{asset_id}/preview-url", response_model=SignedUrlOut)
async def preview_url(
    asset_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    variant: PreviewVariantName = "preview",
) -> SignedUrlOut:
    signed = await services.media_urls.preview_url(uow, principal, asset_id, PreviewVariant(variant))
    return signed_url_out(signed)


@router.post("/{asset_id}/original-url", response_model=SignedUrlOut)
async def original_url(
    asset_id: uuid.UUID, body: OriginalUrlIn, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> SignedUrlOut:
    signed = await services.media_urls.original_url(uow, principal, asset_id, UrlPurpose(body.purpose))
    await uow.commit()  # the audit event of the issued URL
    return signed_url_out(signed)
