"""One post as its page shows it: the text as it would go online now or as it was sent, its files with what
stands in their way, and every time it was sent."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.assets.views import user_names
from app.domains.marketing.calendar import PostState, is_missed, state_of
from app.domains.marketing.readings import Reading, readings_of
from app.domains.publishing import prices
from app.domains.publishing.files import blocks_of, files_of_posts, needs_copies
from app.domains.publishing.status import FREEZING
from app.domains.publishing.text import post_text
from app.domains.publishing.views import FileView, Person, PublicationView, file_view, publication_views
from app.infrastructure.models import (
    Campaign,
    KopiProduct,
    PhotoCopy,
    Publication,
    PublicationTransition,
    SocialPost,
)


@dataclass(frozen=True)
class PostFile:
    file: FileView
    copy_status: str | None  # QUEUED, READY or FAILED; None: nobody asked for one yet
    copy_error: str | None  # why it failed
    outdated: bool  # the library has a newer file: choose it again


@dataclass(frozen=True)
class Product:
    id: uuid.UUID
    code: str
    name: str


@dataclass(frozen=True)
class CampaignName:
    id: uuid.UUID
    name: str


@dataclass(frozen=True)
class Sent:
    view: PublicationView
    note: str | None  # what was written with its last move: why it was declined


@dataclass(frozen=True)
class PostDetail:
    post: SocialPost
    state: PostState
    missed: bool
    product: Product | None
    campaign: CampaignName | None
    files: list[PostFile]
    # With its hashtags and today's prices; once sent, as it was sent; None while it is wrong.
    text: str | None
    text_problem: str | None
    prices: dict[str, Decimal | None]
    publications: list[Sent]  # the newest first
    readings: list[Reading]  # how it did, the newest first
    created_by: Person
    updated_by: Person


async def _copies(
    session: AsyncSession, version_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, tuple[str, str | None]]:
    """How the newest copy of each file ended, and why if it failed."""
    rows = await session.execute(
        select(PhotoCopy.asset_version_id, PhotoCopy.status, PhotoCopy.error_code)
        .where(PhotoCopy.asset_version_id.in_(version_ids))
        .order_by(PhotoCopy.created_at, PhotoCopy.status == "READY")
    )
    return {version_id: (status, error) for version_id, status, error in rows.all()}


async def _sent(session: AsyncSession, post: SocialPost) -> list[Sent]:
    publications = (
        (
            await session.execute(
                select(Publication)
                .where(Publication.social_post_id == post.id)
                .order_by(Publication.created_at.desc(), Publication.id.desc())
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    notes = await session.execute(
        select(PublicationTransition.publication_id, PublicationTransition.note)
        .where(PublicationTransition.publication_id.in_([publication.id for publication in publications]))
        .order_by(PublicationTransition.created_at)
    )
    last: dict[uuid.UUID, str | None] = dict(notes.all())
    views = await publication_views(session, publications)
    return [Sent(view, last.get(view.publication.id)) for view in views]


async def post_detail(session: AsyncSession, post: SocialPost, now: datetime) -> PostDetail:
    files = (await files_of_posts(session, [post]))[post.id]
    copies = await _copies(session, [file.version.id for file in files])
    sent = await _sent(session, post)
    live = next((one.view.publication for one in sent if one.view.publication.status in FREEZING), None)
    text = (
        await prices.filled(session, post.business_unit_id, post.caption, post.hashtags)
        if live is None
        else prices.Filled(live.caption, {**prices.read(live.prices)}, None)
    )
    names = await user_names(session, {post.created_by, post.updated_by})
    product = None if post.product_id is None else await session.get(KopiProduct, post.product_id)
    campaign = None if post.campaign_id is None else await session.get(Campaign, post.campaign_id)
    return PostDetail(
        post=post,
        state=state_of(post, live),
        missed=is_missed(post, live, now),
        product=None if product is None else Product(product.id, product.code, product.name),
        campaign=None if campaign is None else CampaignName(campaign.id, campaign.name),
        files=[
            PostFile(
                file=file_view(
                    file, await blocks_of(session, file, needs_copy=live is None or needs_copies(live))
                ),
                copy_status=copies.get(file.version.id, (None, None))[0],
                copy_error=copies.get(file.version.id, (None, None))[1],
                outdated=file.asset.current_version_id != file.version.id,
            )
            for file in files
        ],
        text=post_text(text.caption, post.hashtags) if text.caption else None,
        text_problem=text.problem,
        prices=text.prices,
        publications=sent,
        readings=await readings_of(session, post.id),
        created_by=Person(post.created_by, names.get(post.created_by, "")),
        updated_by=Person(post.updated_by, names.get(post.updated_by, "")),
    )
