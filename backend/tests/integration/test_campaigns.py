"""Campaigns, what they cost and how posts did (docs/phase-8/DESIGN.md sections 4 and 7): who writes what,
a cost that is taken back and never changed, sales shown beside and never as the result, units kept apart."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, timedelta
from typing import Any

import asyncpg
import httpx
import pytest
from app.domains.clients.numbering import JAKARTA
from app.domains.marketing import calendar

from tests.conftest import Harness, SeedUser
from tests.integration.test_marketing_posts import change, created, get
from tests.integration.test_post_publications import ADDRESS, draft, photo, sent
from tests.integration.test_publications import act, approve
from tests.support.assets import all_audit_text, error_of, field_errors, last_denial
from tests.support.creative import Member, member
from tests.support.kopi import confirmed, create_order, order_body, sale_menu, susu
from tests.support.marketing import insert_post
from tests.support.stock import stock_events

CAMPAIGNS = "/api/v1/marketing/campaigns"
COSTS = "/api/v1/marketing/costs"
POSTS = "/api/v1/marketing/posts"
GOAL = "Es kopi susu lebih sering dipesan sore hari"


async def _member(
    harness: Harness, seed: SeedUser, units: Any, role: str, unit: str = "KOPI_RETAIL"
) -> Member:
    return await member(harness, seed, units, f"{role[:9]}_{unit[:3].lower()}", role, unit)


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await _member(harness, seed_user, business_units, "owner")


@pytest.fixture
async def marketer(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await _member(harness, seed_user, business_units, "marketing_operator")


@pytest.fixture
async def finance(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await _member(harness, seed_user, business_units, "finance")


@pytest.fixture
async def admin(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await _member(harness, seed_user, business_units, "administrator")


@pytest.fixture
async def sales(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await _member(harness, seed_user, business_units, "sales_cs")


@pytest.fixture
async def stranger(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    """Marketing rights, but in another unit."""
    return await _member(harness, seed_user, business_units, "marketing_operator", "STOCK_VIDEO")


def wib(harness: Harness) -> date:
    return harness.clock.now().astimezone(JAKARTA).date()


async def plan(who: Member, start: date, **values: Any) -> httpx.Response:
    body = {
        "business_unit_id": str(who.unit),
        "name": "Promo kemarau",
        "goal": GOAL,
        "starts_on": str(start),
        "ends_on": str(start + timedelta(days=13)),
        "planned_cost": "500000",
    }
    return await who.client.post(CAMPAIGNS, json=body | values)


async def planned(who: Member, start: date, **values: Any) -> dict[str, Any]:
    response = await plan(who, start, **values)
    assert response.status_code == 201, response.text
    made: dict[str, Any] = response.json()
    return made


async def read(who: Member, campaign: str) -> dict[str, Any]:
    response = await who.client.get(f"{CAMPAIGNS}/{campaign}")
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


async def spend(
    who: Member, campaign: str, day: date, key: str | None = None, **values: Any
) -> httpx.Response:
    return await who.client.post(
        f"{CAMPAIGNS}/{campaign}/costs",
        json={"kind": "IKLAN", "spent_on": str(day), "amount": "150000"} | values,
        headers={"Idempotency-Key": key or f"biaya-{uuid.uuid4().hex}"},
    )


async def reverse(
    who: Member, cost: str, key: str | None = None, reason: str = "Salah catat"
) -> httpx.Response:
    return await who.client.post(
        f"{COSTS}/{cost}/reverse",
        json={"reason": reason},
        headers={"Idempotency-Key": key or f"balik-{uuid.uuid4().hex}"},
    )


async def costs(who: Member, campaign: str) -> dict[str, Any]:
    response = await who.client.get(f"{CAMPAIGNS}/{campaign}/costs")
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


async def count_numbers(who: Member, post: str, day: date, **values: Any) -> httpx.Response:
    return await who.client.post(f"{POSTS}/{post}/metrics", json={"read_on": str(day)} | values)


async def put_online(conn: asyncpg.Connection, who: Member, by: Member, **values: Any) -> str:
    """A post of ``who``, approved by ``by`` and uploaded by hand."""
    post = await draft(conn, who, await photo(conn, who), **values)
    made = await sent(who, post)
    assert (await approve(by, made)).status_code == 200
    response = await act(who, made, "record", outcome="PUBLISHED", post_url=f"{ADDRESS}?i={uuid.uuid4().hex}")
    if response.status_code != 200:  # one address, one post
        address = f"https://www.instagram.com/p/{uuid.uuid4().hex[:11]}/"
        response = await act(who, made, "record", outcome="PUBLISHED", post_url=address)
    assert response.status_code == 200, response.text
    return post


# ---------------------------------------------------------------------- campaigns
async def test_a_campaign_is_planned_changed_put_away_and_brought_back(
    harness: Harness, marketer: Member, admin_db: asyncpg.Connection
) -> None:
    today = wib(harness)
    made = await planned(marketer, today)
    assert (made["name"], made["goal"], made["phase"], made["archived"]) == (
        "Promo kemarau",
        GOAL,
        "RUNNING",
        False,
    )
    assert (made["planned_cost"], made["spent"], made["promo"], made["version"]) == ("500000", "0", None, 1)
    assert made["posts"] == []

    later = await marketer.client.patch(
        f"{CAMPAIGNS}/{made['id']}",
        json={
            "expected_version": 1,
            "name": "Promo hujan",
            "starts_on": str(today + timedelta(days=1)),
            "planned_cost": None,
        },
    )
    assert later.status_code == 200, later.text
    changed = later.json()
    assert (changed["name"], changed["phase"], changed["planned_cost"], changed["version"]) == (
        "Promo hujan",
        "UPCOMING",
        None,
        2,
    )
    stale = await marketer.client.patch(
        f"{CAMPAIGNS}/{made['id']}", json={"expected_version": 1, "name": "Lain"}
    )
    assert error_of(stale) == (409, "VERSION_CONFLICT")

    async def move(step: str, version: int) -> httpx.Response:
        return await marketer.client.post(
            f"{CAMPAIGNS}/{made['id']}/{step}", json={"expected_version": version}
        )

    async def names(**params: Any) -> list[str]:
        listed = await marketer.client.get(CAMPAIGNS, params=params)
        return [row["name"] for row in listed.json()["items"]]

    assert (await move("archive", 2)).json()["archived"] is True
    assert (await names(), await names(archived=True)) == ([], ["Promo hujan"])
    refused = await marketer.client.patch(
        f"{CAMPAIGNS}/{made['id']}", json={"expected_version": 3, "name": "Lain"}
    )
    assert error_of(refused) == (409, "CAMPAIGN_ARCHIVED")
    assert (await move("restore", 3)).json()["archived"] is False
    assert await names() == ["Promo hujan"]
    actions = ("created", "updated", "archived", "restored")
    events = await stock_events(
        admin_db, "campaign", made["id"], *(f"marketing.campaign.{action}" for action in actions)
    )
    assert [action.rsplit(".")[-1] for action, _, _ in events] == list(actions)
    assert "Promo" not in await all_audit_text(admin_db)


async def test_a_campaign_ends_after_its_last_day(harness: Harness, marketer: Member) -> None:
    today = wib(harness)
    ends_today = await planned(marketer, today - timedelta(days=13))
    ended = await planned(marketer, today - timedelta(days=14))
    assert (ends_today["phase"], ended["phase"]) == ("RUNNING", "ENDED")


@pytest.mark.parametrize(
    ("values", "field", "code"),
    [
        ({"name": "   "}, "name", "too_short"),
        ({"goal": "satu\ndua"}, "goal", "control_characters"),
        ({"name": "Promo\u202e"}, "name", "bidi_control_characters"),
        ({"ends_on": "2020-01-01"}, "ends_on", "OUT_OF_RANGE"),
        ({"ends_on": "2099-01-01"}, "ends_on", "OUT_OF_RANGE"),
        ({"planned_cost": "1000000001"}, "planned_cost", "OUT_OF_RANGE"),
        ({"promo_id": str(uuid.uuid4())}, "promo_id", "NOT_FOUND"),
    ],
)
async def test_what_a_campaign_says_is_checked(
    harness: Harness, marketer: Member, values: dict[str, Any], field: str, code: str
) -> None:
    response = await plan(marketer, wib(harness), **values)
    assert response.status_code == 400, response.text
    assert field_errors(response) == [(field, code)]


async def test_a_campaign_goes_with_a_promo_of_its_unit(
    harness: Harness, owner: Member, admin_db: asyncpg.Connection
) -> None:
    menu = await sale_menu(owner, owner.unit, admin_db)
    today = wib(harness)
    promo = await owner.client.post(
        f"/api/v1/kopi/channels/{menu.pesan_antar['id']}/promos",
        json={"promo_percent": 20, "starts_on": str(today), "ends_on": str(today + timedelta(days=6))},
    )
    assert promo.status_code == 201, promo.text
    made = await planned(owner, today, promo_id=promo.json()["id"])
    assert made["promo"] == {
        "id": promo.json()["id"],
        "channel_name": menu.pesan_antar["name"],
        "promo_percent": 20,
        "starts_on": str(today),
        "ends_on": str(today + timedelta(days=6)),
        "ended": False,
    }


async def test_only_kopi_has_campaigns(
    harness: Harness, owner: Member, business_units: dict[str, uuid.UUID]
) -> None:
    for code in ("STOCK_VIDEO", "CLIENT_SERVICES"):
        refused = await plan(owner, wib(harness), business_unit_id=str(business_units[code]))
        assert error_of(refused) == (409, "NOT_A_KOPI_UNIT")


@pytest.mark.usefixtures("midday")
async def test_who_plans_and_who_only_reads(
    harness: Harness,
    marketer: Member,
    admin: Member,
    finance: Member,
    sales: Member,
    stranger: Member,
    admin_db: asyncpg.Connection,
) -> None:
    today = wib(harness)
    made = await planned(marketer, today)
    assert (await planned(admin, today, name="Dari admin"))["name"] == "Dari admin"
    for person in (finance, sales):
        assert error_of(await plan(person, today)) == (403, "PERMISSION_DENIED")
        denied = await last_denial(admin_db, person.user.id)
        assert denied == ("permission_denied", "marketing.campaign.create", "marketing.edit")
        for step, body in (("", {"name": "Lain"}), ("/archive", {})):
            method = "PATCH" if step == "" else "POST"
            refused = await person.client.request(
                method, f"{CAMPAIGNS}/{made['id']}{step}", json={"expected_version": 1} | body
            )
            assert error_of(refused) == (403, "PERMISSION_DENIED")
    # What it costs is for those who may know what campaigns cost; posts are for those who read marketing.
    seen = await read(sales, made["id"])
    assert (seen["planned_cost"], seen["spent"], seen["posts"], seen["sales"]) == (None, None, [], None)
    seen = await read(finance, made["id"])
    assert (seen["planned_cost"], seen["spent"], seen["posts"]) == ("500000", "0", None)
    assert seen["sales"]["net"] == "0"
    # Another unit's people get the answer for what does not exist.
    for id_ in (made["id"], uuid.uuid4()):
        assert error_of(await stranger.client.get(f"{CAMPAIGNS}/{id_}")) == (404, "NOT_FOUND")
        assert error_of(await stranger.client.get(f"{CAMPAIGNS}/{id_}/costs")) == (404, "NOT_FOUND")
        assert error_of(await spend(stranger, str(id_), today)) == (404, "NOT_FOUND")
    assert (await stranger.client.get(CAMPAIGNS)).json()["items"] == []


# ---------------------------------------------------------------------- posts and how they did
async def test_a_post_joins_a_campaign_at_any_time(
    harness: Harness, owner: Member, marketer: Member, stranger: Member, admin_db: asyncpg.Connection
) -> None:
    campaign = await planned(marketer, wib(harness))
    post = await created(marketer, campaign_id=campaign["id"])
    assert post["campaign"] == {"id": campaign["id"], "name": "Promo kemarau"}
    assert (await change(marketer, post, campaign_id=None)).json()["campaign"] is None

    online = await put_online(admin_db, marketer, owner)
    shown = await get(marketer, online)
    joined = await change(marketer, shown, campaign_id=campaign["id"])
    assert joined.status_code == 200, joined.text
    assert joined.json()["campaign"]["name"] == "Promo kemarau"
    for other in ({"title": "Lain"}, {"planned_at": "2026-12-30T10:00:00Z"}):
        both = await change(marketer, joined.json(), campaign_id=None, **other)
        assert error_of(both) == (409, "POST_IS_FROZEN")
    [row] = (await read(marketer, campaign["id"]))["posts"]
    assert (row["id"], row["state"], row["numbers"]) == (online, "PUBLISHED", None)

    archived = await planned(marketer, wib(harness), name="Lama")
    await marketer.client.post(f"{CAMPAIGNS}/{archived['id']}/archive", json={"expected_version": 1})
    for missing in (archived["id"], str(uuid.uuid4())):
        refused = await change(marketer, joined.json(), campaign_id=missing)
        assert field_errors(refused) == [("campaign_id", "NOT_FOUND")]


async def test_how_a_post_did_is_added_and_the_last_reading_counts(
    harness: Harness, owner: Member, marketer: Member, sales: Member, admin_db: asyncpg.Connection
) -> None:
    today = wib(harness)
    campaign = await planned(marketer, today)
    first = await put_online(admin_db, marketer, owner, campaign_id=uuid.UUID(campaign["id"]))
    second = await put_online(admin_db, marketer, owner, campaign_id=uuid.UUID(campaign["id"]))
    empty = await count_numbers(marketer, first, today)
    assert field_errors(empty) == [("views", "required")]
    recorded = await count_numbers(marketer, first, today, views=900, likes=40)
    assert recorded.status_code == 201, recorded.text
    recorded = await count_numbers(marketer, first, today, views=1200, likes=55, clicks=0)
    [latest, before] = recorded.json()["metrics"]
    assert (latest["views"], latest["likes"], latest["comments"], latest["clicks"]) == (1200, 55, None, 0)
    assert (before["views"], before["read_on"]) == (900, str(today))
    await count_numbers(marketer, second, today, views=300)

    shown = await read(sales, campaign["id"])
    by_id = {row["id"]: row["numbers"] for row in shown["posts"]}
    assert (by_id[first]["views"], by_id[second]["views"]) == (1200, 300)
    # A number nobody recorded stays unknown; the others add up.
    assert shown["numbers"] == {
        "posts_online": 2,
        "posts_with_numbers": 2,
        "views": 1500,
        "likes": 55,
        "comments": None,
        "shares": None,
        "clicks": 0,
        # How many posts each sum is of: a post whose likes nobody recorded is not one with none.
        "posts_counted": {"views": 2, "likes": 1, "comments": 0, "shares": 0, "clicks": 1},
    }
    [(_, _, metadata), *_] = await stock_events(admin_db, "social_post", first, "marketing.metrics.recorded")
    assert metadata["fields"] == ["likes", "views"]


async def test_numbers_need_a_post_that_went_online_and_a_day_that_was(
    harness: Harness,
    owner: Member,
    marketer: Member,
    sales: Member,
    finance: Member,
    stranger: Member,
    admin_db: asyncpg.Connection,
) -> None:
    today = wib(harness)
    waiting = str(await insert_post(admin_db, marketer.unit, marketer.user.id))
    assert error_of(await count_numbers(marketer, waiting, today, views=1)) == (409, "POST_NOT_ONLINE")
    online = await put_online(admin_db, marketer, owner)
    for day in (today + timedelta(days=1), today - timedelta(days=1)):
        refused = await count_numbers(marketer, online, day, views=1)
        assert field_errors(refused) == [("read_on", "OUT_OF_RANGE")]
    assert error_of(await count_numbers(sales, online, today, views=1)) == (403, "PERMISSION_DENIED")
    assert error_of(await count_numbers(finance, online, today, views=1)) == (403, "PERMISSION_DENIED")
    # Marketing rights in the stock unit open nothing there.
    assert error_of(await count_numbers(stranger, online, today, views=1)) == (404, "NOT_FOUND")


async def test_a_copy_joins_no_campaign_that_was_put_away(
    harness: Harness, marketer: Member, admin_db: asyncpg.Connection
) -> None:
    campaign = (await planned(marketer, wib(harness)))["id"]
    post = await insert_post(admin_db, marketer.unit, marketer.user.id, campaign_id=uuid.UUID(campaign))
    target = {"platform": "tiktok", "account_name": "@kopibukatutup"}
    joined = await marketer.client.post(f"{POSTS}/{post}/copy", json=target)
    assert joined.json()["campaign"]["id"] == campaign
    away = await marketer.client.post(f"{CAMPAIGNS}/{campaign}/archive", json={"expected_version": 1})
    assert away.status_code == 200, away.text
    alone = await marketer.client.post(f"{POSTS}/{post}/copy", json=target)
    assert (alone.status_code, alone.json()["campaign"]) == (201, None)
    assert (await read(marketer, campaign))["post_count"] == 2


async def test_a_campaign_says_when_not_all_its_posts_are_shown(
    harness: Harness, marketer: Member, admin_db: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(calendar, "MAX_PLANNED", 2)
    campaign = (await planned(marketer, wib(harness)))["id"]
    for shown, truncated in ((1, False), (2, False), (2, True)):
        await insert_post(admin_db, marketer.unit, marketer.user.id, campaign_id=uuid.UUID(campaign))
        seen = await read(marketer, campaign)
        assert (len(seen["posts"]), seen["posts_truncated"]) == (shown, truncated)
    assert seen["post_count"] == 3


async def test_a_promo_past_its_last_day_is_over(
    harness: Harness, owner: Member, admin_db: asyncpg.Connection
) -> None:
    """Nobody has to end a promo by hand on its last day."""
    menu = await sale_menu(owner, owner.unit, admin_db)
    today = wib(harness)
    harness.clock.offset = -timedelta(days=1)
    over = {}
    for channel, last in ((menu.pesan_antar, today - timedelta(days=1)), (menu.langsung, today)):
        promo = await owner.client.post(
            f"/api/v1/kopi/channels/{channel['id']}/promos",
            json={"promo_percent": 20, "starts_on": str(today - timedelta(days=1)), "ends_on": str(last)},
        )
        assert promo.status_code == 201, promo.text
        made = await planned(owner, today, promo_id=promo.json()["id"])
        assert made["promo"]["ended"] is False
        over[last] = made["id"]
    harness.clock.offset = timedelta(0)
    assert {last: (await read(owner, id_))["promo"]["ended"] for last, id_ in over.items()} == {
        today - timedelta(days=1): True,
        today: False,
    }


# ---------------------------------------------------------------------- costs
async def test_a_cost_is_recorded_once_and_taken_back_once(
    harness: Harness, marketer: Member, finance: Member, admin_db: asyncpg.Connection
) -> None:
    today = wib(harness)
    campaign = (await planned(marketer, today))["id"]
    first = await spend(marketer, campaign, today, "biaya-0001", note="Iklan Instagram")
    assert first.status_code == 201, first.text
    again = await spend(marketer, campaign, today, "biaya-0001", note="Iklan Instagram")
    assert (again.status_code, again.json()["id"]) == (201, first.json()["id"])
    assert again.headers["Idempotent-Replayed"] == "true"
    other = await spend(marketer, campaign, today, "biaya-0001", amount="160000")
    assert error_of(other) == (409, "IDEMPOTENCY_KEY_REUSED")
    second = (await spend(finance, campaign, today - timedelta(days=3), kind="JASA", amount="75000")).json()
    assert (await read(marketer, campaign))["spent"] == "225000"

    back = await reverse(finance, first.json()["id"], "balik-0001")
    assert back.status_code == 200, back.text
    assert back.json()["reversal"]["reason"] == "Salah catat"
    assert (await reverse(finance, first.json()["id"], "balik-0001")).status_code == 200
    assert error_of(await reverse(finance, first.json()["id"])) == (409, "COST_ALREADY_REVERSED")
    seen = await costs(finance, campaign)
    assert [(row["id"], row["reversal"] is None) for row in seen["items"]] == [
        (first.json()["id"], False),
        (second["id"], True),
    ]
    assert (seen["spent"], seen["planned_cost"]) == ("75000", "500000")
    # The day of the mistake is the day it is taken back on: every month's total is right.
    assert (
        await admin_db.fetchval("SELECT count(DISTINCT spent_on) FROM app.expenses WHERE kind = 'IKLAN'") == 1
    )
    events = await stock_events(
        admin_db, "expense", first.json()["id"], "marketing.cost.recorded", "marketing.cost.reversed"
    )
    assert [metadata["amount"] for _, _, metadata in events] == ["150000", "150000"]
    assert "Iklan Instagram" not in await all_audit_text(admin_db)


async def test_two_people_take_one_cost_back(harness: Harness, marketer: Member, finance: Member) -> None:
    campaign = (await planned(marketer, wib(harness)))["id"]
    cost = (await spend(marketer, campaign, wib(harness))).json()["id"]
    answers = await asyncio.gather(reverse(marketer, cost), reverse(finance, cost))
    assert sorted(answer.status_code for answer in answers) == [200, 409]
    assert (await costs(finance, campaign))["spent"] == "0"


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"amount": "0"}, "amount"),
        ({"amount": "-5000"}, "amount"),
        ({"amount": "1500.5"}, "amount"),
        ({"amount": "1000000001"}, "amount"),
        ({"kind": "GAJI"}, "kind"),
        ({"note": "a\u200bb"}, "note"),
        ({"spent_on": "2019-12-31"}, "spent_on"),
    ],
)
async def test_what_a_cost_says_is_checked(
    harness: Harness, marketer: Member, values: dict[str, Any], field: str
) -> None:
    campaign = (await planned(marketer, wib(harness)))["id"]
    refused = await spend(marketer, campaign, wib(harness), **values)
    assert [name for name, _ in field_errors(refused)] == [field]
    tomorrow = await spend(marketer, campaign, wib(harness) + timedelta(days=1))
    assert field_errors(tomorrow) == [("spent_on", "OUT_OF_RANGE")]


async def test_who_records_costs_and_who_only_sees_them(
    harness: Harness, marketer: Member, admin: Member, sales: Member, admin_db: asyncpg.Connection
) -> None:
    today = wib(harness)
    campaign = (await planned(marketer, today))["id"]
    cost = (await spend(marketer, campaign, today)).json()["id"]
    assert (await costs(admin, campaign))["spent"] == "150000"
    assert error_of(await spend(admin, campaign, today)) == (403, "PERMISSION_DENIED")
    denied = await last_denial(admin_db, admin.user.id)
    assert denied == ("permission_denied", "marketing.cost.record", "marketing.costs.record")
    assert error_of(await reverse(admin, cost)) == (403, "PERMISSION_DENIED")
    assert error_of(await sales.client.get(f"{CAMPAIGNS}/{campaign}/costs")) == (403, "PERMISSION_DENIED")
    assert error_of(await spend(sales, campaign, today)) == (403, "PERMISSION_DENIED")
    assert error_of(await reverse(sales, cost)) == (403, "PERMISSION_DENIED")


async def test_one_key_at_the_same_moment_records_one_cost_and_is_each_persons_own(
    harness: Harness, marketer: Member, finance: Member
) -> None:
    today = wib(harness)
    campaign = (await planned(marketer, today))["id"]
    answers = await asyncio.gather(*(spend(marketer, campaign, today, "biaya-0001") for _ in range(3)))
    assert {answer.status_code for answer in answers} == {201}
    assert len({answer.json()["id"] for answer in answers}) == 1
    other = await spend(finance, campaign, today, "biaya-0001")
    assert other.status_code == 201, other.text
    assert (await costs(finance, campaign))["spent"] == "300000"


async def test_a_forgotten_cost_fits_a_campaign_that_was_put_away(harness: Harness, marketer: Member) -> None:
    today = wib(harness)
    campaign = (await planned(marketer, today))["id"]
    away = await marketer.client.post(f"{CAMPAIGNS}/{campaign}/archive", json={"expected_version": 1})
    assert away.status_code == 200, away.text
    assert (await spend(marketer, campaign, today)).status_code == 201


async def test_costs_of_the_coffee_shop_are_closed_to_another_unit(
    harness: Harness, marketer: Member, stranger: Member
) -> None:
    campaign = (await planned(marketer, wib(harness)))["id"]
    cost = (await spend(marketer, campaign, wib(harness))).json()["id"]
    assert error_of(await reverse(stranger, cost)) == (404, "NOT_FOUND")
    assert (await costs(marketer, campaign))["spent"] == "150000"


# ---------------------------------------------------------------------- sales beside costs
async def test_sales_of_the_period_stand_beside_the_costs(
    harness: Harness, owner: Member, marketer: Member, finance: Member, admin_db: asyncpg.Connection
) -> None:
    """The same figures as the Kopi report, only for those who may read it, up to today."""
    menu = await sale_menu(owner, owner.unit, admin_db)
    made = await create_order(owner.client, order_body(owner.unit, menu.langsung, susu(menu)))
    order = await confirmed(owner.client, made, made["totals"]["total"], "jual-0001")
    today = date.fromisoformat(order["business_date"])
    running = await planned(marketer, today)
    before = await planned(marketer, today - timedelta(days=20))
    coming = await planned(marketer, today + timedelta(days=3))
    report = await finance.client.get(
        "/api/v1/kopi/reports/period",
        params={"business_unit_id": str(owner.unit), "from": str(today), "to": str(today)},
    )
    assert report.status_code == 200, report.text
    for reader in (owner, finance):
        shown = await read(reader, running["id"])
        assert shown["sales"] == {
            "from": str(today),
            "to": str(today),
            "order_count": 1,
            "net": report.json()["summary"]["net"],
        }
        assert (await read(reader, before["id"]))["sales"]["order_count"] == 0
        assert (await read(reader, coming["id"]))["sales"] is None
    assert (await read(marketer, running["id"]))["sales"] is None
