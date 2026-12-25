"""The clips that sold most lately: material for new ideas and for one recommendation (docs/phase-6/DESIGN.md
sections 5.3 and 5.4). Units come from ``OK`` lines of posted royalty imports matched to an item, like the
performance report; a line that gives no units is one sale. Amounts are never read here."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.stock.royalties.posting import ImportStatus, ParseStatus
from app.infrastructure.models import (
    Asset,
    RoyaltyImport,
    RoyaltyLine,
    StockItem,
    StockMetadataVersion,
    StockSubmission,
)


@dataclass(frozen=True)
class BestSeller:
    item_id: uuid.UUID
    title: str  # the person's latest title, else the asset's
    keywords: tuple[str, ...]
    units: int


async def best_sellers(
    session: AsyncSession,
    business_unit_id: uuid.UUID,
    *,
    today: date,
    days: int = 90,
    min_units: int = 1,
    limit: int = 5,
) -> list[BestSeller]:
    """Items of the unit with at least ``min_units`` sold in the last ``days`` days up to ``today``."""
    units = func.sum(func.coalesce(RoyaltyLine.units, 1))
    rows = await session.execute(
        select(StockItem.id, Asset.title, StockMetadataVersion.title, StockMetadataVersion.keywords, units)
        .select_from(RoyaltyLine)
        .join(RoyaltyImport, RoyaltyImport.id == RoyaltyLine.import_id)
        .join(StockSubmission, StockSubmission.id == RoyaltyLine.submission_id)
        .join(StockItem, StockItem.id == StockSubmission.item_id)
        .join(Asset, Asset.id == StockItem.asset_id)
        .outerjoin(StockMetadataVersion, StockMetadataVersion.id == StockItem.current_metadata_version_id)
        .where(
            RoyaltyLine.business_unit_id == business_unit_id,
            RoyaltyImport.status == ImportStatus.POSTED.value,
            RoyaltyLine.parse_status == ParseStatus.OK.value,
            RoyaltyLine.period_date > today - timedelta(days=days),
            RoyaltyLine.period_date <= today,
        )
        .group_by(StockItem.id, Asset.title, StockMetadataVersion.title, StockMetadataVersion.keywords)
        .having(units >= min_units)
        .order_by(units.desc(), StockItem.id)
        .limit(limit)
    )
    return [
        BestSeller(
            item_id=item_id, title=title or asset_title, keywords=tuple(keywords or ()), units=int(sold)
        )
        for item_id, asset_title, title, keywords, sold in rows
    ]
