"""Order numbers ``PSN/YYYYMMDD/NNNN`` per Kopi unit and business date, without gaps: the counter moves in the
same transaction as the confirmation, so a rolled back confirmation gives its number back
(docs/phase-5/DESIGN.md section 5.3; IMPLEMENTATION_PLAN.md Task 8)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date

import asyncpg
import pytest
from app.core.config import to_asyncpg_url
from app.domains.kopi.numbering import next_order_number
from app.infrastructure.db import Database, RlsContext
from sqlalchemy.exc import DBAPIError

from tests.conftest import TestDatabase

DAY = date(2026, 12, 23)


@pytest.fixture
async def database(test_database: TestDatabase):  # type: ignore[no-untyped-def]
    db = Database(to_asyncpg_url(test_database.app_url), pool_size=20, max_overflow=5)
    try:
        yield db
    finally:
        await db.dispose()


def _scope(unit: uuid.UUID) -> RlsContext:
    return RlsContext(user_id=None, business_unit_ids=frozenset({unit}))


async def _take(database: Database, unit: uuid.UUID, on: date, *, commit: bool = True) -> str:
    async with database.session(_scope(unit)) as session:
        number = await next_order_number(session, unit, on)
        if commit:
            await session.commit()
        return number


async def test_twenty_parallel_confirmations_get_0001_to_0020(
    database: Database, business_units: dict[str, uuid.UUID]
) -> None:
    unit = business_units["KOPI_RETAIL"]
    numbers = await asyncio.gather(*(_take(database, unit, DAY) for _ in range(20)))
    assert len(set(numbers)) == 20
    assert sorted(numbers) == [f"PSN/20261223/{n:04d}" for n in range(1, 21)]


async def test_a_rolled_back_confirmation_uses_no_number(
    database: Database, business_units: dict[str, uuid.UUID]
) -> None:
    unit = business_units["KOPI_RETAIL"]
    assert await _take(database, unit, DAY) == "PSN/20261223/0001"
    assert await _take(database, unit, DAY, commit=False) == "PSN/20261223/0002"
    assert await _take(database, unit, DAY) == "PSN/20261223/0002"


async def test_each_business_date_and_unit_counts_on_its_own(
    database: Database, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    kopi, other = business_units["KOPI_RETAIL"], business_units["CLIENT_SERVICES"]
    assert await _take(database, kopi, DAY) == "PSN/20261223/0001"
    assert await _take(database, kopi, date(2026, 12, 24)) == "PSN/20261224/0001"
    assert await _take(database, kopi, DAY) == "PSN/20261223/0002"
    assert await _take(database, other, DAY) == "PSN/20261223/0001"  # the counter is per unit, too
    rows = await admin_db.fetch(
        "SELECT business_unit_id, business_date, last_value FROM app.kopi_order_counters "
        "ORDER BY business_date, last_value"
    )
    assert {(row["business_unit_id"], row["business_date"], row["last_value"]) for row in rows} == {
        (kopi, DAY, 2),
        (kopi, date(2026, 12, 24), 1),
        (other, DAY, 1),
    }


async def test_numbers_past_9999_keep_every_digit(
    database: Database, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    unit = business_units["KOPI_RETAIL"]
    await admin_db.execute(
        "INSERT INTO app.kopi_order_counters (business_unit_id, business_date, last_value) "
        "VALUES ($1, $2, 9999)",
        unit,
        DAY,
    )
    assert await _take(database, unit, DAY) == "PSN/20261223/10000"


async def test_a_unit_never_moves_the_counter_of_another(
    database: Database, business_units: dict[str, uuid.UUID]
) -> None:
    """Row-level security: a session scoped to Client Services cannot number a Kopi order."""
    kopi, other = business_units["KOPI_RETAIL"], business_units["CLIENT_SERVICES"]
    async with database.session(_scope(other)) as session:
        with pytest.raises(DBAPIError, match="row-level security"):
            await next_order_number(session, kopi, DAY)
