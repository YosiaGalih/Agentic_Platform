"""The content calendar on the office overview (docs/phase-8/DESIGN.md section 8), for who reads marketing in
KOPI BUKA TUTUP: what should be online and is not, what waits for approval, what went online since Monday
(WIB). Each card counts one list of the calendar, which is what it opens."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.identity.policy import Permission
from app.domains.identity.principal import Principal
from app.domains.marketing.calendar import PostList, in_list, with_live
from app.infrastructure.models import SocialPost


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
    lists = {
        "missed": PostList.MISSED,
        "waiting": PostList.WAITING,
        "online_this_week": PostList.ONLINE_THIS_WEEK,
    }
    statement = with_live().where(SocialPost.business_unit_id == unit)
    row = (
        await session.execute(
            statement.with_only_columns(
                *(func.count().filter(in_list(which, now)).label(name) for name, which in lists.items())
            )
        )
    ).one()
    return MarketingCards(row.missed, row.waiting, row.online_this_week)
