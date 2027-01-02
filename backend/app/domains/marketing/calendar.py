"""The posts of a week, and the lists beside it (docs/phase-8/DESIGN.md section 4).

How far a post is, is read from its publication every time, never stored: the two cannot disagree. A post that
should be online by now and is not is "missed"; the planned time is a reminder and starts nothing."""

from __future__ import annotations

import enum
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from datetime import time as clock_time
from typing import Final

from sqlalchemy import ColumnElement, Select, and_, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pagination import decode_cursor, encode_cursor
from app.domains.clients.numbering import JAKARTA
from app.domains.publishing.gate import PHOTO
from app.domains.publishing.status import FREEZING, OPEN, PublicationStatus
from app.domains.publishing.views import publication_views
from app.infrastructure.models import Asset, Publication, SocialPost, SocialPostAsset

MAX_DAYS: Final = 42  # a month's page has six weeks
MAX_PLANNED: Final = 500
MAX_PAGE_SIZE: Final = 100


class PostState(enum.StrEnum):
    IDEA = "IDEA"
    DRAFT = "DRAFT"
    WAITING = "WAITING"
    APPROVED = "APPROVED"
    PUBLISHED = "PUBLISHED"
    REMOVED = "REMOVED"
    DISCARDED = "DISCARDED"


class PostList(enum.StrEnum):
    OPEN = "OPEN"  # all that were not put away
    IDEAS = "IDEAS"
    UNDATED = "UNDATED"
    MISSED = "MISSED"
    WAITING = "WAITING"
    APPROVED = "APPROVED"
    ONLINE = "ONLINE"
    ONLINE_THIS_WEEK = "ONLINE_THIS_WEEK"  # since Monday, WIB
    DISCARDED = "DISCARDED"


@dataclass(frozen=True)
class PostRow:
    post: SocialPost
    state: PostState
    missed: bool
    file_count: int
    kind: str | None  # VIDEO or PHOTO
    publication_id: uuid.UUID | None  # the one that says how far it is
    post_url: str | None
    blocked: bool  # it was sent, and may not go online as it is
    needs_takedown: bool  # it is online and may not be


@dataclass(frozen=True)
class PostPage:
    items: list[PostRow]
    next_cursor: str | None


@dataclass(frozen=True)
class Week:
    items: list[PostRow]
    truncated: bool
    missed: int  # of all time, for the hint beside the calendar
    undated: int


def state_of(post: SocialPost, live: Publication | None) -> PostState:
    if post.discarded_at is not None:
        return PostState.DISCARDED
    return PostState(post.status if live is None else live.status)


def is_missed(post: SocialPost, live: Publication | None, now: datetime) -> bool:
    return (
        post.discarded_at is None
        and post.planned_at is not None
        and post.planned_at < now
        and (live is None or live.status in {status.value for status in OPEN})
    )


def with_live() -> Select[SocialPost, Publication]:
    """Each post with the publication that says how far it is; at most one is live at a time."""
    return select(SocialPost, Publication).outerjoin(
        Publication,
        and_(
            Publication.social_post_id == SocialPost.id,
            Publication.status.in_([status.value for status in FREEZING]),
        ),
    )


def _missed(now: datetime) -> ColumnElement[bool]:
    return and_(
        SocialPost.discarded_at.is_(None),
        SocialPost.planned_at < now,
        or_(Publication.id.is_(None), Publication.status.in_([status.value for status in OPEN])),
    )


def _undated() -> ColumnElement[bool]:
    return and_(SocialPost.discarded_at.is_(None), SocialPost.planned_at.is_(None))


def _monday(now: datetime) -> datetime:
    """The first moment of this week, WIB."""
    today = now.astimezone(JAKARTA).date()
    return datetime.combine(today - timedelta(days=today.weekday()), clock_time.min, JAKARTA)


def in_list(which: PostList, now: datetime) -> ColumnElement[bool]:
    kept = SocialPost.discarded_at.is_(None)
    if which is PostList.DISCARDED:
        return SocialPost.discarded_at.is_not(None)
    if which is PostList.IDEAS:
        return and_(kept, SocialPost.status == "IDEA")
    if which is PostList.UNDATED:
        return _undated()
    if which is PostList.MISSED:
        return _missed(now)
    if which is PostList.ONLINE_THIS_WEEK:
        return and_(in_list(PostList.ONLINE, now), Publication.published_at >= _monday(now))
    status = {
        PostList.WAITING: PublicationStatus.WAITING,
        PostList.APPROVED: PublicationStatus.APPROVED,
        PostList.ONLINE: PublicationStatus.PUBLISHED,
    }.get(which)
    return kept if status is None else and_(kept, Publication.status == status.value)


