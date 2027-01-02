"""Client Services cards on the office overview (docs/phase-4/DESIGN.md section 5.14; IMPLEMENTATION_PLAN.md
Task 14): counts only, each one shown to holders of the permission that acts on it in that unit and ``null``
to everyone else; units other than Client Services carry no cards."""

from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta
from typing import Any

import asyncpg
import pytest
from app.domains.clients.numbering import JAKARTA, jakarta_today

from tests.conftest import Harness, SeedUser, login
from tests.support.clients import (
    accepted_project,
    create_client,
    create_quote,
    ready_unit,
    seed_invoice,
    seed_payment,
    seed_refund,
    submit_quote,
)
from tests.support.creative import Member, member
from tests.support.kopi import (
    ITEMS,
    ORDERS,
    STOCK_COUNTS,
    botol,
    business_day,
    confirmed,
    create_order,
    key,
    order_body,
    sale_menu,
    susu,
    update_body,
)
from tests.support.marketing import insert_post, insert_sent_post

OVERVIEW = "/api/v1/office/overview"
CARDS = (
    "quotes_pending_approval",
    "payments_pending_verification",
    "refunds_pending_approval",
    "withholding_refs_missing",
    "receivables_overdue",
    "milestones_overdue",
)


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "CLIENT_SERVICES")


@pytest.fixture
async def sales(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "sales", "sales_cs", "CLIENT_SERVICES")


@pytest.fixture
async def finance(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "keuangan", "finance", "CLIENT_SERVICES")


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "CLIENT_SERVICES")


@pytest.fixture
async def client(owner: Member, sales: Member) -> dict[str, Any]:
    await ready_unit(owner)
    return await create_client(sales.client, sales.unit)


async def cards_of(who: Member) -> dict[str, Any]:
    response = await who.client.get(OVERVIEW)
    assert response.status_code == 200, response.text
    return {unit["code"]: unit["client_cards"] for unit in response.json()["business_units"]}


def only(**shown: int) -> dict[str, int | None]:
    return {card: shown.get(card) for card in CARDS}


