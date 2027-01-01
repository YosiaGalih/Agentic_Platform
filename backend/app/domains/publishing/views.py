"""What a publication looks like to the people who ask, approve and upload."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.assets.views import user_names
from app.domains.publishing import prices
from app.domains.publishing.files import (
    OutFile,
    all_blocks,
    blocks_of,
    files_of,
    needs_copies,
    price_blocks,
)
from app.domains.publishing.gate import PublishBlock
from app.domains.publishing.status import OPEN, PublicationStatus
from app.infrastructure.models import (
    AssetVersion,
    Publication,
    PublicationFile,
    PublicationTransition,
    SocialPost,
    VideoFinal,
)


@dataclass(frozen=True)
class Person:
    id: uuid.UUID
    display_name: str


@dataclass(frozen=True)
class FileView:
    position: int
    asset_id: uuid.UUID
    asset_version_id: uuid.UUID
    title: str
    kind: str  # VIDEO or PHOTO
    width: int | None  # of its copy
    height: int | None
    blocks: list[PublishBlock]


def file_view(file: OutFile, blocks: list[PublishBlock]) -> FileView:
    return FileView(
        position=file.position,
        asset_id=file.asset.id,
        asset_version_id=file.version.id,
        title=file.asset.title,
        kind="PHOTO" if file.is_photo else "VIDEO",
        width=None if file.copy is None else file.copy.width,
        height=None if file.copy is None else file.copy.height,
        blocks=blocks,
    )


@dataclass(frozen=True)
class PriceView:
    code: str
    amount: Decimal


@dataclass(frozen=True)
class PublicationView:
    publication: Publication
    title: str  # of the post, or of the video when there is none
    files: list[FileView]
    prices: list[PriceView]
    requested_by: Person
    approved_by: Person | None
    blocks: list[PublishBlock]  # why it may not be published now; empty once it ended

    @property
    def blocked(self) -> bool:
        """It waits, or was approved, and may not go online as it is."""
        return self.publication.status in OPEN and bool(self.blocks)

    @property
    def needs_takedown(self) -> bool:
        """An asset put away to tidy up says nothing about the post."""
        lost = [block for block in self.blocks if block is not PublishBlock.ASSET_ARCHIVED]
        return self.publication.status == PublicationStatus.PUBLISHED and bool(lost)


@dataclass(frozen=True)
class TransitionView:
    from_status: str | None
    to_status: str
    by: Person
    note: str | None
    post_url: str | None  # as it was recorded then; a corrected one is another step
    at: datetime


@dataclass(frozen=True)
class PublicationDetail:
    view: PublicationView
    published_before: bool  # one of its files is online on this account, was, or is on its way there
    transitions: list[TransitionView]
    replayed: bool = False


@dataclass(frozen=True)
class PublicationPage:
    items: list[PublicationView]
    next_cursor: str | None


@dataclass(frozen=True)
class PublishedView:
    platform: str
    account_name: str
    published_at: datetime
    post_url: str


@dataclass(frozen=True)
class PublishCheck:
    """What a person needs to know before they write the text."""

    asset_version_id: uuid.UUID | None
    ai_label: bool
    blocks: list[PublishBlock]
    caption_version_id: uuid.UUID | None  # the version of an automatic video, whose script can be a caption
    published: list[PublishedView]


def same_account(name: str) -> ColumnElement[bool]:
    """Whatever its capitals, with or without its "@". PostgreSQL lowers both sides, as its index does."""
    return func.lower(func.ltrim(Publication.account_name, "@")) == func.lower(func.ltrim(name, "@"))


def with_asset(asset_id: uuid.UUID) -> ColumnElement[bool]:
    """Whichever of its files the asset is."""
    return (
        select(PublicationFile.publication_id)
        .where(PublicationFile.publication_id == Publication.id, PublicationFile.asset_id == asset_id)
        .exists()
    )


_ENDED = frozenset({PublicationStatus.DECLINED, PublicationStatus.WITHDRAWN, PublicationStatus.REMOVED})


async def _titles(session: AsyncSession, publications: Sequence[Publication]) -> dict[uuid.UUID, str]:
    posts = {publication.social_post_id for publication in publications if publication.social_post_id}
    if not posts:
        return {}
    rows = await session.execute(select(SocialPost.id, SocialPost.title).where(SocialPost.id.in_(posts)))
    return dict(rows.all())


async def publication_views(
    session: AsyncSession, publications: Sequence[Publication]
) -> list[PublicationView]:
    people = {p.requested_by for p in publications} | {p.approved_by for p in publications if p.approved_by}
    names = await user_names(session, people)
    files, titles = await files_of(session, publications), await _titles(session, publications)
    views = []
    for publication in publications:
        ended = publication.status in _ENDED
        shown = [
            file_view(
                file,
                [] if ended else await blocks_of(session, file, needs_copy=needs_copies(publication)),
            )
            for file in files[publication.id]
        ]
        approver, post = publication.approved_by, publication.social_post_id
        views.append(
            PublicationView(
                publication=publication,
                title=shown[0].title if post is None else titles[post],
                files=shown,
                prices=[PriceView(*row) for row in prices.read(publication.prices).items()],
                requested_by=Person(publication.requested_by, names.get(publication.requested_by, "")),
                approved_by=None if approver is None else Person(approver, names.get(approver, "")),
                blocks=all_blocks((file.blocks for file in shown), *await price_blocks(session, publication)),
            )
        )
    return views


async def publication_detail(
    session: AsyncSession, publication: Publication, *, replayed: bool = False
) -> PublicationDetail:
    steps = list(
        (
            await session.execute(
                select(PublicationTransition)
                .where(PublicationTransition.publication_id == publication.id)
                .order_by(PublicationTransition.created_at, PublicationTransition.id)
            )
        ).scalars()
    )
    names = await user_names(session, {step.actor_id for step in steps})
    # Steps of one moment keep the order of the state machine.
    order = {status.value: position for position, status in enumerate(PublicationStatus)}
    steps.sort(key=lambda step: (step.created_at, step.from_status is not None, order[step.to_status]))
    own = select(PublicationFile.asset_version_id).where(PublicationFile.publication_id == publication.id)
    before = await session.scalar(
        select(Publication.id)
        .join(PublicationFile, PublicationFile.publication_id == Publication.id)
        .where(
            PublicationFile.asset_version_id.in_(own),
            Publication.platform_key == publication.platform_key,
            same_account(publication.account_name),
            or_(
                Publication.published_at.is_not(None), Publication.status.in_([open_.value for open_ in OPEN])
            ),
            Publication.id != publication.id,
        )
        .limit(1)
    )
    return PublicationDetail(
        view=(await publication_views(session, [publication]))[0],
        published_before=before is not None,
        transitions=[
            TransitionView(
                from_status=step.from_status,
                to_status=step.to_status,
                by=Person(step.actor_id, names.get(step.actor_id, "")),
                note=step.note,
                post_url=step.post_url,
                at=step.created_at,
            )
            for step in steps
        ],
        replayed=replayed,
    )


async def published_of(session: AsyncSession, asset_id: uuid.UUID) -> list[PublishedView]:
    """Where this asset is now, the newest first."""
    rows = await session.execute(
        select(Publication)
        .where(with_asset(asset_id), Publication.status == PublicationStatus.PUBLISHED.value)
        .order_by(Publication.published_at.desc())
        .limit(20)
    )
    return [
        PublishedView(row.platform_key, row.account_name, row.published_at, row.post_url)
        for row in rows.scalars()
        if row.published_at is not None and row.post_url is not None
    ]


async def version_behind(session: AsyncSession, version: AssetVersion) -> uuid.UUID | None:
    if version.video_final_id is None:
        return None
    return await session.scalar(select(VideoFinal.version_id).where(VideoFinal.id == version.video_final_id))
