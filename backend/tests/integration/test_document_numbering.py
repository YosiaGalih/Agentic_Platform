"""Document numbers (PNW, INV, KWT) per unit per year, without gaps: the counter moves in the same transaction
as the document, so a rolled back document gives its number back (docs/phase-4/DESIGN.md section 8)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, date, datetime

import pytest
from app.core.config import to_asyncpg_url
from app.domains.clients.numbering import DocumentKind, jakarta_today, next_number
from app.infrastructure.db import Database, RlsContext

from tests.conftest import TestDatabase


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


@pytest.fixture
async def database(test_database: TestDatabase):  # type: ignore[no-untyped-def]
    db = Database(to_asyncpg_url(test_database.app_url), pool_size=20, max_overflow=5)
    try:
        yield db
    finally:
        await db.dispose()


def _scope(unit: uuid.UUID) -> RlsContext:
    return RlsContext(user_id=None, business_unit_ids=frozenset({unit}))


async def _take(
    database: Database, unit: uuid.UUID, kind: DocumentKind, on: date, *, commit: bool = True
) -> str:
    async with database.session(_scope(unit)) as session:
        number = await next_number(session, unit, kind, on)
        if commit:
            await session.commit()
        return number


async def test_parallel_documents_get_consecutive_numbers(
    database: Database, business_units: dict[str, uuid.UUID]
) -> None:
    unit = business_units["CLIENT_SERVICES"]
    numbers = await asyncio.gather(
        *(_take(database, unit, DocumentKind.INV, date(2026, 12, 21)) for _ in range(20))
    )
    assert sorted(numbers) == [f"INV/2026/{n:04d}" for n in range(1, 21)]


async def test_a_rolled_back_document_gives_its_number_back(
    database: Database, business_units: dict[str, uuid.UUID]
) -> None:
    unit = business_units["CLIENT_SERVICES"]
    assert await _take(database, unit, DocumentKind.PNW, date(2026, 12, 21)) == "PNW/2026/0001"
    assert await _take(database, unit, DocumentKind.PNW, date(2026, 12, 21), commit=False) == "PNW/2026/0002"
    assert await _take(database, unit, DocumentKind.PNW, date(2026, 12, 21)) == "PNW/2026/0002"


async def test_each_kind_unit_and_year_counts_on_its_own(
    database: Database, business_units: dict[str, uuid.UUID]
) -> None:
    client, stock = business_units["CLIENT_SERVICES"], business_units["STOCK_VIDEO"]
    assert await _take(database, client, DocumentKind.INV, date(2026, 12, 31)) == "INV/2026/0001"
    assert await _take(database, client, DocumentKind.KWT, date(2026, 12, 31)) == "KWT/2026/0001"
    assert await _take(database, client, DocumentKind.INV, date(2027, 1, 1)) == "INV/2027/0001"
    assert await _take(database, stock, DocumentKind.INV, date(2026, 12, 31)) == "INV/2026/0001"
    assert await _take(database, client, DocumentKind.INV, date(2026, 12, 31)) == "INV/2026/0002"


@pytest.mark.parametrize(
    ("now", "today"),
    [
        (datetime(2026, 12, 31, 16, 30, tzinfo=UTC), date(2026, 12, 31)),
        (datetime(2026, 12, 31, 17, 30, tzinfo=UTC), date(2027, 1, 1)),
    ],
)
def test_the_business_date_is_jakarta(now: datetime, today: date) -> None:
    assert jakarta_today(_FixedClock(now)) == today
