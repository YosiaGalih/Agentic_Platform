"""What goes out with a publication, in order: one video or one to ten photos. What a post carries goes
out as its copy (docs/phase-8/DESIGN.md section 5, docs/phase-10/DESIGN.md section 6); the video of a
Stock publication as it is."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy import Select, and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.publishing import prices
from app.domains.publishing.gate import PHOTO, POST_KINDS, PublishBlock, publish_blocks, publish_facts
from app.domains.publishing.status import OPEN, FileHash
from app.domains.stock.rights import derived_ai
from app.infrastructure.models import (
    Asset,
    AssetVersion,
    PhotoCopy,
    Publication,
    PublicationFile,
    SocialPost,
    SocialPostAsset,
)

COPY_TYPE: Final = "image/jpeg"


@dataclass(frozen=True)
class OutFile:
    position: int
    asset: Asset
    version: AssetVersion
    copy: PhotoCopy | None  # of a post's file, once it is ready

    @property
    def is_photo(self) -> bool:
        return self.asset.kind == PHOTO

    @property
    def hashes(self) -> FileHash:
        return FileHash(self.version.id, self.version.sha256, None if self.copy is None else self.copy.sha256)


async def files_of(
    session: AsyncSession, publications: Iterable[Publication]
) -> dict[uuid.UUID, list[OutFile]]:
    """The files of each publication. The copy is the one that was approved, whatever was made since."""
    ids = [publication.id for publication in publications]
    rows = await session.execute(
        select(PublicationFile, Asset, AssetVersion, PhotoCopy)
        .join(Asset, Asset.id == PublicationFile.asset_id)
        .join(AssetVersion, AssetVersion.id == PublicationFile.asset_version_id)
        .outerjoin(PhotoCopy, PhotoCopy.id == PublicationFile.photo_copy_id)
        .where(PublicationFile.publication_id.in_(ids))
        .order_by(PublicationFile.publication_id, PublicationFile.position)
        .execution_options(populate_existing=True)
    )
    found: dict[uuid.UUID, list[OutFile]] = {id_: [] for id_ in ids}
    for row, asset, version, copy in rows:
        found[row.publication_id].append(OutFile(row.position, asset, version, copy))
    return found


def _chosen(post_ids: Sequence[uuid.UUID]) -> Select[SocialPostAsset, Asset, AssetVersion, PhotoCopy]:
    return (
        select(SocialPostAsset, Asset, AssetVersion, PhotoCopy)
        .join(Asset, Asset.id == SocialPostAsset.asset_id)
        .join(AssetVersion, AssetVersion.id == SocialPostAsset.asset_version_id)
        .outerjoin(
            PhotoCopy,
            and_(PhotoCopy.asset_version_id == AssetVersion.id, PhotoCopy.status == "READY"),
        )
        .where(SocialPostAsset.post_id.in_(post_ids))
        .order_by(SocialPostAsset.post_id, SocialPostAsset.position)
        .execution_options(populate_existing=True)
    )


async def files_of_posts(
    session: AsyncSession, posts: Iterable[SocialPost]
) -> dict[uuid.UUID, list[OutFile]]:
    """The files somebody chose for each post. One whose copy is still being made has none."""
    ids = [post.id for post in posts]
    found: dict[uuid.UUID, list[OutFile]] = {id_: [] for id_ in ids}
    for row, asset, version, copy in await session.execute(_chosen(ids)):
        found[row.post_id].append(OutFile(row.position, asset, version, copy))
    return found


async def lock_assets(session: AsyncSession, asset_ids: Iterable[uuid.UUID]) -> None:
    """Waits for a decision on their rights that is being made, and holds the next one back. Always in the
    same order, so two people never wait for each other."""
    await session.execute(
        select(Asset.id)
        .where(Asset.id.in_(set(asset_ids)))
        .order_by(Asset.id)
        .with_for_update(key_share=True)
    )


async def blocks_of(session: AsyncSession, file: OutFile, *, needs_copy: bool = True) -> list[PublishBlock]:
    """``needs_copy``: it goes out with a post and has not gone out yet."""
    return publish_blocks(
        await publish_facts(
            session,
            file.asset,
            file.version,
            kinds=POST_KINDS,
            has_copy=not needs_copy or file.copy is not None,
        )
    )


def needs_copies(publication: Publication) -> bool:
    """What was online before videos had copies (Phase 10) is not taken down for the want of one."""
    return publication.social_post_id is not None and publication.status in OPEN


def all_blocks(per_file: Iterable[Iterable[PublishBlock]], *more: PublishBlock) -> list[PublishBlock]:
    """Each reason once, in the order they are reported."""
    found = {block for blocks in per_file for block in blocks} | set(more)
    return [block for block in PublishBlock if block in found]


async def price_blocks(session: AsyncSession, publication: Publication) -> list[PublishBlock]:
    """Until it is online: afterwards the price is what it was that day."""
    if not publication.prices or publication.status not in OPEN:
        return []
    asked = prices.read(publication.prices)
    now = await prices.current_amounts(session, publication.business_unit_id, asked.keys())
    return [] if now == asked else [PublishBlock.PRICE_CHANGED]


async def any_ai(session: AsyncSession, files: Iterable[OutFile]) -> bool:
    """One picture made by AI is enough for the platform's label."""
    for file in files:
        if await derived_ai(session, file.version.id):
            return True
    return False
