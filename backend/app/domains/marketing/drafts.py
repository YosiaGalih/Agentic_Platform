"""What the agent is shown for marketing work of KOPI BUKA TUTUP, and the drafts it writes
(docs/phase-8/DESIGN.md section 6).

* ``marketing_context`` is frozen into the run's input snapshot when the run is requested, with the
  requester's permissions: names of what is sold, of the channels with a promo today and of the campaigns now
  or soon, their goals, and the brand voice. Never a price, percentage, cost, stock level, order, customer or
  result.
* ``draft_post`` and ``draft_ideas`` run as the agent worker, whose database role may only add drafts and
  ideas of its own run to the calendar, under the name of who asked for it: no time, no account, no file. It
  reads no post.
* A campaign or product put away since the run was asked for is left out of the draft; the text stays, and
  the page of the post says when one of its prices is gone."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.text import strip_invisible
from app.domains.kopi.catalog import RecordStatus
from app.domains.kopi.channels import PromoStatus
from app.domains.kopi.prices import current_prices
from app.domains.kopi.units import KOPI_UNIT_CODE, require_kopi_unit
from app.domains.marketing.fields import NOTE_MAX
from app.domains.marketing.voice import current_voice
from app.domains.publishing.units import unit_code
from app.infrastructure.models import (
    AgentRun,
    Campaign,
    KopiChannel,
    KopiChannelPromo,
    KopiProduct,
    SocialPost,
)

# What a run is shown is paid for on every call, and an Owner's run also carries the Kopi catalog: the lists
# are as short as that catalog's, so the largest run still fits the run budget (ADR-011).
PRODUCTS_MAX: Final = 30
CHANNELS_MAX: Final = 5
CAMPAIGNS_MAX: Final = 3
NAME_MAX: Final = 60
SHOWN_GOAL_MAX: Final = 200
CAMPAIGN_AHEAD: Final = timedelta(days=14)
IDEAS_MIN: Final = 3
IDEAS_MAX: Final = 7
PICTURE_LABEL: Final = "Saran gambar: "
PICTURE_MAX: Final = NOTE_MAX - len(PICTURE_LABEL)
SENTENCE_MAX: Final = 300


def _name(value: str, max_length: int = NAME_MAX) -> str:
    return strip_invisible(value, max_length=max_length, single_line=True)


# ---------------------------------------------------------------------- what the agent is shown
async def marketing_context(
    session: AsyncSession, *, business_unit_id: uuid.UUID, can_draft: bool, today: date, asked: str = ""
) -> dict[str, Any]:
    """``marketing``: what a draft may be about, for who writes posts in the Kopi unit; else null. ``asked``:
    the words of the task; a campaign it names is among those shown."""
    if not can_draft or await unit_code(session, business_unit_id) != KOPI_UNIT_CODE:
        return {"marketing": None}
    voice = await current_voice(session, business_unit_id)
    return {
        "marketing": {
            "today": today.isoformat(),
            "brand_voice": None
            if voice is None
            else strip_invisible(voice.text, max_length=len(voice.text), single_line=False),
            "products": await _products(session, business_unit_id),
            "promo_channels": await _promo_channels(session, business_unit_id, today),
            "campaigns": await _campaigns(session, business_unit_id, today, asked),
        }
    }


async def _products(session: AsyncSession, unit: uuid.UUID) -> list[dict[str, str]]:
    """On the menu and priced: a price may be named for each."""
    rows = (
        await session.execute(
            select(KopiProduct.id, KopiProduct.code, KopiProduct.name)
            .where(KopiProduct.business_unit_id == unit, KopiProduct.status == RecordStatus.ACTIVE.value)
            .order_by(KopiProduct.position, KopiProduct.code)
        )
    ).all()
    priced = await current_prices(session, [row.id for row in rows])
    shown = [{"code": row.code, "name": _name(row.name)} for row in rows if row.id in priced]
    return shown[:PRODUCTS_MAX]


async def _promo_channels(session: AsyncSession, unit: uuid.UUID, today: date) -> list[str]:
    names = await session.scalars(
        select(KopiChannel.name)
        .join(KopiChannelPromo, KopiChannelPromo.channel_id == KopiChannel.id)
        .where(
            KopiChannel.business_unit_id == unit,
            KopiChannel.status == RecordStatus.ACTIVE.value,
            KopiChannelPromo.status == PromoStatus.ACTIVE.value,
            KopiChannelPromo.starts_on <= today,
            KopiChannelPromo.ends_on >= today,
        )
        .order_by(KopiChannel.code)
        .limit(CHANNELS_MAX)
    )
    return [_name(name) for name in names]


async def _campaigns(session: AsyncSession, unit: uuid.UUID, today: date, asked: str) -> list[dict[str, Any]]:
    """Running, or starting within two weeks; those the request names first. The model names one by its short
    ``ref``."""
    found = await session.scalars(
        select(Campaign)
        .where(
            Campaign.business_unit_id == unit,
            Campaign.archived_at.is_(None),
            Campaign.starts_on <= today + CAMPAIGN_AHEAD,
            Campaign.ends_on >= today,
        )
        .order_by(Campaign.starts_on, Campaign.created_at, Campaign.id)
    )
    words = asked.casefold()
    rows = sorted(found, key=lambda row: row.name.casefold() not in words)[:CAMPAIGNS_MAX]  # keeps the order
    return [
        {
            "ref": f"K{number}",
            "id": str(row.id),
            "name": _name(row.name),
            "goal": _name(row.goal, SHOWN_GOAL_MAX),
            "running": row.starts_on <= today,
        }
        for number, row in enumerate(rows, start=1)
    ]


# ---------------------------------------------------------------------- drafts the agent writes
@dataclass(frozen=True, slots=True)
class PostDraft:
    title: str
    platform: str
    caption: str
    hashtags: Sequence[str]
    picture: str
    product_code: str | None
    campaign_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class IdeaDraft:
    title: str
    sentence: str


async def _insert(
    session: AsyncSession, run: AgentRun, rows: Sequence[Mapping[str, Any]], now: datetime
) -> list[uuid.UUID]:
    """Without reading anything back: the worker may not."""
    drafted = [
        {
            "id": uuid.uuid4(),
            "business_unit_id": run.business_unit_id,
            "platform_key": None,
            "product_id": None,
            "campaign_id": None,
            "caption": "",
            "hashtags": [],
            "visibility": "PUBLIC",
            "created_by": run.requested_by,
            "updated_by": run.requested_by,
            "created_at": now,
            "updated_at": now,
            "created_by_run_id": run.id,
            **row,
        }
        for row in rows
    ]
    await session.execute(insert(SocialPost).inline().values(drafted))
    return [row["id"] for row in drafted]


async def draft_post(session: AsyncSession, *, run: AgentRun, content: PostDraft, now: datetime) -> uuid.UUID:
    """One post in the state Draf. A person chooses its files, account and time, and asks for approval."""
    unit = run.business_unit_id
    await require_kopi_unit(session, unit)
    product_id = await session.scalar(
        select(KopiProduct.id).where(
            KopiProduct.business_unit_id == unit,
            KopiProduct.code == content.product_code,
            KopiProduct.status == RecordStatus.ACTIVE.value,
        )
    )
    campaign_id = await session.scalar(
        select(Campaign.id).where(
            Campaign.business_unit_id == unit,
            Campaign.id == content.campaign_id,
            Campaign.archived_at.is_(None),
        )
    )
    [post_id] = await _insert(
        session,
        run,
        [
            {
                "status": "DRAFT",
                "title": content.title,
                "note": PICTURE_LABEL + content.picture,
                "platform_key": content.platform,
                "product_id": product_id,
                "campaign_id": campaign_id,
                "caption": content.caption,
                "hashtags": list(content.hashtags),
            }
        ],
        now,
    )
    return post_id


async def draft_ideas(
    session: AsyncSession, *, run: AgentRun, ideas: Sequence[IdeaDraft], now: datetime
) -> list[uuid.UUID]:
    """Titles with a sentence, in the state Ide. A person decides which becomes a post."""
    await require_kopi_unit(session, run.business_unit_id)
    return await _insert(
        session, run, [{"status": "IDEA", "title": idea.title, "note": idea.sentence} for idea in ideas], now
    )
