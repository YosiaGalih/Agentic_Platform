"""The content calendar on the office overview (docs/phase-8/DESIGN.md section 8), for who reads marketing in
KOPI BUKA TUTUP: what should be online and is not, what waits for approval, what went online since Monday
(WIB)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.clients.numbering import JAKARTA
from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.marketing.calendar import PostList, in_list, with_live
from app.infrastructure.models import Publication, SocialPost


@dataclass(frozen=True, slots=True)
class MarketingCards:
    missed: int
    waiting: int
    online_this_week: int


async def marketing_cards(
    session: AsyncSession, principal: Principal, unit: uuid.UUID, now: datetime
) -> MarketingCards | None:
    if not principal.can_in_business_unit(Permission.MARKETING_READ, unit):
        return None
    today = now.astimezone(JAKARTA).date()
    monday = datetime.combine(today - timedelta(days=today.weekday()), time.min, JAKARTA)
    counted = {
        "missed": func.count().filter(in_list(PostList.MISSED, now)),
        "waiting": func.count().filter(in_list(PostList.WAITING, now)),
        "online_this_week": func.count().filter(
            in_list(PostList.ONLINE, now), Publication.published_at >= monday
        ),
    }
    statement = with_live().where(SocialPost.business_unit_id == unit)
    row = (
        await session.execute(
            statement.with_only_columns(*(count.label(name) for name, count in counted.items()))
        )
    ).one()
    return MarketingCards(row.missed, row.waiting, row.online_this_week)