async def _rows(
    session: AsyncSession, found: Sequence[tuple[SocialPost, Publication | None]], now: datetime
) -> list[PostRow]:
    files = await session.execute(
        select(SocialPostAsset.post_id, func.count(), func.bool_or(Asset.kind == PHOTO))
        .join(Asset, Asset.id == SocialPostAsset.asset_id)
        .where(SocialPostAsset.post_id.in_([post.id for post, _ in found]))
        .group_by(SocialPostAsset.post_id)
    )
    chosen = {post_id: (count, "PHOTO" if photos else "VIDEO") for post_id, count, photos in files}
    views = await publication_views(session, [live for _, live in found if live is not None])
    sent = {view.publication.id: view for view in views}
    rows = []
    for post, live in found:
        count, kind = chosen.get(post.id, (0, None))
        view = None if live is None else sent[live.id]
        rows.append(
            PostRow(
                post=post,
                state=state_of(post, live),
                missed=is_missed(post, live, now),
                file_count=count,
                kind=kind,
                publication_id=None if live is None else live.id,
                post_url=None if live is None else live.post_url,
                blocked=view is not None and view.blocked,
                needs_takedown=view is not None and view.needs_takedown,
            )
        )
    return rows


async def week(
    session: AsyncSession, units: Collection[uuid.UUID], first: date, last: date, now: datetime
) -> Week:
    """What is planned from the first to the last day, both WIB, earliest first."""
    start = datetime.combine(first, clock_time.min, JAKARTA)
    end = datetime.combine(last, clock_time.min, JAKARTA) + timedelta(days=1)
    mine = SocialPost.business_unit_id.in_(units)
    found = (
        await session.execute(
            with_live()
            .where(
                mine,
                SocialPost.discarded_at.is_(None),
                SocialPost.planned_at >= start,
                SocialPost.planned_at < end,
            )
            .order_by(SocialPost.planned_at, SocialPost.id)
            .limit(MAX_PLANNED + 1)
        )
    ).all()

    async def count(condition: ColumnElement[bool]) -> int:
        counted = with_live().where(mine, condition).with_only_columns(func.count(SocialPost.id))
        return int(await session.scalar(counted) or 0)

    return Week(
        items=await _rows(session, [(post, live) for post, live in found[:MAX_PLANNED]], now),
        truncated=len(found) > MAX_PLANNED,
        missed=await count(_missed(now)),
        undated=await count(_undated()),
    )


async def posts_of_campaign(
    session: AsyncSession, campaign_id: uuid.UUID, now: datetime
) -> tuple[list[PostRow], bool]:
    """By their planned time, those without one last; and whether there are more."""
    found = (
        await session.execute(
            with_live()
            .where(SocialPost.campaign_id == campaign_id, SocialPost.discarded_at.is_(None))
            .order_by(SocialPost.planned_at.asc().nulls_last(), SocialPost.id)
            .limit(MAX_PLANNED + 1)
        )
    ).all()
    rows = await _rows(session, [(post, live) for post, live in found[:MAX_PLANNED]], now)
    return rows, len(found) > MAX_PLANNED


async def page_of(
    session: AsyncSession,
    units: Collection[uuid.UUID],
    which: PostList,
    *,
    limit: int,
    cursor: str | None,
    now: datetime,
) -> PostPage:
    """The last change first; the missed ones the longest forgotten first."""
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    statement = with_live().where(SocialPost.business_unit_id.in_(units), in_list(which, now))
    oldest_first = which is PostList.MISSED
    column = SocialPost.planned_at if oldest_first else SocialPost.updated_at
    key = tuple_(column, SocialPost.id)
    if cursor:
        after = tuple_(*decode_cursor(cursor))
        statement = statement.where(key > after if oldest_first else key < after)
    ordered = (
        statement.order_by(column, SocialPost.id)
        if oldest_first
        else statement.order_by(column.desc(), SocialPost.id.desc())
    )
    found = [(post, live) for post, live in (await session.execute(ordered.limit(limit + 1))).all()]
    page = found[:limit]
    next_cursor = None
    if len(found) > limit:
        last = page[-1][0]
        moment = last.planned_at if oldest_first else last.updated_at
        next_cursor = None if moment is None else encode_cursor(moment, last.id)
    return PostPage(items=await _rows(session, page, now), next_cursor=next_cursor)
