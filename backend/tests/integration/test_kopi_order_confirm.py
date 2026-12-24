"""Confirming kopi orders (docs/phase-5/IMPLEMENTATION_PLAN.md Task 9, Review Focus 2, 3, 4 and 5): the
number, the snapshot of every line, the stock movements, idempotency, races and the business-day cut-off."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import asyncpg
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.assets import error_of
from tests.support.clients import client_events
from tests.support.creative import Member, member
from tests.support.kopi import (
    KOPI_SUSU_ADD_ONS,
    ORDERS,
    SaleMenu,
    activate_recipe,
    balance,
    botol,
    confirm,
    confirmed,
    create_order,
    create_recipe,
    get_order,
    kopi_susu_recipe,
    movements,
    order_body,
    order_moves,
    publish_price,
    sale_menu,
    susu,
)

JAKARTA = ZoneInfo("Asia/Jakarta")


@pytest.fixture
def unit(business_units: dict[str, uuid.UUID]) -> uuid.UUID:
    return business_units["KOPI_RETAIL"]


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")


@pytest.fixture
async def kasir(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kasir", "sales_cs", "KOPI_RETAIL")


@pytest.fixture
async def finance(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "keuangan", "finance", "KOPI_RETAIL")


@pytest.fixture
async def menu(owner: Member, unit: uuid.UUID, admin_db: asyncpg.Connection) -> SaleMenu:
    return await sale_menu(owner, unit, admin_db)


def at_jakarta(harness: Harness, hour: int, minute: int) -> datetime:
    """Set the clock to the latest past ``hour:minute`` in Jakarta (never ahead of real time, so the sessions
    signed in already stay valid) and return that local time."""
    now = datetime.now(UTC)
    local = now.astimezone(JAKARTA)
    target = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target > local:
        target -= timedelta(days=1)
    harness.clock.offset = target.astimezone(UTC) - now
    return target


def by_code(order: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {line["product_code"]: line for line in order["lines"]}


# ---------------------------------------------------------------------- section 12
async def test_the_section_12_order_is_numbered_priced_and_takes_its_stock(
    kasir: Member, finance: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    order = await create_order(kasir.client, order_body(menu.unit, menu.langsung, susu(menu), botol(menu)))
    assert (order["status"], order["number"], order["is_preview"]) == ("DRAFT", None, True)
    assert order["totals"]["subtotal"] == "151000"
    assert (order["totals"]["total"], order["needs_discount_approval"]) == ("151000", False)
    assert await order_moves(admin_db, order["id"]) == []

    done = await confirmed(kasir.client, order, "151000", "konfirmasi-121-01")
    day = date_text(done["business_date"])
    assert (done["status"], done["number"], done["is_preview"]) == ("DIKONFIRMASI", f"PSN/{day}/0001", False)
    assert done["payload_hash"] is None
    assert done["stock_warnings"] == []
    lines = by_code(done)
    susu_line = lines["KOPI_SUSU"]
    assert (susu_line["product_name"], susu_line["product_kind"], susu_line["quantity"]) == (
        "Kopi Susu Gula Aren",
        "RACIK",
        2,
    )
    assert (susu_line["unit_price"], susu_line["line_total"], susu_line["line_net"]) == (
        "33000",
        "66000",
        "66000",
    )
    assert sorted(
        (o["group_name"], o["option_code"], o["option_name"], o["add_on"]) for o in susu_line["options"]
    ) == [
        ("Suhu", "ES", "Es", "0"),
        ("Susu", "OAT", "Oat", "3000"),
        ("Ukuran", "BESAR", "Besar", "5000"),
    ]
    assert (lines["KOPI_BOTOL_1L"]["unit_price"], lines["KOPI_BOTOL_1L"]["options"]) == ("85000", [])
    # The cashier sees no cost.
    assert susu_line["hpp_unit"] is None
    assert done["totals"]["hpp_total"] is None
    assert done["totals"] == {
        "subtotal": "151000",
        "promo_percent": None,
        "promo": "0",
        "discount": "0",
        "total": "151000",
        "fee_percent": "0.00",
        "platform_fee": "0",
        "hpp_total": None,
    }

    # Base recipe plus the Besar and Oat deltas, twice; the 12 oz cup is swapped out (Review Focus 5).
    assert [
        (code, kind, quantity) for code, kind, quantity, _ in await order_moves(admin_db, order["id"])
    ] == [
        ("GELAS_16OZ", "PEMAKAIAN_PESANAN", Decimal("-2.000")),
        ("KOPI", "PEMAKAIAN_PESANAN", Decimal("-52.000")),
        ("PJ_KOPI_BOTOL_1L", "PENJUALAN_STOK", Decimal("-1.000")),
        ("SIRUP_AREN", "PEMAKAIAN_PESANAN", Decimal("-40.000")),
        ("SUSU_OAT", "PEMAKAIAN_PESANAN", Decimal("-300.000")),
        ("SUSU_SAPI", "PEMAKAIAN_PESANAN", Decimal("-120.000")),
    ]
    assert await balance(admin_db, menu.items["KOPI"]) == (Decimal("948.000"), Decimal("250.000000"))
    assert await balance(admin_db, menu.items["GELAS_12OZ"]) == (Decimal("100.000"), Decimal("800.000000"))
    assert await balance(admin_db, menu.items["PJ_KOPI_BOTOL_1L"]) == (
        Decimal("9.000"),
        Decimal("30000.000000"),
    )

    # Finance sees the HPP stored at the confirmation.
    seen = by_code(await get_order(finance.client, done))
    assert (seen["KOPI_SUSU"]["hpp_unit"], seen["KOPI_SUSU"]["hpp_total"]) == ("13800.0000", "27600.0000")
    assert (seen["KOPI_BOTOL_1L"]["hpp_unit"], seen["KOPI_BOTOL_1L"]["hpp_total"]) == (
        "30000.0000",
        "30000.0000",
    )
    assert (await get_order(finance.client, done))["totals"]["hpp_total"] == "57600.0000"

    stored = await admin_db.fetchrow(
        "SELECT number, subtotal, total, hpp_total, confirmed_by, confirm_idempotency_key "
        "FROM app.kopi_orders WHERE id = $1",
        uuid.UUID(order["id"]),
    )
    assert stored is not None
    assert (stored["subtotal"], stored["total"], stored["hpp_total"]) == (
        Decimal("151000.00"),
        Decimal("151000.00"),
        Decimal("57600.0000"),
    )
    assert (stored["confirmed_by"], stored["confirm_idempotency_key"]) == (kasir.user.id, "konfirmasi-121-01")
    assert [
        (row["from_status"], row["to_status"])
        for row in await admin_db.fetch(
            "SELECT from_status, to_status FROM app.kopi_order_transitions "
            "WHERE order_id = $1 ORDER BY created_at",
            uuid.UUID(order["id"]),
        )
    ] == [(None, "DRAFT"), ("DRAFT", "DIKONFIRMASI")]
    [(action, actor, metadata)] = await client_events(
        admin_db, "kopi_order", order["id"], "kopi.order.confirmed"
    )
    assert (action, actor) == ("kopi.order.confirmed", kasir.user.id)
    assert metadata == {
        "order_id": order["id"],
        "number": f"PSN/{day}/0001",
        "total": "151000",
        "platform_fee": "0",
        "hpp_total": "57600.0000",
    }


def date_text(iso: str) -> str:
    return iso.replace("-", "")


async def test_a_confirmed_order_keeps_its_snapshot_when_prices_and_recipes_change(
    owner: Member, kasir: Member, finance: Member, menu: SaleMenu
) -> None:
    order = await create_order(kasir.client, order_body(menu.unit, menu.langsung, susu(menu)))
    done = await confirmed(kasir.client, order, "66000", "konfirmasi-snap-01")
    before = await get_order(finance.client, done)

    await publish_price(
        owner.client, menu.kopi_susu["id"], "30000", option_add_ons={"BESAR": "9000", "OAT": "0"}
    )
    second = await create_recipe(
        owner.client, f"products/{menu.kopi_susu['id']}", kopi_susu_recipe(menu.items, waste_percent="5")
    )
    await activate_recipe(owner.client, second)

    after = await get_order(finance.client, done)
    assert after["lines"] == before["lines"]
    assert after["totals"] == before["totals"]
    assert by_code(after)["KOPI_SUSU"]["hpp_unit"] == "13800.0000"
    assert by_code(after)["KOPI_SUSU"]["unit_price"] == "33000"


async def test_a_negative_balance_is_warned_about_and_does_not_stop_the_confirmation(
    owner: Member, kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    menu = await sale_menu(owner, unit, admin_db, stock={"SUSU_OAT": ("100", "32")})
    order = await create_order(
        kasir.client, order_body(unit, menu.langsung, susu(menu, 1, "REGULER", "PANAS", "OAT"))
    )
    assert order["totals"]["total"] == "28000"
    assert order["stock_warnings"] == [
        {
            "item_id": menu.items["SUSU_OAT"],
            "item_code": "SUSU_OAT",
            "item_name": "Susu Oat",
            "base_unit": "ML",
            "after": "-50.000",
        }
    ]
    done = await confirmed(kasir.client, order, "28000", "konfirmasi-minus-01")
    assert done["status"] == "DIKONFIRMASI"
    assert await balance(admin_db, menu.items["SUSU_OAT"]) == (Decimal("-50.000"), Decimal("32.000000"))
    # Oat replaces the cow's milk entirely: no SUSU_SAPI movement at all.
    assert "SUSU_SAPI" not in [code for code, *_ in await order_moves(admin_db, order["id"])]


# ---------------------------------------------------------------------- Review Focus 4: prices move
async def test_a_price_change_between_preview_and_confirmation_is_refused_without_a_trace(
    owner: Member, kasir: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    order = await create_order(kasir.client, order_body(menu.unit, menu.langsung, susu(menu), botol(menu)))
    assert order["totals"]["total"] == "151000"
    await publish_price(owner.client, menu.kopi_susu["id"], "23000", option_add_ons=KOPI_SUSU_ADD_ONS)

    refused = await confirm(kasir.client, order, "151000", "konfirmasi-harga-01")
    assert error_of(refused) == (409, "ORDER_TOTAL_CHANGED")
    assert refused.json()["details"] == {"total": ["147000"]}
    assert await order_moves(admin_db, order["id"]) == []
    assert (await get_order(kasir.client, order))["status"] == "DRAFT"
    assert await admin_db.fetchval("SELECT count(*) FROM app.kopi_order_counters") == 0

    done = await confirmed(kasir.client, order, "147000", "konfirmasi-harga-02")
    assert done["number"].endswith("/0001")
    assert by_code(done)["KOPI_SUSU"]["unit_price"] == "31000"


# ---------------------------------------------------------------------- Review Focus 2: taps and races
async def test_the_same_key_confirms_once_and_another_key_finds_it_confirmed(
    kasir: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    order = await create_order(kasir.client, order_body(menu.unit, menu.langsung, susu(menu)))
    first = await confirmed(kasir.client, order, "66000", "konfirmasi-dua-kali")
    again = await confirmed(kasir.client, order, "66000", "konfirmasi-dua-kali")
    assert (again["id"], again["number"], again["version"]) == (
        first["id"],
        first["number"],
        first["version"],
    )
    assert len(await order_moves(admin_db, order["id"])) == 5
    assert error_of(await confirm(kasir.client, order, "65000", "konfirmasi-dua-kali")) == (
        409,
        "IDEMPOTENCY_KEY_REUSED",
    )
    assert error_of(await confirm(kasir.client, order, "66000", "konfirmasi-lain-01")) == (
        409,
        "INVALID_ORDER_TRANSITION",
    )
    assert error_of(await confirm(kasir.client, order, "66000", "x")) == (400, "VALIDATION_FAILED")


async def test_two_keys_racing_on_one_order_confirm_it_once(
    kasir: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    order = await create_order(kasir.client, order_body(menu.unit, menu.langsung, susu(menu), botol(menu)))
    results = await asyncio.gather(
        confirm(kasir.client, order, "151000", "konfirmasi-balapan-a"),
        confirm(kasir.client, order, "151000", "konfirmasi-balapan-b"),
    )
    assert sorted(error_of(result) if result.status_code != 200 else (200, "") for result in results) == [
        (200, ""),
        (409, "INVALID_ORDER_TRANSITION"),
    ]
    assert len(await order_moves(admin_db, order["id"])) == 6
    assert await balance(admin_db, menu.items["KOPI"]) == (Decimal("948.000"), Decimal("250.000000"))
    assert await admin_db.fetchval("SELECT last_value FROM app.kopi_order_counters") == 1


async def test_two_orders_confirmed_together_take_both_from_a_shared_item(
    kasir: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    first = await create_order(kasir.client, order_body(menu.unit, menu.langsung, susu(menu)))
    second = await create_order(
        kasir.client, order_body(menu.unit, menu.langsung, susu(menu, 3, "REGULER", "PANAS", "SAPI"))
    )
    done = await asyncio.gather(
        confirmed(kasir.client, first, "66000", "konfirmasi-bersama-a"),
        confirmed(kasir.client, second, "75000", "konfirmasi-bersama-b"),
    )
    assert sorted(order["number"][-4:] for order in done) == ["0001", "0002"]
    # 2 x 26 g and 3 x 18 g of coffee.
    assert await balance(admin_db, menu.items["KOPI"]) == (Decimal("894.000"), Decimal("250.000000"))
    coffee = [
        row for row in await movements(admin_db, menu.items["KOPI"]) if row["kind"] == "PEMAKAIAN_PESANAN"
    ]
    assert len(coffee) == 2
    on_hand = Decimal("1000.000")
    for row in coffee:
        on_hand += row["quantity"]
        assert row["on_hand_after"] == on_hand


# ---------------------------------------------------------------------- Review Focus 3: the cut-off
async def test_a_draft_from_before_the_cut_off_is_not_confirmed_after_it(
    harness: Harness, kasir: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    local = at_jakarta(harness, 3, 55)
    order = await create_order(kasir.client, order_body(menu.unit, menu.langsung, susu(menu)))
    assert order["business_date"] == str(local.date() - timedelta(days=1))

    harness.clock.advance(timedelta(minutes=10))  # 04:05: a new business day
    assert error_of(await confirm(kasir.client, order, "66000", "konfirmasi-lewat-01")) == (
        409,
        "ORDER_DAY_PASSED",
    )
    assert await order_moves(admin_db, order["id"]) == []
    cancelled = await kasir.client.post(f"{ORDERS}/{order['id']}/cancel", json={"reason": "Draf kemarin"})
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "DIBATALKAN"


async def test_an_order_at_half_past_one_is_numbered_with_the_day_before(
    harness: Harness, kasir: Member, menu: SaleMenu
) -> None:
    local = at_jakarta(harness, 1, 30)
    order = await create_order(kasir.client, order_body(menu.unit, menu.langsung, botol(menu)))
    done = await confirmed(kasir.client, order, "85000", "konfirmasi-larut-01")
    yesterday = local.date() - timedelta(days=1)
    assert done["business_date"] == str(yesterday)
    assert done["number"] == f"PSN/{yesterday:%Y%m%d}/0001"
