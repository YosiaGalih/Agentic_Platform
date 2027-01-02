"""What a video will probably cost, shown before anyone asks for it (docs/phase-7/DESIGN.md section 7). A
table of estimates until twenty videos of the same size were finished with the same model; then their
average."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

ENOUGH: Final = 20
_CENT: Final = Decimal("0.01")


class Basis(StrEnum):
    TABLE = "TABLE"
    AVERAGE = "AVERAGE"
    SIMULATED = "SIMULATED"  # the simulator costs nothing


@dataclass(frozen=True)
class Band:
    seconds: int  # videos up to this length ...
    first: int  # ... usually have this many scenes
    last: int
    low: Decimal
    high: Decimal


BANDS: Final = (
    Band(15, 1, 3, Decimal("0.60"), Decimal("1.50")),
    Band(30, 4, 6, Decimal("1.00"), Decimal("2.50")),
    # Ten scenes had cost US$3.77 on 2026-12-31 with scenes, pictures and the review still to come.
    Band(60, 7, 12, Decimal("4.00"), Decimal("7.50")),
)
REVISION: Final = (Decimal("0.10"), Decimal("0.60"))


@dataclass(frozen=True)
class CostEstimate:
    low_usd: Decimal
    high_usd: Decimal
    basis: Basis
    version_limit_usd: Decimal
    daily_limit_usd: Decimal
    spent_today_usd: Decimal  # with what running calls hold


type Range = tuple[Decimal, Decimal, Basis]


async def _average(
    session: AsyncSession, model_id: str, *, revision: bool, first: int, last: int
) -> Decimal | None:
    """Of the finished versions the person may see, all of the stock unit."""
    row = (
        await session.execute(
            text(
                "SELECT count(*) AS versions, avg(usage.spent) AS cost FROM app.video_versions v "
                "CROSS JOIN LATERAL app.video_version_usage(v.id) usage "
                "WHERE v.status = 'READY' AND v.model_id = :model_id "
                "AND (v.base_version_id IS NOT NULL) = :revision "
                "AND (SELECT count(*) FROM app.video_scenes s WHERE s.version_id = v.id) "
                "BETWEEN :first AND :last"
            ),
            {"model_id": model_id, "revision": revision, "first": first, "last": last},
        )
    ).one()
    if row.versions < ENOUGH:
        return None
    return Decimal(row.cost).quantize(_CENT, ROUND_HALF_UP)


async def cost_of_new(session: AsyncSession, model_id: str, seconds: int | None) -> Range:
    """``seconds`` None: the plan decides, so everything from the shortest to the longest video is
    possible."""
    bands = BANDS if seconds is None else (next(band for band in BANDS if seconds <= band.seconds),)
    averages = [
        await _average(session, model_id, revision=False, first=band.first, last=band.last) for band in bands
    ]
    lows = [band.low if known is None else known for band, known in zip(bands, averages, strict=True)]
    highs = [band.high if known is None else known for band, known in zip(bands, averages, strict=True)]
    return min(lows), max(highs), Basis.TABLE if None in averages else Basis.AVERAGE


async def cost_of_revision(session: AsyncSession, model_id: str) -> Range:
    average = await _average(session, model_id, revision=True, first=BANDS[0].first, last=BANDS[-1].last)
    return (*REVISION, Basis.TABLE) if average is None else (average, average, Basis.AVERAGE)
