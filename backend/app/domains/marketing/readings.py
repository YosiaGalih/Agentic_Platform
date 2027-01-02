"""How posts did, as somebody read it on the platform (docs/phase-8/DESIGN.md section 4). Every reading stays;
the newest one of a post counts, as a whole. A number nobody recorded is unknown, never zero."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final

from sqlalchemy import Select, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.assets.views import user_names
from app.domains.publishing.views import Person
from app.infrastructure.models import PostMetric, Publication, SocialPost

NUMBERS: Final = ("views", "likes", "comments", "shares", "clicks")
NUMBER_MAX: Final = 1_000_000_000_000
SHOWN_READINGS: Final = 30

Numbers = Mapping[str, int | None]


@dataclass(frozen=True)
class Reading:
    read_on: date
    numbers: Numbers
    recorded_by: Person
    recorded_at: datetime


@dataclass(frozen=True)
class Totals:
    posts_online: int  # that went online, also those taken down since
    posts_with_numbers: int
    numbers: Numbers
    counted: Mapping[str, int]  # how many posts each sum is of


def _numbers(row: PostMetric) -> dict[str, int | None]:
    return {name: getattr(row, name) for name in NUMBERS}


async def readings_of(session: AsyncSession, post_id: uuid.UUID) -> list[Reading]:
    """The newest first."""
    rows = (
        await session.scalars(
            select(PostMetric)
            .where(PostMetric.post_id == post_id)
            .order_by(PostMetric.read_on.desc(), PostMetric.recorded_at.desc(), PostMetric.id.desc())
            .limit(SHOWN_READINGS)
        )
    ).all()
    names = await user_names(session, {row.recorded_by for row in rows})
    return [
        Reading(
            read_on=row.read_on,
            numbers=_numbers(row),
            recorded_by=Person(row.recorded_by, names.get(row.recorded_by, "")),
            recorded_at=row.recorded_at,
        )
        for row in rows
    ]


def _newest() -> Select[PostMetric]:
    """Of each post."""
    return (
        select(PostMetric)
        .ext(distinct_on(PostMetric.post_id))
        .order_by(
            PostMetric.post_id,
            PostMetric.read_on.desc(),
            PostMetric.recorded_at.desc(),
            PostMetric.id.desc(),
        )
    )


async def newest_of(session: AsyncSession, post_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Numbers]:
    rows = await session.scalars(_newest().where(PostMetric.post_id.in_(post_ids)))
    return {row.post_id: _numbers(row) for row in rows}


async def totals_of(session: AsyncSession, campaign_id: uuid.UUID) -> Totals:
    """Over all its posts that were not put away."""
    posts = (
        select(SocialPost.id)
        .where(SocialPost.campaign_id == campaign_id, SocialPost.discarded_at.is_(None))
        .scalar_subquery()
    )
    online = await session.scalar(
        select(func.count(Publication.social_post_id.distinct())).where(
            Publication.social_post_id.in_(posts), Publication.published_at.is_not(None)
        )
    )
    newest = _newest().where(PostMetric.post_id.in_(posts)).subquery()
    row = (
        await session.execute(
            select(
                func.count().label("posts"),
                *(func.sum(newest.c[name]).label(name) for name in NUMBERS),
                *(func.count(newest.c[name]).label(f"{name}_known") for name in NUMBERS),
            ).select_from(newest)
        )
    ).one()
    sums = {name: getattr(row, name) for name in NUMBERS}
    return Totals(
        posts_online=online or 0,
        posts_with_numbers=row.posts,
        numbers={name: None if value is None else int(value) for name, value in sums.items()},
        counted={name: getattr(row, f"{name}_known") for name in NUMBERS},
    )
