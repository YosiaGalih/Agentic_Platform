"""Recommendations from real rows (docs/phase-6/DESIGN.md section 5.3; IMPLEMENTATION_PLAN.md Task 8): every
rule with the rows that raise it and the rows beside them that must not. ``unit/test_insight_rules.py`` holds
the wording and the thresholds; here the question is which rows become facts. ``after`` looks at the same rows
some days later, so no test has to sign anyone in again."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from app.core.config import to_asyncpg_url
from app.domains.clients.numbering import jakarta_today
from app.domains.insights.rules import Recommendation
from app.domains.insights.service import recommendations
from app.infrastructure.db import Database, RlsContext

from tests.conftest import Harness, SeedUser
from tests.support.clients import (
    CLIENT_PROJECTS,
    accepted_project,
    create_client,
    quote_amounts,
    ready_unit,
    seed_invoice,
    seed_payment,
    sent_quote,
    unit_session,
)
from tests.support.creative import Member, member
from tests.support.finance import LIMIT, WAITING, insert_cost
from tests.support.kopi import (
    KOPI,
    ORDERS,
    SaleMenu,
    botol,
    business_day,
    confirmed,
    create_item,
    create_order,
    create_product,
    key,
    order_body,
    publish_price,
    sale_menu,
    seed_balance,
    susu,
)
from tests.support.marketing import insert_post, insert_sent_post
from tests.support.royalties import accepted, csv_file, line, posted
from tests.support.stock_submissions import approved, body_for, enable, mark, ready_item, request

UNPAID: dict[str, Any] = {"paid_on": None, "payment_method": None}
PLAIN = ("REGULER", "PANAS", "SAPI")  # the default options: 25000, HPP 8600
CASH = f"{KOPI}/cash-movements"
CLOSES = f"{KOPI}/day-closes"
PAYOUTS = f"{KOPI}/payouts"
REFUNDS = f"{KOPI}/refunds"


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")


def of_unit(owner: Member, business_units: dict[str, uuid.UUID], code: str) -> Member:
    """The Owner, as the helpers of the unit ``code`` expect them."""
    return Member(owner.user, owner.client, business_units[code])


class Look:
    """What the Owner would be shown ``days`` from now, by rule. The scheduler counts the same rows every
    morning with a role of its own, so each look is also taken with that role and must see the same."""

    def __init__(self, harness: Harness, owner: Member, units: dict[str, uuid.UUID]) -> None:
        self._harness, self._owner, self._units = harness, owner, units
        self.clock = harness.clock
        self._scheduler = Database(
            to_asyncpg_url(harness.database.scheduler_url), pool_size=1, max_overflow=0
        )
        harness.on_close(self._scheduler.dispose)

    async def all(self, *, days: int = 0) -> list[Recommendation]:
        now = self._harness.clock.now() + timedelta(days=days)
        async with unit_session(self._harness, self._owner) as session:
            found = await recommendations(session, units=self._units, now=now)
        async with self._scheduler.session(RlsContext(None, frozenset(self._units.values()))) as session:
            assert await recommendations(session, units=self._units, now=now) == found
        return list(found.items)

    async def after(self, days: int, rule: str) -> list[Recommendation]:
        return [found for found in await self.all(days=days) if found.rule == rule]


@pytest.fixture
def look(harness: Harness, owner: Member, business_units: dict[str, uuid.UUID]) -> Look:
    return Look(harness, owner, business_units)


async def test_an_empty_business_has_no_recommendation(look: Look) -> None:
    assert await look.all() == []
    assert await look.all(days=400) == []


# ---------------------------------------------------------------------- coffee shop
@pytest.fixture
def kopi(business_units: dict[str, uuid.UUID]) -> uuid.UUID:
    return business_units["KOPI_RETAIL"]


@pytest.fixture
async def kasir(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kasir", "sales_cs", "KOPI_RETAIL")


@pytest.fixture
async def menu(owner: Member, kopi: uuid.UUID, admin_db: asyncpg.Connection) -> SaleMenu:
    return await sale_menu(owner, kopi, admin_db)


async def sold(
    http: Any, menu: SaleMenu, channel: dict[str, Any], quantity: int, total: str, tag: str
) -> dict[str, Any]:
    """A confirmed order of ``quantity`` plain Kopi Susu."""
    order = await create_order(http, order_body(menu.unit, channel, susu(menu, quantity, *PLAIN)))
    return await confirmed(http, order, total, f"jual-{tag}-01")


async def cancel(http: Any, order: dict[str, Any], stock: str) -> None:
    response = await http.post(f"{ORDERS}/{order['id']}/cancel", json={"reason": "Batal", "stock": stock})
    assert response.status_code == 200, response.text


async def set_minimum(owner: Member, item_id: str, admin_db: asyncpg.Connection, minimum: str) -> None:
    version = await admin_db.fetchval("SELECT version FROM app.kopi_items WHERE id = $1", uuid.UUID(item_id))
    response = await owner.client.patch(
        f"{KOPI}/items/{item_id}", json={"expected_version": version, "min_stock": minimum}
    )
    assert response.status_code == 200, response.text


async def test_low_stock_suggests_a_purchase_from_what_orders_used(
    owner: Member, menu: SaleMenu, look: Look, admin_db: asyncpg.Connection
) -> None:
    await set_minimum(owner, menu.items["SUSU_SAPI"], admin_db, "100")
    await sold(owner.client, menu, menu.langsung, 33, "825000", "banyak")  # 33 x 150 ml of 5000 ml
    returned = await sold(owner.client, menu, menu.langsung, 20, "500000", "batal")
    await cancel(owner.client, returned, "BELUM_DIBUAT")  # its 3000 ml went back: not a use

    [opened] = await look.after(1, "KOPI_STOCK_LOW")  # one day of use: 4950 ml a day
    assert opened.detail.endswith("Beli ± 35 liter (dihitung dari 1 hari pemakaian).")
    [almost] = await look.after(13, "KOPI_STOCK_LOW")
    assert almost.detail.endswith("(dihitung dari 13 hari pemakaian).")
    [found] = await look.after(14, "KOPI_STOCK_LOW")

    assert (found.business_unit_id, found.subject_id) == (menu.unit, menu.items["SUSU_SAPI"])
    # 4950 ml in 14 days is 2475 for 7 days; 50 on hand leaves 2425: three cartons of a litre.
    assert found.detail.endswith("Stok 50 ml, minimum 100 ml. Beli ± 3 liter.")
    # Two weeks later its use is out of the window, but the item is still an old one: nothing was used.
    [idle] = await look.after(40, "KOPI_STOCK_LOW")
    assert idle.detail.endswith("Beli ± 1 liter.")
    # Today is not over, so today's use does not count yet: only the minimum has to be refilled.
    [today] = await look.after(0, "KOPI_STOCK_LOW")
    assert today.detail.endswith("Beli ± 1 liter.")


async def test_goods_made_here_ask_for_a_batch_and_archived_items_for_nothing(
    owner: Member, menu: SaleMenu, look: Look, admin_db: asyncpg.Connection
) -> None:
    await set_minimum(owner, menu.items["SIRUP_AREN"], admin_db, "3000")
    gone = await create_item(owner.client, menu.unit, "TEH", min_stock="500")
    archived = await owner.client.patch(
        f"{KOPI}/items/{gone['id']}", json={"expected_version": gone["version"], "status": "ARCHIVED"}
    )
    assert archived.status_code == 200, archived.text

    [found] = await look.after(0, "KOPI_STOCK_LOW")

    assert found.subject_id == menu.items["SIRUP_AREN"]
    assert found.detail == "Stok 2.000 ml, minimum 3.000 ml. Buat batch baru."


@pytest.mark.usefixtures("midday")
async def test_stock_below_zero_is_its_own_rule(
    owner: Member, kopi: uuid.UUID, look: Look, admin_db: asyncpg.Connection
) -> None:
    menu = await sale_menu(owner, kopi, admin_db, stock={"SUSU_SAPI": ("100", "20")})
    await set_minimum(owner, menu.items["SUSU_SAPI"], admin_db, "1000")
    await sold(owner.client, menu, menu.langsung, 2, "50000", "minus")

    found = await look.all()

    assert [(item.rule, item.subject_id) for item in found] == [
        ("KOPI_STOCK_NEGATIVE", menu.items["SUSU_SAPI"])
    ]
    assert "-200 ml" in found[0].detail


async def test_a_thin_margin_is_found_per_channel_after_its_commission(
    owner: Member, menu: SaleMenu, look: Look
) -> None:
    assert await look.after(0, "KOPI_THIN_MARGIN") == []  # 65 % at the counter, 45 % on the marketplace
    never_priced = await create_product(owner.client, menu.unit, "ES_TEH", name="Es Teh")
    # 14000: 5400 left at the counter (38 %); 14000 - 2800 commission - 8600 = 2600 on Pesan Antar (18 %).
    await publish_price(owner.client, menu.kopi_susu["id"], "14000")

    [found] = await look.after(0, "KOPI_THIN_MARGIN")

    assert found.subject_id == f"{menu.kopi_susu['id']}:{menu.pesan_antar['id']}"
    assert found.title == "Margin Kopi Susu Gula Aren di Pesan Antar 18%"
    assert "Rp 14.000" in found.detail
    assert "Rp 2.600" in found.detail
    assert never_priced["id"] not in found.subject_id


async def close_day(http: Any, unit: uuid.UUID, day: str, cash: str) -> None:
    response = await http.post(
        CLOSES,
        json={
            "business_unit_id": str(unit),
            "business_date": day,
            "counted": {"cash": cash, "qris": "0", "transfer": "0"},
        },
        headers=key(f"tutup-{day}"),
    )
    assert response.status_code == 201, response.text


async def test_a_day_with_business_waits_to_be_closed(owner: Member, menu: SaleMenu, look: Look) -> None:
    day = await business_day(owner.client, menu.unit)
    order = await sold(owner.client, menu, menu.langsung, 1, "25000", "tutup")
    paid = await owner.client.post(
        f"{ORDERS}/{order['id']}/payments",
        json={"method": "TUNAI", "amount": "25000"},
        headers=key("bayar-tutup-01"),
    )
    assert paid.status_code == 201, paid.text
    done = await owner.client.post(f"{ORDERS}/{order['id']}/fulfil", json={"pay_later": False})
    assert done.status_code == 200, done.text
    spent = await owner.client.post(
        CASH,
        json={
            "business_unit_id": str(menu.unit),
            "kind": "KAS_KELUAR",
            "amount": "5000",
            "reason": "Es batu",
        },
        headers=key("kas-tutup-01"),
    )
    assert spent.status_code == 201, spent.text

    assert await look.after(0, "KOPI_DAY_NOT_CLOSED") == []  # today is still going on
    [found] = await look.after(1, "KOPI_DAY_NOT_CLOSED")
    assert (found.link, found.age_days) == (f"/kopi/day-close?date={day}", 1)
    assert found.detail == "2 transaksi tercatat pada tanggal itu."  # the paid order once, and the cash out

    await close_day(owner.client, menu.unit, day, "20000")
    assert await look.after(1, "KOPI_DAY_NOT_CLOSED") == []


async def seed_close(
    admin_db: asyncpg.Connection, owner: Member, unit: uuid.UUID, day: date, counted: str
) -> None:
    """A closed business date that expected Rp 100.000 in cash and counted ``counted``."""
    close_id = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.kopi_day_closes (id, business_unit_id, business_date, expected_cash, expected_qris, "
        "expected_transfer, counted_cash, counted_qris, counted_transfer, currency_code, note, closed_by, "
        "closed_at, step_up_at, closed_by_recorder, idempotency_key, request_fingerprint) "
        "VALUES ($1, $2, $3, 100000, 0, 0, $4, 0, 0, 'IDR', 'Dihitung ulang', $5, $6, $6, false, $7, $8)",
        close_id,
        unit,
        day,
        Decimal(counted),
        owner.user.id,
        datetime.now(UTC),
        f"tutup-{day}",
        close_id.hex * 2,
    )


async def test_cash_short_three_times_in_the_last_seven_closes(
    owner: Member, kopi: uuid.UUID, look: Look, admin_db: asyncpg.Connection
) -> None:
    today = date.fromisoformat(await business_day(owner.client, kopi))

    def day(ago: int) -> date:
        return today - timedelta(days=ago)

    for ago, counted in (
        (9, "1000"),
        (8, "100000"),
        (7, "100000"),
        (6, "85000"),
        (5, "100000"),
        (4, "90000"),
    ):
        await seed_close(admin_db, owner, kopi, day(ago), counted)
    # The shortage nine days ago is one of these six closes: three shortages.
    [found] = await look.after(0, "KOPI_CASH_SHORT")
    assert found.subject_id == day(4).isoformat()
    for ago in (3, 2):
        await seed_close(admin_db, owner, kopi, day(ago), "110000")  # too much cash is not a shortage
    assert await look.after(0, "KOPI_CASH_SHORT") == []  # eight closes: the oldest shortage left the window
    await seed_close(admin_db, owner, kopi, day(1), "80000")

    [found] = await look.after(0, "KOPI_CASH_SHORT")

    assert (found.subject_id, found.amount) == (day(1).isoformat(), Decimal(45000))
    assert found.title == "Kas kurang 3 kali dalam 7 tutup hari terakhir"


async def refund_all(owner: Member, order: dict[str, Any], amount: str, tag: str) -> None:
    asked = await owner.client.post(
        f"{ORDERS}/{order['id']}/refunds",
        json={"amount": amount, "method": "MARKETPLACE", "reason": "Pesanan tumpah"},
        headers=key(f"refund-{tag}-01"),
    )
    assert asked.status_code == 201, asked.text
    for step in ("approve", "complete"):
        response = await owner.client.post(f"{REFUNDS}/{asked.json()['id']}/{step}", json={})
        assert response.status_code == 200, response.text


async def marketplace_paid(owner: Member, order: dict[str, Any], amount: str, tag: str) -> None:
    response = await owner.client.post(
        f"{ORDERS}/{order['id']}/payments",
        json={"method": "MARKETPLACE", "amount": amount},
        headers=key(f"bayar-{tag}-01"),
    )
    assert response.status_code == 201, response.text


async def test_marketplace_orders_wait_for_a_payout(owner: Member, menu: SaleMenu, look: Look) -> None:
    day = await business_day(owner.client, menu.unit)
    await sold(owner.client, menu, menu.pesan_antar, 2, "50000", "cair-1")
    await sold(owner.client, menu, menu.langsung, 1, "25000", "tunai")  # the counter has no payout

    assert await look.after(13, "KOPI_PAYOUT_LATE") == []
    [found] = await look.after(14, "KOPI_PAYOUT_LATE")
    assert found.subject_id == f"{menu.pesan_antar['id']}:{day[:7]}"
    assert (found.amount, found.age_days) == (Decimal(40000), 14)  # 50000 less the 20 % commission
    assert found.detail.startswith("1 pesanan senilai Rp 40.000")

    recorded = await owner.client.post(
        PAYOUTS,
        json={
            "business_unit_id": str(menu.unit),
            "channel_id": menu.pesan_antar["id"],
            "period_start": day,
            "period_end": day,
            "amount": "39000",
            "bank_reference": "MUTASI-01",
        },
        headers=key("cair-01-01"),
    )
    assert recorded.status_code == 201, recorded.text
    assert await look.after(14, "KOPI_PAYOUT_LATE") == []


async def order_of(admin_db: asyncpg.Connection, order: dict[str, Any], day: date, number: int) -> None:
    """The same order on an earlier business date (an order's date never changes, so this is another one)."""
    await admin_db.execute(
        "INSERT INTO app.kopi_orders SELECT (jsonb_populate_record(o, jsonb_build_object('id', "
        "gen_random_uuid(), 'number', left(o.number, -4) || $3::text, 'business_date', $2::date, "
        "'confirm_idempotency_key', 'lama-' || o.id || $3::text))).* FROM app.kopi_orders o WHERE o.id = $1",
        uuid.UUID(order["id"]),
        day,
        str(number),
    )


async def dismissed(
    admin_db: asyncpg.Connection, owner: Member, found: Recommendation, kind: str, at: datetime
) -> None:
    await admin_db.execute(
        "INSERT INTO app.insight_dismissals (id, business_unit_id, rule, subject_id, kind, until_at, reason, "
        "dismissed_by, created_at) VALUES (gen_random_uuid(), $1, $2, $3, $4, $5, $6, $7, $8)",
        found.business_unit_id,
        found.rule,
        found.subject_id,
        kind,
        at + timedelta(days=90),
        "Sudah ditanyakan" if kind == "DISMISS" else None,
        owner.user.id,
        at,
    )


@pytest.mark.parametrize(("kind", "hidden"), [("DISMISS", False), ("SNOOZE", True)])
async def test_a_dismissal_does_not_hide_the_orders_that_became_late_after_it(
    owner: Member,
    menu: SaleMenu,
    look: Look,
    admin_db: asyncpg.Connection,
    kind: str,
    hidden: bool,
) -> None:
    """Dismissing Rp 40.000 of a month says nothing about the millions the same month still owes later. A
    snooze only asks to be left alone for a while, so it hides the whole line."""
    today = date.fromisoformat(await business_day(owner.client, menu.unit))
    month = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    sample = await sold(owner.client, menu, menu.pesan_antar, 2, "50000", "contoh")
    await order_of(admin_db, sample, month.replace(day=3), 9001)
    [first] = await look.after(5, "KOPI_PAYOUT_LATE")
    assert first.amount == Decimal(40000)
    noon = datetime(month.year, month.month, 18, 5, tzinfo=UTC)  # the order of the 3rd was late on the 17th
    await dismissed(admin_db, owner, first, kind, noon)
    assert await look.after(5, "KOPI_PAYOUT_LATE") == []

    await order_of(admin_db, sample, month.replace(day=20), 9002)

    found = await look.after(5, "KOPI_PAYOUT_LATE")
    assert [item.amount for item in found] == ([] if hidden else [Decimal(80000)])


async def test_a_full_refund_or_a_cancelled_order_is_not_a_late_payout(
    owner: Member, menu: SaleMenu, look: Look
) -> None:
    refunded = await sold(owner.client, menu, menu.pesan_antar, 2, "50000", "kembali")
    await marketplace_paid(owner, refunded, "50000", "kembali")
    await refund_all(owner, refunded, "50000", "kembali")
    await cancel(
        owner.client,
        await sold(owner.client, menu, menu.pesan_antar, 1, "25000", "urung"),
        "BELUM_DIBUAT",
    )
    await create_order(owner.client, order_body(menu.unit, menu.pesan_antar, botol(menu)))  # never confirmed

    assert await look.after(30, "KOPI_PAYOUT_LATE") == []


# ---------------------------------------------------------------------- the content calendar
@pytest.mark.usefixtures("midday")
async def test_a_post_that_did_not_go_online_is_missed(
    harness: Harness, owner: Member, kopi: uuid.UUID, admin_db: asyncpg.Connection, look: Look
) -> None:
    now = harness.clock.now()

    async def post(**values: Any) -> uuid.UUID:
        return await insert_post(admin_db, kopi, owner.user.id, **({"planned_at": now} | values))

    await post(discarded_at=now)
    await post(planned_at=None)
    await post(planned_at=now + timedelta(days=60))
    waiting = await insert_sent_post(
        admin_db, kopi, owner.user.id, "APPROVED", title="Es kopi susu sore", planned_at=now
    )
    for status in ("PUBLISHED", "REMOVED"):
        await insert_sent_post(admin_db, kopi, owner.user.id, status, planned_at=now)
    assert await look.after(1, "MARKETING_POST_MISSED") == []
    [found] = await look.after(2, "MARKETING_POST_MISSED")
    assert (found.title, found.link) == (
        "Kiriman belum tayang: Es kopi susu sore",
        f"/marketing/posts/{waiting}",
    )
    await post(status="IDEA")
    [several] = await look.after(2, "MARKETING_POST_MISSED")
    assert several.title.startswith("2 kiriman")


@pytest.mark.usefixtures("midday")
async def test_an_empty_calendar_is_told_only_to_who_uses_it(
    harness: Harness, owner: Member, kopi: uuid.UUID, admin_db: asyncpg.Connection, look: Look
) -> None:
    now = harness.clock.now()
    assert await look.after(0, "MARKETING_WEEK_EMPTY") == []  # nobody ever planned anything
    idea = await insert_post(admin_db, kopi, owner.user.id, status="IDEA", planned_at=None)
    [found] = await look.after(0, "MARKETING_WEEK_EMPTY")
    assert found.detail.startswith("Ada kiriman di kalender")
    await admin_db.execute(
        "UPDATE app.social_posts SET planned_at = $2 WHERE id = $1", idea, now + timedelta(days=7)
    )
    assert len(await look.after(0, "MARKETING_WEEK_EMPTY")) == 1
    assert await look.after(1, "MARKETING_WEEK_EMPTY") == []  # now it is within seven days
    assert await look.after(7, "MARKETING_WEEK_EMPTY") == []
    [after] = await look.after(8, "MARKETING_WEEK_EMPTY")
    assert (after.link, after.age_days) == (f"/marketing?unit={after.business_unit_id}", 1)
    await admin_db.execute("UPDATE app.social_posts SET discarded_at = $2 WHERE id = $1", idea, now)
    [none_left] = await look.after(1, "MARKETING_WEEK_EMPTY")
    assert none_left.age_days is None


# ---------------------------------------------------------------------- client services
@pytest.fixture
def client_owner(owner: Member, business_units: dict[str, uuid.UUID]) -> Member:
    return of_unit(owner, business_units, "CLIENT_SERVICES")


@pytest.fixture
async def client(client_owner: Member) -> dict[str, Any]:
    await ready_unit(client_owner)
    return await create_client(client_owner.client, client_owner.unit)


async def test_an_unpaid_invoice_past_its_date_is_overdue(
    harness: Harness,
    client_owner: Member,
    client: dict[str, Any],
    look: Look,
    admin_db: asyncpg.Connection,
) -> None:
    quote, project = await accepted_project(harness, client_owner, client_owner, client)
    amounts = await quote_amounts(admin_db, quote["id"])
    today, who = jakarta_today(harness.clock), client_owner.user.id
    invoice = await seed_invoice(
        admin_db, quote["id"], kind="DP", amount=amounts["dp"], issued_by=who, due_on=today
    )
    await seed_payment(admin_db, invoice, cash="100000", recorded_by=who)
    await seed_payment(admin_db, invoice, cash="70000", recorded_by=who, status="REJECTED")

    assert await look.after(0, "CLIENT_INVOICE_OVERDUE") == []  # due today is not late
    [found] = await look.after(1, "CLIENT_INVOICE_OVERDUE")

    assert (found.subject_id, found.age_days) == (str(invoice), 1)
    assert found.amount == amounts["dp"] - 100000
    assert "PT Kopi Nusantara" in found.detail
    assert found.link == f"/clients/projects/{project['id']}"

    await seed_payment(admin_db, invoice, cash=amounts["dp"] - 100000, recorded_by=who)
    assert await look.after(1, "CLIENT_INVOICE_OVERDUE") == []


async def test_a_void_invoice_is_not_overdue(
    harness: Harness,
    client_owner: Member,
    client: dict[str, Any],
    look: Look,
    admin_db: asyncpg.Connection,
) -> None:
    quote, _ = await accepted_project(harness, client_owner, client_owner, client)  # nothing issued yet
    assert await look.after(60, "CLIENT_INVOICE_OVERDUE") == []
    await seed_invoice(
        admin_db, quote["id"], kind="DP", amount="1000", issued_by=client_owner.user.id, state="VOID"
    )
    assert await look.after(60, "CLIENT_INVOICE_OVERDUE") == []


async def test_a_sent_quote_is_named_before_and_after_it_expires(
    harness: Harness, client_owner: Member, client: dict[str, Any], look: Look
) -> None:
    quote = await sent_quote(client_owner, client_owner, client)
    await accepted_project(harness, client_owner, client_owner, client)  # answered: never listed
    until = date.fromisoformat(quote["current_version"]["valid_until"])
    left = (until - jakarta_today(harness.clock)).days

    assert await look.after(left - 4, "CLIENT_QUOTE_EXPIRING") == []
    [found] = await look.after(left - 3, "CLIENT_QUOTE_EXPIRING")
    assert found.subject_id == quote["id"]
    assert found.title == f"Penawaran {quote['number']} berakhir 3 hari lagi"
    [late] = await look.after(left + 2, "CLIENT_QUOTE_EXPIRING")
    assert (late.title, late.age_days) == (f"Penawaran {quote['number']} sudah lewat 2 hari", 2)


async def test_a_milestone_is_late_until_it_is_done_or_the_project_ends(
    harness: Harness, client_owner: Member, client: dict[str, Any], look: Look, admin_db: asyncpg.Connection
) -> None:
    _, project = await accepted_project(harness, client_owner, client_owner, client)
    path = f"{CLIENT_PROJECTS}/{project['id']}/milestones"
    today = str(jakarta_today(harness.clock))
    ids = []
    for title in ("Storyboard", "Syuting"):
        added = await client_owner.client.post(path, json={"title": title, "due_on": today})
        assert added.status_code == 201, added.text
        ids.append(next(m["id"] for m in added.json()["milestones"] if m["title"] == title))
    done = await client_owner.client.patch(f"{path}/{ids[1]}", json={"expected_version": 1, "done": True})
    assert done.status_code == 200, done.text

    assert await look.after(0, "CLIENT_MILESTONE_OVERDUE") == []
    [found] = await look.after(1, "CLIENT_MILESTONE_OVERDUE")
    assert (found.subject_id, found.title) == (ids[0], "Tahap “Storyboard” lewat 1 hari")

    await admin_db.execute(
        "UPDATE app.client_projects SET lifecycle = 'COMPLETED', completed_by = $2, completed_at = now() "
        "WHERE id = $1",
        uuid.UUID(project["id"]),
        client_owner.user.id,
    )
    assert await look.after(1, "CLIENT_MILESTONE_OVERDUE") == []


async def test_withheld_tax_needs_its_slip_and_a_payment_its_check(
    harness: Harness,
    client_owner: Member,
    client: dict[str, Any],
    look: Look,
    admin_db: asyncpg.Connection,
) -> None:
    quote, _ = await accepted_project(harness, client_owner, client_owner, client)
    amounts = await quote_amounts(admin_db, quote["id"])
    today, who = jakarta_today(harness.clock), client_owner.user.id
    invoice = await seed_invoice(
        admin_db, quote["id"], kind="DP", amount=amounts["dp"], issued_by=who, due_on=today
    )

    async def pay(**payment: Any) -> str:
        return str(await seed_payment(admin_db, invoice, cash="100000", recorded_by=who, **payment))

    no_slip = await pay(withholding="2000", received_on=today)
    await pay(withholding="2000", received_on=today, withholding_ref="BP-23-001")
    await pay(received_on=today)  # nothing withheld
    waiting = await pay(withholding="3000", received_on=today, status="PENDING_VERIFICATION")

    assert await look.after(29, "CLIENT_SLIP_MISSING") == []
    [slip] = await look.after(30, "CLIENT_SLIP_MISSING")
    assert (slip.subject_id, slip.amount) == (no_slip, Decimal(2000))

    assert await look.after(1, "CLIENT_PAYMENT_UNVERIFIED") == []
    [pending] = await look.after(2, "CLIENT_PAYMENT_UNVERIFIED")
    assert (pending.subject_id, pending.amount) == (waiting, Decimal(103000))


# ---------------------------------------------------------------------- stock video
@pytest.fixture
def stock_owner(owner: Member, business_units: dict[str, uuid.UUID]) -> Member:
    return of_unit(owner, business_units, "STOCK_VIDEO")


@pytest.fixture
async def operator(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "operator", "stock_operator", "STOCK_VIDEO")


async def test_a_ready_clip_waits_only_while_no_marketplace_has_it(
    operator: Member, look: Look, admin_db: asyncpg.Connection
) -> None:
    item, version = await ready_item(operator, admin_db)
    await ready_item(operator, admin_db, clip={"rights": "UNCONFIRMED"})
    await ready_item(operator, admin_db, clip={"source": "LICENSED"})
    assert await look.after(30, "STOCK_READY_NOT_SUBMITTED") == []  # no marketplace is switched on
    await enable(admin_db, operator)

    assert await look.after(6, "STOCK_READY_NOT_SUBMITTED") == []
    [found] = await look.after(7, "STOCK_READY_NOT_SUBMITTED")
    assert (found.subject_id, found.age_days) == (item["id"], 7)

    asked = await request(operator, body_for(item, version))
    assert asked.status_code == 201, asked.text
    [waiting] = await look.after(30, "STOCK_READY_NOT_SUBMITTED")
    assert waiting.subject_id == asked.json()["id"]  # now its request waits, not the clip
    withdrawn = await operator.client.post(
        f"/api/v1/stock/submissions/{asked.json()['id']}/withdraw", json={"reason": "Ganti judul"}
    )
    assert withdrawn.status_code == 200, withdrawn.text
    [back] = await look.after(30, "STOCK_READY_NOT_SUBMITTED")
    assert back.subject_id == item["id"]


async def test_each_state_of_a_submission_raises_at_most_the_rule_that_moves_it_on(
    stock_owner: Member, operator: Member, look: Look, admin_db: asyncpg.Connection
) -> None:
    """Uploads are done by hand, so the likely mistake is to forget one after its approval."""
    await enable(admin_db, operator)
    item, version = await ready_item(operator, admin_db)

    async def raised() -> list[tuple[str, str]]:
        return [(found.rule, found.title.partition("” ")[2]) for found in await look.all(days=40)]

    assert await raised() == [("STOCK_READY_NOT_SUBMITTED", "belum diajukan ke marketplace")]
    submission = (await request(operator, body_for(item, version))).json()
    assert await raised() == [("STOCK_READY_NOT_SUBMITTED", "menunggu persetujuan untuk Adobe Stock")]
    approve = await stock_owner.client.post(
        f"/api/v1/stock/submissions/{submission['id']}/approve",
        json={"payload_hash": submission["payload_hash"]},
    )
    assert approve.status_code == 200, approve.text
    assert await raised() == [
        ("STOCK_READY_NOT_SUBMITTED", "sudah disetujui untuk Adobe Stock, belum diunggah")
    ]
    assert (await mark(operator, submission, "submitted")).status_code == 200
    assert await raised() == [("STOCK_REVIEW_STALE", "di Adobe Stock belum ada keputusan")]
    assert (await mark(operator, submission, "under-review")).status_code == 200
    assert await raised() == [("STOCK_REVIEW_STALE", "di Adobe Stock belum ada keputusan")]
    assert (await mark(operator, submission, "accepted", external_asset_id="A1")).status_code == 200
    assert await raised() == []


async def test_a_submission_without_a_decision_grows_old(
    stock_owner: Member, operator: Member, look: Look, admin_db: asyncpg.Connection
) -> None:
    submission = await approved(stock_owner, operator, admin_db)
    assert await look.after(60, "STOCK_REVIEW_STALE") == []  # approved, not uploaded yet
    assert (await mark(operator, submission, "submitted")).status_code == 200

    assert await look.after(29, "STOCK_REVIEW_STALE") == []
    [found] = await look.after(30, "STOCK_REVIEW_STALE")
    assert (found.subject_id, found.link) == (submission["id"], f"/stock/items/{submission['item_id']}")
    assert "Adobe Stock" in found.title

    assert (await mark(operator, submission, "under-review")).status_code == 200
    assert len(await look.after(30, "STOCK_REVIEW_STALE")) == 1
    assert (await mark(operator, submission, "accepted", external_asset_id="A1")).status_code == 200
    assert await look.after(60, "STOCK_REVIEW_STALE") == []


async def test_a_rejected_clip_waits_for_a_new_try(
    stock_owner: Member, operator: Member, look: Look, admin_db: asyncpg.Connection
) -> None:
    await enable(admin_db, operator)
    item, version = await ready_item(operator, admin_db)
    first = (await request(operator, body_for(item, version))).json()
    approve = await stock_owner.client.post(
        f"/api/v1/stock/submissions/{first['id']}/approve", json={"payload_hash": first["payload_hash"]}
    )
    assert approve.status_code == 200, approve.text
    assert (await mark(operator, first, "submitted")).status_code == 200
    rejected = await mark(
        operator, first, "rejected", rejection_code="TECHNICAL_QUALITY", note="Gambar terlalu gelap."
    )
    assert rejected.status_code == 200, rejected.text

    assert await look.after(13, "STOCK_REJECTED_OPEN") == []
    [found] = await look.after(14, "STOCK_REJECTED_OPEN")
    assert (found.subject_id, found.age_days) == (first["id"], 14)
    assert await look.after(30, "STOCK_READY_NOT_SUBMITTED") == []  # one problem, one line

    second = await request(operator, body_for(item, version))
    assert second.status_code == 201, second.text
    assert await look.after(14, "STOCK_REJECTED_OPEN") == []


async def test_the_best_sellers_of_ninety_days(
    harness: Harness, stock_owner: Member, operator: Member, look: Look, admin_db: asyncpg.Connection
) -> None:
    popular = await accepted(stock_owner, operator, admin_db, "A1")
    slow = await accepted(stock_owner, operator, admin_db, "A2")
    yesterday = str(jakarta_today(harness.clock) - timedelta(days=1))
    await posted(
        operator,
        stock_owner,
        csv_file(
            *(line(date=yesterday, asset="A1", ref=f"R{number}") for number in range(3)),
            *(line(date=yesterday, asset="A2", ref=f"S{number}") for number in range(2)),
        ),
    )

    [found] = await look.after(0, "STOCK_BEST_SELLER")

    assert found.subject_id == popular["item_id"] != slow["item_id"]
    assert "Terjual 3 unit" in found.detail
    assert await look.after(90, "STOCK_BEST_SELLER") == []


async def test_an_item_without_a_minimum_is_never_low(
    owner: Member, kopi: uuid.UUID, look: Look, admin_db: asyncpg.Connection
) -> None:
    item = await create_item(owner.client, kopi, "GULA")  # empty, and nobody set a minimum
    assert await look.all() == []
    await seed_balance(admin_db, item["id"], "5", "10")
    assert await look.all() == []


# ---------------------------------------------------------------------- finance
FINANCE = ("FINANCE_BILL_DUE", "FINANCE_COST_WAITING", "FINANCE_NO_COSTS", "FINANCE_LOSS")


def of_finance(found: list[Recommendation]) -> list[tuple[str, uuid.UUID | None]]:
    return sorted(((item.rule, item.business_unit_id) for item in found if item.rule in FINANCE), key=repr)


async def test_a_bill_is_due_until_it_is_paid_or_taken_back(
    owner: Member, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection, look: Look
) -> None:
    today = jakarta_today(look.clock)
    kopi, person = business_units["KOPI_RETAIL"], owner.user.id

    async def bill(unit: uuid.UUID | None, days: int, **values: Any) -> uuid.UUID:
        unpaid = UNPAID | {"due_on": today + timedelta(days=days)}
        return await insert_cost(admin_db, unit, person, spent_on=today, **(unpaid | values))

    shared = await bill(None, 3)
    own = await bill(kopi, 4)
    waits = await bill(kopi, 1, **WAITING, recorded_at=look.clock.now())
    back = await bill(kopi, 1)
    mirror = {"amount": -1_500_000, "due_on": today + timedelta(days=1), "reverses_id": back, "note": "Dobel"}
    await insert_cost(admin_db, kopi, person, spent_on=today, **(UNPAID | mirror))
    await insert_cost(admin_db, kopi, person, spent_on=today, paid_on=today)

    async def due(days: int) -> set[str]:
        return {found.subject_id for found in await look.after(days, "FINANCE_BILL_DUE")}

    assert await due(0) == {str(shared)}
    assert await due(1) == {str(shared), str(own)}
    assert await due(40) == {str(shared), str(own)}
    assert await look.after(0, "FINANCE_COST_WAITING") == []
    [waiting] = await look.after(1, "FINANCE_COST_WAITING")
    assert (waiting.subject_id, waiting.business_unit_id) == (str(waits), kopi)


async def test_a_unit_at_work_is_reminded_of_a_month_without_costs(
    owner: Member, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection, look: Look
) -> None:
    """A unit that did nothing yet is left alone; one that recorded a cost once is at work."""
    kopi, person = business_units["KOPI_RETAIL"], owner.user.id
    first = jakarta_today(look.clock).replace(day=1)
    last = first - timedelta(days=1)
    before = last.replace(day=1) - timedelta(days=1)
    assert of_finance(await look.all()) == []
    await insert_cost(admin_db, kopi, person, spent_on=before, paid_on=before)
    [without] = [item for item in await look.all() if item.rule in FINANCE]
    assert (without.rule, without.business_unit_id) == ("FINANCE_NO_COSTS", kopi)
    assert without.subject_id == f"{kopi}:{last:%Y-%m}"
    waits = await insert_cost(
        admin_db, kopi, person, spent_on=last, paid_on=last, recorded_at=look.clock.now(), **WAITING
    )
    assert of_finance(await look.all()) == []  # somebody did record it
    await admin_db.execute("UPDATE app.expenses SET status = 'BOOKED', version = 2 WHERE id = $1", waits)
    [loss] = [item for item in await look.all() if item.rule in FINANCE]
    assert (loss.rule, loss.amount, loss.business_unit_id) == ("FINANCE_LOSS", Decimal(LIMIT + 1), kopi)


@pytest.mark.usefixtures("midday")
async def test_a_shop_that_sold_and_wrote_down_no_cost_is_reminded(
    owner: Member, menu: SaleMenu, look: Look
) -> None:
    await sold(owner.client, menu, menu.langsung, 1, "25000", "biaya")
    today = jakarta_today(look.clock)
    next_month = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
    assert of_finance(await look.all()) == []  # the month is not over
    found = of_finance(await look.all(days=(next_month - today).days))
    assert found == [("FINANCE_NO_COSTS", owner.unit)]


async def test_what_is_about_the_company_can_be_put_away(
    harness: Harness,
    owner: Member,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
    look: Look,
) -> None:
    today = jakarta_today(look.clock)
    shared = await insert_cost(admin_db, None, owner.user.id, spent_on=today, **UNPAID, due_on=today)
    [item] = (await owner.client.get("/api/v1/insights/recommendations")).json()["items"]
    assert (item["rule"], item["business_unit_id"], item["business_unit_code"]) == (
        "FINANCE_BILL_DUE",
        None,
        "COMPANY",
    )
    hidden = await owner.client.post(
        "/api/v1/insights/recommendations/dismiss",
        json={"rule": "FINANCE_BILL_DUE", "subject_id": str(shared), "kind": "SNOOZE"},
    )
    assert hidden.status_code == 200, hidden.text
    assert await look.after(6, "FINANCE_BILL_DUE") == []
    assert len(await look.after(8, "FINANCE_BILL_DUE")) == 1


# ---------------------------------------------------------------------- personal data
async def test_a_request_about_personal_data_is_shown_until_it_is_answered(
    owner: Member, business_units: dict[str, uuid.UUID], look: Look
) -> None:
    customer = await owner.client.post(
        f"{KOPI}/customers", json={"business_unit_id": str(owner.unit), "name": "Rina", "phone": None}
    )
    asked = await owner.client.post(
        "/api/v1/privacy/requests",
        json={
            "person_kind": "KOPI_CUSTOMER",
            "person_id": customer.json()["id"],
            "kind": "PERBAIKAN",
            "received_at": look.clock.now().isoformat(),
            "received_via": "WHATSAPP",
            "identity_checked": True,
        },
    )
    assert asked.status_code == 201, asked.text
    request = asked.json()
    assert await look.after(0, "PRIVACY_REQUEST_DUE") == []  # three days are left
    [found] = await look.after(2, "PRIVACY_REQUEST_DUE")
    assert (found.subject_id, found.business_unit_id) == (request["id"], business_units["KOPI_RETAIL"])
    assert found.link == f"/privacy/{request['id']}"
    assert "Rina" not in found.title + found.detail

    done = await owner.client.post(
        f"/api/v1/privacy/requests/{request['id']}/close", json={"expected_version": request["version"]}
    )
    assert done.status_code == 200, done.text
    assert await look.after(9, "PRIVACY_REQUEST_DUE") == []
