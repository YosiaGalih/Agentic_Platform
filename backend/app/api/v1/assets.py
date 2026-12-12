"""Asset library: upload intents (``Idempotency-Key`` required) and their completion."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Response

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.schemas import AssetOut, AssetVersionOut, UploadIntentCreate, UploadIntentOut, UserRef
from app.domains.assets.uploads import NewUpload, UploadIntentView, UploadSource
from app.domains.assets.views import AssetView
from app.domains.media.declarations import MediaKind

router = APIRouter(prefix="/assets", tags=["assets"])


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
            )
            if latest is not None
            else None
        ),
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
