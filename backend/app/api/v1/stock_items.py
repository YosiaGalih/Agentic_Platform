"""Stock items: clips of a Stock Video unit, their content facts and rights gate (docs/phase-3/DESIGN.md
sections 5.2, 5.5 and 11)."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.schemas import UserRef
from app.api.v1.stock_schemas import (
    ItemStatusName,
    PlatformKeyName,
    StockChecklistItemOut,
    StockChecklistOut,
    StockContentFactsOut,
    StockItemArchive,
    StockItemCreate,
    StockItemDetailOut,
    StockItemFactsUpdate,
    StockItemOut,
    StockItemPageOut,
    StockItemRoyaltyOut,
    StockItemTaskLink,
    StockMetadataCreate,
    StockMetadataVersionOut,
    StockMetadataVersionPageOut,
    StockTechnicalFactsOut,
    StockTimelineEntryOut,
)
from app.domains.stock.checklist import DISCLAIMER
from app.domains.stock.items import FactsIn, ItemDetail, ItemView
from app.domains.stock.metadata import ItemChecklist, MetadataIn, MetadataVersionView
from app.domains.stock.rules.base import PlatformKey

router = APIRouter(prefix="/stock/items", tags=["stock"])


def _user(user_id: uuid.UUID | None, name: str | None) -> UserRef | None:
    return None if user_id is None else UserRef(id=user_id, display_name=name or "")


def _item_fields(item: ItemView) -> dict[str, Any]:
    technical, content = item.technical, item.content
    return {
        "id": item.id,
        "business_unit_id": item.business_unit_id,
        "asset_id": item.asset_id,
        "asset_version_id": item.asset_version_id,
        "asset_title": item.asset_title,
        "asset_version_number": item.asset_version_number,
        "origin": item.origin,
        "project_id": item.project_id,
        "idea_id": item.idea_id,
        "task_id": item.task_id,
        "status": item.status,
        "technical": StockTechnicalFactsOut(
            duration_seconds=None
            if technical.duration_seconds is None
            else float(technical.duration_seconds),
            width=technical.width,
            height=technical.height,
            fps=None if technical.fps is None else float(technical.fps),
            video_codec=technical.video_codec,
            has_audio=technical.has_audio,
            hdr=technical.hdr,
            size_bytes=technical.size_bytes,
            extension=technical.extension,
        ),
        "content": StockContentFactsOut(
            has_identifiable_people=content.has_people,
            has_identifiable_property=content.has_property,
            release_names=list(content.release_names),
            content_note=content.content_note,
            ai_generated=content.ai_generated,
            ai_generated_derived=content.ai_generated_derived,
            ai_tool=content.ai_tool,
            updated_by=_user(content.updated_by_id, content.updated_by_name),
            updated_at=content.updated_at,
        ),
        "current_metadata_version_id": item.current_metadata_version_id,
        "created_by": UserRef(id=item.created_by_id, display_name=item.created_by_name),
        "created_at": item.created_at,
        "updated_at": item.updated_at,
        "archived_by": _user(item.archived_by_id, item.archived_by_name),
        "archived_at": item.archived_at,
        "version": item.version,
    }


def item_out(item: ItemView) -> StockItemOut:
    return StockItemOut(**_item_fields(item))


def item_detail_out(detail: ItemDetail) -> StockItemDetailOut:
    return StockItemDetailOut(
        **_item_fields(detail.item),
        rights_blocks=[block.value for block in detail.rights_blocks],
        timeline=[
            StockTimelineEntryOut(
                at=entry.at,
                event=entry.event.value,
                by=_user(entry.by_id, entry.by_name),
                ref_id=entry.ref_id,
                params=entry.params,
            )
            for entry in detail.timeline
        ],
        royalties=None
        if detail.royalties is None
        else [
            StockItemRoyaltyOut(
                currency=total.currency,
                gross=total.gross,
                withholding=total.withholding,
                net=total.net,
                units=total.units,
                lines=total.lines,
            )
            for total in detail.royalties
        ],
    )


@router.get("", response_model=StockItemPageOut)
async def list_items(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    status: ItemStatusName | None = None,
    idea_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> StockItemPageOut:
    page = await services.stock_items.list(
        uow,
        principal,
        business_unit_id=business_unit_id,
        status=status,
        idea_id=idea_id,
        limit=limit,
        cursor=cursor,
    )
    return StockItemPageOut(items=[item_out(item) for item in page.items], next_cursor=page.next_cursor)


@router.post("", status_code=201, response_model=StockItemDetailOut)
async def create_item(
    body: StockItemCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> StockItemDetailOut:
    """Make an item from a clean video version. 409: ``ITEM_EXISTS``, ``NOT_A_VIDEO``, ``ASSET_NOT_READY``,
    ``VERSION_NOT_CURRENT``, ``ASSET_ARCHIVED``, ``NOT_FOR_STOCK``, ``SIMULATED_ONLY``,
    ``RENDER_NOT_APPROVED``, ``IDEA_NOT_OPEN``,
    ``NOT_A_STOCK_UNIT``."""
    detail = await services.stock_items.create(
        uow, principal, asset_version_id=body.asset_version_id, idea_id=body.idea_id, task_id=body.task_id
    )
    await uow.commit()
    return item_detail_out(detail)


@router.get("/{item_id}", response_model=StockItemDetailOut)
async def get_item(
    item_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> StockItemDetailOut:
    return item_detail_out(await services.stock_items.get(uow, principal, item_id))


@router.patch("/{item_id}/facts", response_model=StockItemDetailOut)
async def update_facts(
    item_id: uuid.UUID,
    body: StockItemFactsUpdate,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> StockItemDetailOut:
    """Attest the content facts. 409: ``VERSION_CONFLICT``, ``ITEM_ARCHIVED``, ``AI_FLAG_DERIVED``."""
    detail = await services.stock_items.update_facts(
        uow,
        principal,
        item_id,
        expected_version=body.expected_version,
        facts=FactsIn(
            has_people=body.has_identifiable_people,
            has_property=body.has_identifiable_property,
            release_names=body.release_names,
            content_note=body.content_note,
            ai_generated=body.ai_generated,
            ai_tool=body.ai_tool,
        ),
    )
    await uow.commit()
    return item_detail_out(detail)


@router.put("/{item_id}/task", response_model=StockItemDetailOut)
async def link_task(
    item_id: uuid.UUID, body: StockItemTaskLink, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> StockItemDetailOut:
    """Link the item to a task of its unit (or unlink it with ``null``); an agent run of that task may
    draft the item's metadata. 404: another unit's or a missing task. 409: ``VERSION_CONFLICT``,
    ``ITEM_ARCHIVED``."""
    detail = await services.stock_items.link_task(
        uow, principal, item_id, expected_version=body.expected_version, task_id=body.task_id
    )
    await uow.commit()
    return item_detail_out(detail)


@router.post("/{item_id}/archive", response_model=StockItemDetailOut)
async def archive_item(
    item_id: uuid.UUID, body: StockItemArchive, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> StockItemDetailOut:
    """ACTIVE -> ARCHIVED. 409: ``VERSION_CONFLICT``, ``ITEM_ARCHIVED``, ``SUBMISSION_OPEN`` (an open
    submission: withdraw it, or record its marketplace outcome, first)."""
    detail = await services.stock_items.archive(
        uow, principal, item_id, expected_version=body.expected_version
    )
    await uow.commit()
    return item_detail_out(detail)


def version_out(version: MetadataVersionView) -> StockMetadataVersionOut:
    return StockMetadataVersionOut(
        id=version.id,
        item_id=version.item_id,
        business_unit_id=version.business_unit_id,
        version_number=version.version_number,
        title=version.title,
        description=version.description,
        keywords=list(version.keywords),
        categories=version.categories,
        content_hash=version.content_hash,
        author=version.author,
        created_by=_user(version.created_by_id, version.created_by_name),
        created_by_run_id=version.created_by_run_id,
        adopted_from_id=version.adopted_from_id,
        created_at=version.created_at,
        current=version.current,
    )


def checklist_out(result: ItemChecklist) -> StockChecklistOut:
    checklist = result.checklist
    return StockChecklistOut(
        platform_key=checklist.platform_key.value,
        rule_set_version=checklist.rule_set_version,
        verified_at=result.rules.verified_at,
        rules_stale=result.rules_stale,
        metadata_version_id=result.metadata_version_id,
        passed=checklist.passed,
        attestations_required=list(checklist.attestations_required),
        disclaimer=DISCLAIMER,
        items=[
            StockChecklistItemOut(
                code=entry.code,
                kind=entry.kind.value,
                result=entry.result.value,
                message_id=entry.message_id,
                message=entry.message,
                params=dict(entry.params),
            )
            for entry in checklist.items
        ],
    )


@router.get("/{item_id}/metadata-versions", response_model=StockMetadataVersionPageOut)
async def list_metadata_versions(
    item_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> StockMetadataVersionPageOut:
    """Newest first: people's versions and agents' drafts."""
    page = await services.stock_metadata.list_versions(uow, principal, item_id, limit=limit, cursor=cursor)
    return StockMetadataVersionPageOut(
        items=[version_out(v) for v in page.items], next_cursor=page.next_cursor
    )


@router.post("/{item_id}/metadata-versions", status_code=201, response_model=StockMetadataVersionOut)
async def create_metadata_version(
    item_id: uuid.UUID, body: StockMetadataCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> StockMetadataVersionOut:
    """A new version by the caller, now the item's current one. 409 ``ITEM_ARCHIVED``."""
    version = await services.stock_metadata.create_version(
        uow,
        principal,
        item_id,
        MetadataIn(
            title=body.title, description=body.description, keywords=body.keywords, categories=body.categories
        ),
    )
    await uow.commit()
    return version_out(version)


@router.post(
    "/{item_id}/metadata-versions/{version_id}/adopt", status_code=201, response_model=StockMetadataVersionOut
)
async def adopt_metadata_version(
    item_id: uuid.UUID, version_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> StockMetadataVersionOut:
    """Save an agent's draft as the caller's own new version. 409: ``ALREADY_HUMAN``, ``ITEM_ARCHIVED``."""
    version = await services.stock_metadata.adopt(uow, principal, item_id, version_id)
    await uow.commit()
    return version_out(version)


@router.get("/{item_id}/checklist", response_model=StockChecklistOut)
async def get_checklist(
    item_id: uuid.UUID, platform: PlatformKeyName, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> StockChecklistOut:
    """The item's checklist for one marketplace, under its current rule set. A passing checklist does not
    guarantee that the marketplace accepts the clip."""
    return checklist_out(
        await services.stock_metadata.checklist(uow, principal, item_id, PlatformKey(platform))
    )
