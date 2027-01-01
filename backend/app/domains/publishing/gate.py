"""What may be published (docs/phase-7/DESIGN.md section 5.8, docs/phase-8/DESIGN.md section 5). Asked
when it is requested, when it is approved and when the file is handed out; for a published one a reason
means that it has to be taken down.

A video of the library that was scanned, is not archived, belongs to no client's project and whose rights a
person confirmed; and the same for everything it was made of (the music of a final, the material of a render,
and what that was made of): confirmed, and no client's. A render needs its approval in Creative Studio. A
clip of the simulator is never published, also not inside a render. What cannot be read counts against it.

A post of the calendar may carry photos instead. Whatever a post carries goes out only as its copy, so it
waits for that."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.stock.rights import APPROVE, CONFIRMED, last_decision
from app.domains.video.finals import final_origins
from app.infrastructure.models import Asset, AssetVersion, VersionInput

RENDER = "RENDER_OUTPUT"
PHOTO = "IMAGE"
VIDEO_KINDS = frozenset({"VIDEO", RENDER})
POST_KINDS = VIDEO_KINDS | {PHOTO}


class PublishBlock(StrEnum):
    """Why it may not be published, in the order it is reported."""

    NOT_A_VIDEO = "NOT_A_VIDEO"
    FILE_NOT_READY = "FILE_NOT_READY"
    COPY_NOT_READY = "COPY_NOT_READY"  # what goes out is being made, or could not be made
    ASSET_ARCHIVED = "ASSET_ARCHIVED"
    BOUND_TO_PROJECT = "BOUND_TO_PROJECT"
    RIGHTS_NOT_CONFIRMED = "RIGHTS_NOT_CONFIRMED"
    VERSION_NOT_APPROVED = "VERSION_NOT_APPROVED"
    INPUT_RIGHTS_NOT_CONFIRMED = "INPUT_RIGHTS_NOT_CONFIRMED"
    SIMULATED_ONLY = "SIMULATED_ONLY"
    PRICE_CHANGED = "PRICE_CHANGED"  # of the text, not of a file (``app.domains.publishing.files``)


@dataclass(frozen=True)
class InputFacts:
    rights_confirmed: bool
    simulated: bool
    bound: bool  # a client's material


@dataclass(frozen=True)
class PublishFacts:
    right_kind: bool
    has_file: bool  # clean and stored
    has_copy: bool  # of a post's file; the video of a Stock publication needs none
    archived: bool
    bound: bool
    rights_confirmed: bool
    needs_approval: bool  # a render of Creative Studio
    approved: bool
    simulated: bool
    inputs: tuple[InputFacts | None, ...]  # None: it cannot be read


def publish_blocks(facts: PublishFacts) -> list[PublishBlock]:
    inputs = facts.inputs
    unconfirmed = any(item is None or not item.rights_confirmed for item in inputs)
    found = (
        (PublishBlock.NOT_A_VIDEO, not facts.right_kind),
        (PublishBlock.FILE_NOT_READY, not facts.has_file),
        (PublishBlock.COPY_NOT_READY, not facts.has_copy),
        (PublishBlock.ASSET_ARCHIVED, facts.archived),
        (
            PublishBlock.BOUND_TO_PROJECT,
            facts.bound or any(item is not None and item.bound for item in inputs),
        ),
        (PublishBlock.RIGHTS_NOT_CONFIRMED, not facts.rights_confirmed),
        (PublishBlock.VERSION_NOT_APPROVED, facts.needs_approval and not facts.approved),
        (PublishBlock.INPUT_RIGHTS_NOT_CONFIRMED, unconfirmed or (facts.needs_approval and not inputs)),
        (
            PublishBlock.SIMULATED_ONLY,
            facts.simulated or any(item is not None and item.simulated for item in inputs),
        ),
    )
    return [block for block, applies in found if applies]


async def publish_facts(
    session: AsyncSession,
    asset: Asset,
    version: AssetVersion | None,
    *,
    kinds: Collection[str] = VIDEO_KINDS,
    has_copy: bool = True,
) -> PublishFacts:
    render = asset.kind == RENDER
    # A photo is made of nothing here.
    file = [] if version is None or asset.kind == PHOTO else [version.id]
    material = await _material(session, file)
    origins = await final_origins(session, [*file, *(row.input_version_id for row, _ in material)])
    return PublishFacts(
        right_kind=asset.kind in kinds,
        has_file=version is not None and version.scan_status == "CLEAN" and version.storage_key is not None,
        has_copy=has_copy,
        archived=asset.archived_at is not None,
        bound=asset.bound_project_id is not None,
        # A render is the unit's own work: what counts are its approval and its material.
        rights_confirmed=render or asset.rights_status == CONFIRMED,
        needs_approval=render,
        approved=render and version is not None and await last_decision(session, version.id) == APPROVE,
        simulated=any(origins[id_].simulated for id_ in file if id_ in origins),
        inputs=tuple(
            None
            if source is None
            else InputFacts(
                rights_confirmed=source.rights_status == CONFIRMED,
                simulated=row.input_version_id in origins and origins[row.input_version_id].simulated,
                bound=source.bound_project_id is not None,
            )
            for row, source in material
        ),
    )


async def _material(
    session: AsyncSession, files: Sequence[uuid.UUID]
) -> list[tuple[VersionInput, Asset | None]]:
    """Everything these files were made of, and what that was made of."""
    found: dict[uuid.UUID, tuple[VersionInput, Asset | None]] = {}
    step = list(files)
    while step:
        rows = await session.execute(
            select(VersionInput, Asset)
            .outerjoin(Asset, Asset.id == VersionInput.input_asset_id)
            .where(VersionInput.output_version_id.in_(step))
            .execution_options(populate_existing=True)
        )
        new = {row.input_version_id: (row, asset) for row, asset in rows if row.input_version_id not in found}
        found |= new
        step = list(new)
    return list(found.values())
