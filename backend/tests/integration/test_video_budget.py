"""The budget of automatic video (docs/phase-7/DESIGN.md section 6): every call is reserved first, within what
one version may cost and what all videos may cost in a day. A call that only has to wait for others is told
apart from one that will never fit."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from app.domains.agents import budget as agents
from app.domains.agents.budget import BudgetExceeded, Reservation, close_failed_call, settle
from app.domains.agents.pricing import TokenUsage
from app.domains.video.budget import BudgetBusy, reserve_video, settle_abandoned_videos, version_cost
from app.infrastructure.db import Database, RlsContext

from tests.conftest import Harness, SeedUser
from tests.support.agents import create_task, make_worker, record_spend, signed_in, start_run
from tests.support.video import insert_project, insert_version

WIB = 7 * 60


class Videos:
    """Reserves as the agent worker does."""

    def __init__(self, database: Database, unit: uuid.UUID, owner: uuid.UUID, now: datetime) -> None:
        self.database, self.unit, self.owner, self.now = database, unit, owner, now

    def session(self) -> Any:
        return self.database.session(RlsContext(user_id=None, business_unit_ids=frozenset({self.unit})))

    async def reserve(self, version: uuid.UUID, amount: str, **limits: Any) -> Reservation:
        async with self.session() as session, session.begin():
            return await reserve_video(
                session,
                version_id=version,
                business_unit_id=self.unit,
                requested_by=self.owner,
                call="SCENE",
                model_id="claude-opus-5-5",
                amount=Decimal(amount),
                now=limits.pop("now", self.now),
                version_budget=Decimal(limits.pop("version_budget", "5.00")),
                daily_budget=Decimal(limits.pop("daily_budget", "8.00")),
                offset_minutes=WIB,
            )

    async def settle(self, reservation: Reservation, cost: str) -> None:
        async with self.session() as session, session.begin():
            assert await settle(
                session,
                reservation,
                cost=Decimal(cost),
                usage=TokenUsage(input_tokens=10, output_tokens=20),
                model_id="claude-opus-5-5",
                request_id="req_1",
                stop_reason="end_turn",
                outcome="ok",
                now=self.now,
            )


@pytest.fixture
async def videos(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Videos:
    owner = await seed_user("OWNER")
    return Videos(
        make_worker(harness).ctx.database, business_units["STOCK_VIDEO"], owner.id, harness.clock.now()
    )


@pytest.fixture
async def version(videos: Videos, admin_db: asyncpg.Connection) -> uuid.UUID:
    return await new_version(videos, admin_db)


async def new_version(videos: Videos, admin_db: asyncpg.Connection) -> uuid.UUID:
    project = await insert_project(admin_db, videos.unit, videos.owner)
    return await insert_version(admin_db, videos.unit, project, videos.owner)


async def test_a_reservation_names_the_version_and_the_call(
    videos: Videos, version: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    reservation = await videos.reserve(version, "0.75")
    row = await admin_db.fetchrow("SELECT * FROM app.model_usage_ledger")
    assert (row["id"], row["video_version_id"]) == (reservation.ledger_id, version)
    assert (row["run_id"], row["eval_run_id"], row["agent_key"]) == (None, None, "video.scene")
    assert (row["status"], row["reserved_usd"]) == ("RESERVED", Decimal("0.75"))
    async with videos.session() as session:
        assert await version_cost(session, version) == Decimal("0.75")


async def test_a_call_that_fits_alone_waits_and_one_that_never_fits_fails(
    videos: Videos, version: uuid.UUID
) -> None:
    first = await videos.reserve(version, "3.00")
    with pytest.raises(BudgetBusy) as busy:
        await videos.reserve(version, "2.50")
    assert busy.value.scope == "video"
    with pytest.raises(BudgetExceeded) as never:
        await videos.reserve(version, "5.01")
    assert never.value.scope == "video"
    await videos.settle(first, "0.40")
    await videos.reserve(version, "2.50")  # the first call left room
    with pytest.raises(BudgetExceeded) as spent:
        await videos.reserve(version, "4.61")
    assert spent.value.scope == "video"


async def test_the_daily_limit_counts_every_video_and_no_agent_run(
    videos: Videos, version: uuid.UUID, admin_db: asyncpg.Connection, harness: Harness, seed_user: SeedUser
) -> None:
    _, client = await signed_in(harness, seed_user, "stock", ("stock_operator", "STOCK_VIDEO"))
    run = (await start_run(client, (await create_task(client, videos.unit))["id"])).json()["id"]
    await record_spend(
        admin_db,
        run_id=run,
        business_unit_id=videos.unit,
        user_id=videos.owner,
        amount=Decimal("4.90"),
    )
    other = await new_version(videos, admin_db)
    await videos.settle(await videos.reserve(other, "4.00"), "4.00")
    held = await videos.reserve(version, "2.00")
    with pytest.raises(BudgetBusy) as busy:
        await videos.reserve(version, "2.50")
    assert busy.value.scope == "video_daily"
    with pytest.raises(BudgetExceeded) as never:
        await videos.reserve(version, "4.50")
    assert never.value.scope == "video_daily"
    await videos.reserve(version, "2.50", now=videos.now + timedelta(days=1))
    async with videos.session() as session:
        spent = await agents.day_spend(session, now=videos.now, offset_minutes=WIB)
    assert spent == Decimal("4.90")
    assert held.amount == Decimal("2.00")


async def test_two_reservations_at_once_never_pass_the_limit(
    videos: Videos, version: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    outcomes = await asyncio.gather(
        *(videos.reserve(version, "1.00", version_budget="2.50") for _ in range(6)), return_exceptions=True
    )
    kept = [item for item in outcomes if isinstance(item, Reservation)]
    assert len(kept) == 2
    assert all(isinstance(item, BudgetBusy) for item in outcomes if not isinstance(item, Reservation))
    assert await admin_db.fetchval("SELECT sum(reserved_usd) FROM app.model_usage_ledger") == Decimal(2)


async def test_the_simulator_is_never_held_up(videos: Videos, version: uuid.UUID) -> None:
    await videos.settle(await videos.reserve(version, "5.00"), "5.00")
    await videos.reserve(version, "0")


async def test_a_call_that_never_left_gives_its_reservation_back(videos: Videos, version: uuid.UUID) -> None:
    reservation = await videos.reserve(version, "5.00")
    async with videos.session() as session, session.begin():
        cost = await close_failed_call(
            session, reservation, billable=False, request_id=None, outcome="connect_failed", now=videos.now
        )
    assert cost == 0
    await videos.reserve(version, "5.00")


async def test_a_worker_that_died_leaves_the_full_reservation_as_the_bill(
    videos: Videos, version: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    other = await new_version(videos, admin_db)
    await videos.reserve(version, "0.75")
    await videos.reserve(other, "0.50")
    later = videos.now + timedelta(minutes=20)
    async with videos.session() as session, session.begin():
        assert await settle_abandoned_videos(session, older_than=videos.now, now=later) == 0
        assert (
            await settle_abandoned_videos(
                session, older_than=videos.now + timedelta(minutes=1), now=later, version_id=version
            )
            == 1
        )
    rows = await admin_db.fetch(
        "SELECT status, cost_usd, outcome FROM app.model_usage_ledger ORDER BY reserved_usd"
    )
    assert [tuple(row) for row in rows] == [
        ("RESERVED", None, None),
        ("SETTLED", Decimal("0.75"), "abandoned"),
    ]