async def test_client_cards_count_only_what_each_reader_may_act_on(
    harness: Harness,
    owner: Member,
    sales: Member,
    finance: Member,
    creative: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    today = jakarta_today(harness.clock)
    quote, project = await accepted_project(harness, sales, owner, client)
    issuer = {"issued_by": finance.user.id}
    await seed_invoice(
        admin_db, quote["id"], kind="DP", amount="1000000", due_on=today - timedelta(days=1), **issuer
    )
    final = await seed_invoice(admin_db, quote["id"], kind="FINAL", amount="1000000", due_on=today, **issuer)
    settled, _ = await accepted_project(harness, sales, owner, client)
    paid_late = await seed_invoice(
        admin_db, settled["id"], kind="DP", amount="500000", due_on=today - timedelta(days=5), **issuer
    )
    paid = {"recorded_by": sales.user.id, "verified_by": finance.user.id}
    await seed_payment(admin_db, paid_late, cash="500000", **paid)
    await seed_payment(
        admin_db, final, cash="100000", status="PENDING_VERIFICATION", recorded_by=sales.user.id
    )
    await seed_payment(
        admin_db, final, cash="490000", withholding="10000", **paid
    )  # bukti potong still missing
    await seed_payment(admin_db, final, cash="98000", withholding="2000", withholding_ref="BP-0001", **paid)
    await seed_refund(
        admin_db,
        project["id"],
        amount="50000",
        status="REQUESTED",
        requested_by=finance.user.id,
        decided_by=owner.user.id,
    )
    await seed_refund(
        admin_db,
        project["id"],
        amount="50000",
        status="APPROVED",
        requested_by=finance.user.id,
        decided_by=owner.user.id,
    )
    pending = await create_quote(sales.client, client_id=client["id"])
    await submit_quote(sales.client, pending)
    await create_quote(sales.client, client_id=client["id"])  # a draft waits for nobody
    milestones = f"/api/v1/client-projects/{project['id']}/milestones"
    for title, due_on in (("Storyboard", today - timedelta(days=2)), ("Final cut", today)):
        added = await sales.client.post(milestones, json={"title": title, "due_on": due_on.isoformat()})
        assert added.status_code == 201, added.text

    everything = only(
        quotes_pending_approval=1,
        payments_pending_verification=1,
        refunds_pending_approval=1,
        withholding_refs_missing=1,
        receivables_overdue=1,
        milestones_overdue=1,
    )
    owner_cards = await cards_of(owner)
    assert owner_cards["CLIENT_SERVICES"] == everything
    assert owner_cards["STOCK_VIDEO"] is None
    assert (await cards_of(finance))["CLIENT_SERVICES"] == only(
        payments_pending_verification=1,
        withholding_refs_missing=1,
        receivables_overdue=1,
        milestones_overdue=1,
    )
    assert (await cards_of(creative)) == {"CLIENT_SERVICES": only(milestones_overdue=1)}  # no money numbers
    assert (await cards_of(sales))["CLIENT_SERVICES"] == only(milestones_overdue=1)


async def test_a_cancelled_project_leaves_the_overdue_cards(
    harness: Harness,
    owner: Member,
    sales: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    today = jakarta_today(harness.clock)
    quote, project = await accepted_project(harness, sales, owner, client)
    await seed_invoice(
        admin_db,
        quote["id"],
        kind="DP",
        amount="1000000",
        issued_by=finance.user.id,
        state="CLOSED",
        due_on=today - timedelta(days=3),
    )
    added = await sales.client.post(
        f"/api/v1/client-projects/{project['id']}/milestones",
        json={"title": "Storyboard", "due_on": (today - timedelta(days=1)).isoformat()},
    )
    assert added.status_code == 201, added.text
    await admin_db.execute(
        "UPDATE app.client_projects SET lifecycle = 'CANCELLED', cancelled_by = $2, cancelled_at = now(), "
        "cancel_reason = 'Klien mundur', cancel_step_up_at = now() WHERE id = $1",
        uuid.UUID(project["id"]),
        owner.user.id,
    )

    cards = (await cards_of(owner))["CLIENT_SERVICES"]

    assert (cards["receivables_overdue"], cards["milestones_overdue"]) == (0, 0)


# ---------------------------------------------------------------------- the content calendar (Phase 8)
async def marketing_cards_of(who: Member) -> dict[str, Any]:
    response = await who.client.get(OVERVIEW)
    assert response.status_code == 200, response.text
    return {unit["code"]: unit["marketing_cards"] for unit in response.json()["business_units"]}


async def test_the_marketing_card_counts_missed_waiting_and_online_this_week(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    unit = business_units["KOPI_RETAIL"]
    owner = await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")
    kasir = await member(harness, seed_user, business_units, "kasir", "sales_cs", "KOPI_RETAIL")
    finance = await member(harness, seed_user, business_units, "keuangan", "finance", "KOPI_RETAIL")
    none = {"missed": 0, "waiting": 0, "online_this_week": 0}
    assert await marketing_cards_of(owner) == {
        "KOPI_RETAIL": none,
        "CLIENT_SERVICES": None,
        "STOCK_VIDEO": None,
    }

    now = harness.clock.now()
    today = jakarta_today(harness.clock)
    monday = datetime.combine(today - timedelta(days=today.weekday()), time.min, JAKARTA)
    late, soon = now - timedelta(minutes=1), now + timedelta(days=1)
    person = owner.user.id
    await insert_post(admin_db, unit, person, planned_at=late)
    await insert_post(admin_db, unit, person, planned_at=soon)
    await insert_post(admin_db, unit, person, planned_at=late, discarded_at=now)
    await insert_sent_post(admin_db, unit, person, "WAITING", planned_at=late)
    await insert_sent_post(admin_db, unit, person, "WAITING", planned_at=soon)
    await insert_sent_post(admin_db, unit, person, "APPROVED", planned_at=soon)
    before = monday - timedelta(seconds=1)
    for published in (monday, before):
        await insert_sent_post(admin_db, unit, person, "PUBLISHED", planned_at=late, published_at=published)
    await insert_sent_post(admin_db, unit, person, "REMOVED", planned_at=late, published_at=monday)

    shown = {"missed": 2, "waiting": 2, "online_this_week": 1}
    assert (await marketing_cards_of(owner))["KOPI_RETAIL"] == shown
    assert await marketing_cards_of(kasir) == {"KOPI_RETAIL": shown}
    assert await marketing_cards_of(finance) == {"KOPI_RETAIL": None}

    # A card opens the list it counts: the same posts, of the same unit, whatever else its reader may see.
    await insert_post(admin_db, business_units["STOCK_VIDEO"], person, planned_at=late)
    for card, view in (
        ("missed", "MISSED"),
        ("waiting", "WAITING"),
        ("online_this_week", "ONLINE_THIS_WEEK"),
    ):
        listed = await owner.client.get(
            "/api/v1/marketing/posts", params={"business_unit_id": str(unit), "view": view}
        )
        assert listed.status_code == 200, listed.text
        assert len(listed.json()["items"]) == shown[card], card


# ---------------------------------------------------------------------- Kopi cards (Phase 5, Task 13)
KOPI_CARDS = (
    "net_sales_today",
    "gross_profit_yesterday",
    "yesterday_closed",
    "low_stock",
    "pending_discounts",
    "pending_stock_counts",
    "pending_refunds",
)


async def kopi_cards_of(who: Member) -> dict[str, Any]:
    response = await who.client.get(OVERVIEW)
    assert response.status_code == 200, response.text
    return {unit["code"]: unit["kopi_cards"] for unit in response.json()["business_units"]}


def kopi_only(**shown: Any) -> dict[str, Any]:
    return {card: shown.get(card) for card in KOPI_CARDS}


async def test_kopi_cards_show_each_reader_only_what_they_may_act_on(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    unit = business_units["KOPI_RETAIL"]
    owner = await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")
    kasir = await member(harness, seed_user, business_units, "kasir", "sales_cs", "KOPI_RETAIL")
    finance = await member(harness, seed_user, business_units, "keuangan", "finance", "KOPI_RETAIL")
    menu = await sale_menu(owner, unit, admin_db)

    harness.clock.offset = -timedelta(days=1)  # yesterday: one bottle sold and paid (net 85000, HPP 30000)
    yesterday = await business_day(kasir.client, unit)
    sold = await confirmed(
        kasir.client,
        await create_order(kasir.client, order_body(unit, menu.langsung, botol(menu))),
        "85000",
        "kartu-konfirmasi-01",
    )
    paid = await kasir.client.post(
        f"{ORDERS}/{sold['id']}/payments",
        json={"method": "TUNAI", "amount": "85000"},
        headers=key("kartu-bayar-01"),
    )
    assert paid.status_code == 201, paid.text
    done = await kasir.client.post(f"{ORDERS}/{sold['id']}/fulfil", json={"pay_later": False})
    assert done.status_code == 200, done.text

    harness.clock.offset = timedelta(0)
    people = []
    for person in (owner, kasir, finance):
        http = harness.client()
        await login(harness, http, person.user)
        people.append(Member(person.user, http, person.unit))
    owner, kasir, finance = people
    await confirmed(
        kasir.client,
        await create_order(kasir.client, order_body(unit, menu.langsung, susu(menu))),
        "66000",
        "kartu-konfirmasi-02",
    )
    waiting = await create_order(
        kasir.client, order_body(unit, menu.langsung, botol(menu), discount=("PERSEN", "15"))
    )
    assert waiting["status"] == "MENUNGGU_DISKON"
    count = await kasir.client.post(
        STOCK_COUNTS,
        json={
            "business_unit_id": str(unit),
            "lines": [{"item_id": menu.items["GELAS_12OZ"], "counted_quantity": "99"}],
            "note": None,
        },
        headers=key("kartu-opname-01"),
    )
    assert count.status_code == 201, count.text
    refund = await kasir.client.post(
        f"{ORDERS}/{sold['id']}/refunds",
        json={"amount": "10000", "method": "TUNAI", "reason": "Tutup botol rusak"},
        headers=key("kartu-refund-01"),
    )
    assert refund.status_code == 201, refund.text
    coffee = await admin_db.fetchrow(
        "SELECT version FROM app.kopi_items WHERE id = $1", uuid.UUID(menu.items["KOPI"])
    )
    low = await owner.client.patch(
        f"{ITEMS}/{menu.items['KOPI']}", json={"expected_version": coffee["version"], "min_stock": "2000"}
    )
    assert low.status_code == 200, low.text

    money = {"net_sales_today": "66000", "gross_profit_yesterday": None, "yesterday_closed": False}
    owner_cards = await kopi_cards_of(owner)
    assert owner_cards["KOPI_RETAIL"] == kopi_only(
        **money, low_stock=1, pending_discounts=1, pending_stock_counts=1, pending_refunds=1
    )
    assert owner_cards["CLIENT_SERVICES"] is None
    assert (await kopi_cards_of(kasir)) == {"KOPI_RETAIL": kopi_only(low_stock=1)}  # no money numbers
    assert (await kopi_cards_of(finance)) == {
        "KOPI_RETAIL": kopi_only(**money, low_stock=1, pending_stock_counts=1)
    }

    closed = await finance.client.post(
        "/api/v1/kopi/day-closes",
        json={
            "business_unit_id": str(unit),
            "business_date": yesterday,
            "counted": {"cash": "85000", "qris": "0", "transfer": "0"},
        },
        headers=key("kartu-tutup-01"),
    )
    assert closed.status_code == 201, closed.text
    assert (await kopi_cards_of(finance))["KOPI_RETAIL"] == kopi_only(
        net_sales_today="66000",
        gross_profit_yesterday="55000",
        yesterday_closed=True,
        low_stock=1,
        pending_stock_counts=1,
    )


async def test_the_discount_card_counts_only_orders_still_waiting_for_a_decision(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    """A decided discount leaves the card and comes back when the order changes; a waiting draft of a closed
    day can never be confirmed, so it is not counted either (M3 review I-1)."""
    unit = business_units["KOPI_RETAIL"]
    owner = await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")
    kasir = await member(harness, seed_user, business_units, "kasir", "sales_cs", "KOPI_RETAIL")
    finance = await member(harness, seed_user, business_units, "keuangan", "finance", "KOPI_RETAIL")
    menu = await sale_menu(owner, unit, admin_db)

    def over_policy(*lines: dict[str, Any], percent: str = "15") -> dict[str, Any]:
        return order_body(unit, menu.langsung, *lines, discount=("PERSEN", percent))

    harness.clock.offset = -timedelta(days=1)  # yesterday: a customer walked away from a waiting discount
    yesterday = await business_day(kasir.client, unit)
    abandoned = await create_order(kasir.client, over_policy(botol(menu)))
    assert abandoned["status"] == "MENUNGGU_DISKON"

    harness.clock.offset = timedelta(0)
    people = []
    for person in (owner, kasir, finance):
        http = harness.client()
        await login(harness, http, person.user)
        people.append(Member(person.user, http, person.unit))
    owner, kasir, finance = people
    closed = await finance.client.post(
        "/api/v1/kopi/day-closes",
        json={
            "business_unit_id": str(unit),
            "business_date": yesterday,
            "counted": {"cash": "0", "qris": "0", "transfer": "0"},
        },
        headers=key("kartu-diskon-tutup-01"),
    )
    assert closed.status_code == 201, closed.text

    async def decide(order: dict[str, Any], decision: str, **extra: str) -> dict[str, Any]:
        body = {"decision": decision, "payload_hash": order["payload_hash"], **extra}
        response = await owner.client.post(f"{ORDERS}/{order['id']}/discount-approval", json=body)
        assert response.status_code == 200, response.text
        return dict(response.json())

    await decide(await create_order(kasir.client, over_policy(botol(menu))), "APPROVED")
    await decide(
        await create_order(kasir.client, over_policy(botol(menu))), "REJECTED", reason="Terlalu besar"
    )
    await create_order(kasir.client, over_policy(botol(menu)))  # still waiting
    changed = await decide(
        await create_order(kasir.client, over_policy(susu(menu), percent="20")), "APPROVED"
    )
    moved = await kasir.client.put(
        f"{ORDERS}/{changed['id']}", json=update_body(changed, lines=[susu(menu, 1)])
    )
    assert moved.status_code == 200, moved.text
    assert (moved.json()["status"], moved.json()["discount_decision"]) == ("MENUNGGU_DISKON", None)

    assert (await kopi_cards_of(owner))["KOPI_RETAIL"]["pending_discounts"] == 2
