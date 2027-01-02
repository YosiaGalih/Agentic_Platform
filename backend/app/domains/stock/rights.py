"""The rights gate of a stock item (docs/phase-3/DESIGN.md section 5.5).

A clip may be offered to a marketplace only while every one of these holds, read from the asset library at the
moment of asking (never cached on the item):

* an upload: the asset's ``source`` is ``OWN`` or ``AI_GENERATED``, its rights are ``CONFIRMED`` and it is not
  archived;
* a final video of Video Otomatis: the same, its asset is always ``AI_GENERATED``;
* a render: the version's last review decision is ``APPROVE``, the output asset is not archived, and every
  recorded input is an ``OWN`` or ``AI_GENERATED`` asset whose rights are ``CONFIRMED``. An input that is a
  final video of Video Otomatis was made for marketplaces and not by the simulator.

``LICENSED`` and ``CLIENT_PROVIDED`` material is always refused: a third-party licence rarely allows resale as
stock, and a client's material is the client's. Anything the gate cannot read counts against it (a render
without inputs, an input whose asset is unreadable), so it fails closed. ``gate`` is the pure rule;
``rights_blocks`` reads the facts for one item and applies it. An empty list means the gate passes.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.video.finals import finals_not_for_sale
from app.infrastructure.models import Asset, AssetVersion, ReviewDecision, StockItem, VersionInput

ALLOWED_SOURCES = frozenset({"OWN", "AI_GENERATED"})
AI_SOURCE = "AI_GENERATED"
CONFIRMED = "CONFIRMED"
APPROVE = "APPROVE"


class Origin(StrEnum):
    UPLOAD = "UPLOAD"
    RENDER = "RENDER"
    GENERATED = "GENERATED"  # a final video of Video Otomatis


class RightsBlock(StrEnum):
    """Why the gate refuses, in the order they are reported."""

    SOURCE_NOT_ALLOWED = "SOURCE_NOT_ALLOWED"
    RIGHTS_NOT_CONFIRMED = "RIGHTS_NOT_CONFIRMED"
    ASSET_ARCHIVED = "ASSET_ARCHIVED"
    VERSION_NOT_APPROVED = "VERSION_NOT_APPROVED"
    INPUT_SOURCE_NOT_ALLOWED = "INPUT_SOURCE_NOT_ALLOWED"
    INPUT_RIGHTS_NOT_CONFIRMED = "INPUT_RIGHTS_NOT_CONFIRMED"


@dataclass(frozen=True, slots=True)
class AssetRights:
    source: str
    rights_status: str
    archived: bool
    for_sale: bool = True  # False for a final video that was made for something else


@dataclass(frozen=True, slots=True)
class GateFacts:
    origin: Origin
    asset: AssetRights | None  # the item's asset (a render's output asset); None when unreadable
    decision: str | None  # the version's last review decision (renders only)
    inputs: tuple[AssetRights | None, ...]  # a render's recorded inputs; None for an unreadable one


def gate(facts: GateFacts) -> list[RightsBlock]:
    blocks: list[RightsBlock] = []
    asset = facts.asset
    if facts.origin is not Origin.RENDER:
        if asset is None or asset.source not in ALLOWED_SOURCES:
            blocks.append(RightsBlock.SOURCE_NOT_ALLOWED)
        if asset is None or asset.rights_status != CONFIRMED:
            blocks.append(RightsBlock.RIGHTS_NOT_CONFIRMED)
        if asset is None or asset.archived:
            blocks.append(RightsBlock.ASSET_ARCHIVED)
        return blocks
    if asset is None or asset.archived:
        blocks.append(RightsBlock.ASSET_ARCHIVED)
    if facts.decision != APPROVE:
        blocks.append(RightsBlock.VERSION_NOT_APPROVED)
    if any(item is None or item.source not in ALLOWED_SOURCES or not item.for_sale for item in facts.inputs):
        blocks.append(RightsBlock.INPUT_SOURCE_NOT_ALLOWED)
    if not facts.inputs or any(item is None or item.rights_status != CONFIRMED for item in facts.inputs):
        blocks.append(RightsBlock.INPUT_RIGHTS_NOT_CONFIRMED)
    return blocks


def _rights(asset: Asset | None, *, for_sale: bool = True) -> AssetRights | None:
    if asset is None:
        return None
    return AssetRights(
        source=asset.source,
        rights_status=asset.rights_status,
        archived=asset.archived_at is not None,
        for_sale=for_sale,
    )


async def last_decision(session: AsyncSession, version_id: uuid.UUID) -> str | None:
    """The version's latest review decision, or None when it was never decided."""
    return (
        await session.execute(
            select(ReviewDecision.decision)
            .where(ReviewDecision.version_id == version_id)
            .order_by(ReviewDecision.created_at.desc(), ReviewDecision.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def gate_facts(session: AsyncSession, item: StockItem) -> GateFacts:
    asset = await session.get(Asset, item.asset_id, populate_existing=True)
    origin = Origin(item.origin)
    if origin is not Origin.RENDER:
        return GateFacts(origin=origin, asset=_rights(asset), decision=None, inputs=())
    rows = (
        await session.execute(
            select(VersionInput.input_version_id, Asset)
            .select_from(VersionInput)
            .outerjoin(Asset, Asset.id == VersionInput.input_asset_id)
            .where(VersionInput.output_version_id == item.asset_version_id)
            .order_by(VersionInput.input_version_id)
            .execution_options(populate_existing=True)
        )
    ).all()
    refused = await finals_not_for_sale(session, [file for file, _ in rows])
    return GateFacts(
        origin=origin,
        asset=_rights(asset),
        decision=await last_decision(session, item.asset_version_id),
        inputs=tuple(_rights(input_asset, for_sale=file not in refused) for file, input_asset in rows),
    )


async def render_inputs(session: AsyncSession, version_id: uuid.UUID) -> list[uuid.UUID]:
    """The versions of assets a render was made from."""
    rows = await session.execute(
        select(VersionInput.input_version_id).where(VersionInput.output_version_id == version_id)
    )
    return list(rows.scalars())


async def rights_blocks(session: AsyncSession, item: StockItem) -> list[RightsBlock]:
    """What refuses the item now; empty when the gate passes."""
    return gate(await gate_facts(session, item))


async def derived_ai(session: AsyncSession, asset_version_id: uuid.UUID) -> bool:
    """True when the version's material is AI-generated: a final video of Video Otomatis, an upload whose
    asset's source is ``AI_GENERATED``, or a render with any input that was (as recorded at render time, or as
    the input asset says now)."""
    version = await session.get(AssetVersion, asset_version_id)
    if version is None:
        return False
    if version.provenance == Origin.GENERATED.value:
        return True
    if version.provenance == Origin.UPLOAD.value:
        source = (
            await session.execute(select(Asset.source).where(Asset.id == version.asset_id))
        ).scalar_one()
        return source == AI_SOURCE
    found = await session.scalar(
        select(VersionInput.input_version_id)
        .select_from(VersionInput)
        .outerjoin(Asset, Asset.id == VersionInput.input_asset_id)
        .where(
            VersionInput.output_version_id == asset_version_id,
            or_(VersionInput.source_at_render == AI_SOURCE, Asset.source == AI_SOURCE),
        )
        .limit(1)
    )
    return found is not None
