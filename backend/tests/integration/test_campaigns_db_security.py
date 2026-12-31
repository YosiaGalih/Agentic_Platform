"""Database-level defences of campaigns, their costs and how posts did (docs/phase-8/DESIGN.md sections 4 and
8), as the real roles.

* A campaign belongs to the Kopi unit and is never removed.
* A cost is added and never changed; a wrong one is taken back by one row that mirrors it, once.
* How a post did is added, never changed, and only of a post that went online.
* A post may be put into a campaign at any time: that is a label of the plan, not of what was approved.
* The scheduler reads titles and times of posts to remind the Owner, and nothing of their text or of money.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import asyncpg
import pytest

from tests.integration.test_publications_db_security import change
from tests.integration.test_video_db_security import (
    CheckFailed,
    Denied,
    Duplicate,
    ForeignKeyFailed,
    _connected,
)
from tests.integration.test_video_finals_db_security import owner, roles  # noqa: F401
from tests.support.campaigns import insert_campaign, insert_expense, insert_metrics
from tests.support.creative import insert_asset
from tests.support.marketing import insert_post, insert_post_asset
from tests.support.publishing import insert_publication
from tests.support.video import DAY

TABLES = ("campaigns", "expenses", "post_metrics")

type Roles = dict[str, asyncpg.Connection]


@pytest.fixture
def unit(business_units: dict[str, uuid.UUID]) -> uuid.UUID:
    return business_units["KOPI_RETAIL"]


async def online(
    conn: asyncpg.Connection, unit: uuid.UUID, person: uuid.UUID, status: str = "PUBLISHED"
) -> uuid.UUID:
    """A post with a publication in ``status``."""
    photo = (await insert_asset(conn, unit, person, kind="IMAGE", rights="CONFIRMED")).version_id
    post = await insert_post(conn, unit, person)
    await insert_post_asset(conn, unit, post, photo)
    await insert_publication(
        conn,
        unit,
        person,
        photo,
        platform_key="instagram",
        people_confirmed=True,
        status=status,
        social_post_id=post,
    )
    return post


async def test_only_the_api_touches_them_and_only_for_kopi(
    roles: Roles,  # noqa: F811
    business_units: dict[str, uuid.UUID],
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    for role in ("agent", "media", "scheduler"):
        for table in TABLES:
            with pytest.raises(Denied):
                await roles[role].execute(f"SELECT id FROM app.{table}")
    for code in ("STOCK_VIDEO", "CLIENT_SERVICES"):
        with pytest.raises(CheckFailed):
            await insert_campaign(roles["api"], business_units[code], owner)
    campaign = await insert_campaign(roles["api"], unit, owner)
    await change(roles["api"], "campaigns", campaign, name="Promo hujan", archived_at=DAY, version=2)
    for role in ("api", "superuser"):
        with pytest.raises(Denied):
            await roles[role].execute("DELETE FROM app.campaigns WHERE id = $1", campaign)
        with pytest.raises(Denied):
            await change(roles[role], "campaigns", campaign, created_by=uuid.uuid4())


@pytest.mark.parametrize(
    "values",
    [
        {"starts_on": date(2026, 12, 31), "ends_on": date(2026, 12, 30)},
        {"starts_on": date(2026, 1, 1), "ends_on": date(2027, 1, 2)},
        {"planned_cost": -1},
        {"planned_cost": 1_000_000_001},
        {"name": "  "},
        {"goal": ""},
    ],
)
async def test_a_campaign_has_a_period_a_goal_and_a_sensible_plan(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
    values: dict[str, Any],
) -> None:
    with pytest.raises(CheckFailed):
        await insert_campaign(roles["api"], unit, owner, **values)


async def test_a_cost_is_added_and_taken_back_once_and_never_changed(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    api = roles["api"]
    campaign = await insert_campaign(api, unit, owner)
    other = await insert_campaign(api, unit, owner, name="Lain")
    cost = await insert_expense(api, unit, owner, campaign)
    for wrong in (
        {"amount": 0},
        {"amount": -150_000},
        {"amount": 1_000_000_001},
        {"kind": "GAJI"},
        {"campaign_id": None},
        {"currency_code": "USD"},
    ):
        with pytest.raises(CheckFailed):
            await insert_expense(api, unit, owner, campaign, **wrong)
    for role in ("api", "superuser"):
        with pytest.raises(Denied):
            await change(roles[role], "expenses", cost, amount=1)
        with pytest.raises(Denied):
            await roles[role].execute("DELETE FROM app.expenses WHERE id = $1", cost)
    back = {"reverses_id": cost, "amount": -150_000, "note": "Salah catat"}
    for wrong in (
        {"amount": -150_001},
        {"amount": 150_000},
        {"kind": "JASA"},
        {"campaign_id": other},
        {"note": None},
    ):
        with pytest.raises(CheckFailed):
            await insert_expense(api, unit, owner, campaign, **back | wrong)
    reversal = await insert_expense(api, unit, owner, campaign, **back)
    with pytest.raises(Duplicate):
        await insert_expense(api, unit, owner, campaign, **back)
    with pytest.raises(CheckFailed):  # what took a cost back is not taken back
        await insert_expense(
            api, unit, owner, campaign, reverses_id=reversal, amount=150_000, note="Bolak-balik"
        )
    assert await api.fetchval("SELECT sum(amount) FROM app.expenses WHERE campaign_id = $1", campaign) == 0


async def test_an_idempotency_key_records_one_cost(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    campaign = await insert_campaign(roles["api"], unit, owner)
    await insert_expense(roles["api"], unit, owner, campaign, idempotency_key="biaya-0001")
    with pytest.raises(Duplicate):
        await insert_expense(roles["api"], unit, owner, campaign, idempotency_key="biaya-0001")


async def test_only_a_post_that_went_online_has_numbers_and_they_stay(
    roles: Roles,  # noqa: F811
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    api = roles["api"]
    for status in ("WAITING", "APPROVED", "DECLINED", "WITHDRAWN"):
        with pytest.raises(CheckFailed):
            await insert_metrics(api, unit, owner, await online(admin_db, unit, owner, status))
    for status in ("PUBLISHED", "REMOVED"):
        post = await online(admin_db, unit, owner, status)
        reading = await insert_metrics(api, unit, owner, post, likes=0)
        await insert_metrics(api, unit, owner, post)  # the same day again: the later one counts
        for role in ("api", "superuser"):
            with pytest.raises(Denied):
                await change(roles[role], "post_metrics", reading, views=9)
            with pytest.raises(Denied):
                await roles[role].execute("DELETE FROM app.post_metrics WHERE id = $1", reading)
        for wrong in ({"views": None}, {"views": -1}):
            with pytest.raises(CheckFailed):
                await insert_metrics(api, unit, owner, post, **wrong)


@pytest.mark.parametrize("status", ["WAITING", "APPROVED", "PUBLISHED", "REMOVED"])
async def test_a_sent_post_may_still_join_a_campaign(
    roles: Roles,  # noqa: F811
    admin_db: asyncpg.Connection,
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
    status: str,
) -> None:
    campaign = await insert_campaign(admin_db, unit, owner)
    post = await online(admin_db, unit, owner, status)
    await change(roles["api"], "social_posts", post, campaign_id=campaign, updated_at=DAY, version=2)
    with pytest.raises(Denied):  # nothing else slips in with it
        await change(roles["api"], "social_posts", post, campaign_id=None, caption="Teks lain")
    if status in ("PUBLISHED", "REMOVED"):
        with pytest.raises(Denied):
            await change(roles["api"], "social_posts", post, campaign_id=None, planned_at=None)
    else:
        await change(roles["api"], "social_posts", post, campaign_id=None, planned_at=None)


async def test_a_post_joins_a_campaign_of_its_own_unit(
    roles: Roles,  # noqa: F811
    business_units: dict[str, uuid.UUID],
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    campaign = await insert_campaign(roles["api"], unit, owner)
    with pytest.raises(ForeignKeyFailed):
        await insert_post(roles["api"], business_units["STOCK_VIDEO"], owner, campaign_id=campaign)


async def test_the_scheduler_sees_when_posts_are_due_and_not_what_they_say(
    roles: Roles,  # noqa: F811
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    scheduler = roles["scheduler"]
    await insert_post(roles["api"], unit, owner)
    await scheduler.fetch(
        "SELECT id, business_unit_id, title, status, planned_at, discarded_at FROM app.social_posts"
    )
    await scheduler.fetch("SELECT id, business_unit_id, social_post_id, status FROM app.publications")
    for table, column in (
        ("social_posts", "caption"),
        ("social_posts", "account_name"),
        ("social_posts", "note"),
        ("publications", "caption"),
        ("publications", "account_name"),
        ("publications", "post_url"),
    ):
        with pytest.raises(Denied):
            await scheduler.fetch(f"SELECT {column} FROM app.{table}")
    with pytest.raises(Denied):
        await change(scheduler, "social_posts", uuid.uuid4(), title="x")


async def test_the_tables_keep_units_apart(
    test_database: Any,
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
    unit: uuid.UUID,
    owner: uuid.UUID,  # noqa: F811
) -> None:
    campaign = await insert_campaign(admin_db, unit, owner)
    await insert_expense(admin_db, unit, owner, campaign)
    await insert_metrics(admin_db, unit, owner, await online(admin_db, unit, owner))
    async with _connected(test_database.app_url, business_units["STOCK_VIDEO"]) as elsewhere:
        for table in TABLES:
            assert await elsewhere.fetchval(f"SELECT count(*) FROM app.{table}") == 0, table
        with pytest.raises(Denied):
            await insert_campaign(elsewhere, unit, owner)
        with pytest.raises((Denied, CheckFailed)):
            await insert_expense(elsewhere, unit, owner, campaign)
    async with _connected(test_database.app_url, unit) as here:
        for table in TABLES:
            assert await here.fetchval(f"SELECT count(*) FROM app.{table}") == 1, table
