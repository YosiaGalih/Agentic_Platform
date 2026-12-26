"""Kopi order drafts, the cashier's menu, cancelling and finishing (docs/phase-5/IMPLEMENTATION_PLAN.md
Task 9): prices and options checked on every change, lines merged, promos by period, costs only for cost
readers."""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from app.domains.kopi.business_day import current_business_date
from sqlalchemy import event

from tests.conftest import Harness, SeedUser
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import client_events, unit_session
from tests.support.creative import Member, member
from tests.support.kopi import (
    CHANNELS,
    CUSTOMERS,
    KOPI_SUSU_ADD_ONS,
    MENU,
    ORDERS,
    PRODUCTS,
    RECEIPTS,
    SaleMenu,
    activate_recipe,
    balance,
    botol,
    confirmed,
    create_channel,
    create_customer,
    create_order,
    create_product,
    create_recipe,
    get_order,
    key,
    option,
    order_body,
    order_line,
    order_moves,
    publish_price,
    receipt_body,
    receipt_line,
    sale_menu,
    susu,
    update_body,
)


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
async def marketing(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kopi", "marketing_operator", "KOPI_RETAIL")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    """Finance of another unit: holds kopi.orders.read and kopi.catalog.read there only."""
    return await member(harness, seed_user, business_units, "luar", "finance", "CLIENT_SERVICES")


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    """A creative operator of the Kopi unit: no kopi permission at all."""
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "KOPI_RETAIL")


@pytest.fixture
async def stranger(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    """A cashier of another unit: holds kopi.orders.* there, so a Kopi order is simply not found."""
    return await member(harness, seed_user, business_units, "asing", "sales_cs", "CLIENT_SERVICES")


@pytest.fixture
async def menu(owner: Member, unit: uuid.UUID, admin_db: asyncpg.Connection) -> SaleMenu:
    return await sale_menu(owner, unit, admin_db)


def problems(response: Any) -> list[str]:
    assert error_of(response) == (400, "OPTION_SELECTION_INVALID"), response.text
    return list(response.json()["details"]["problems"])


async def kopi_hitam(owner: Member, menu: SaleMenu) -> tuple[dict[str, Any], dict[str, str]]:
    """A second RACIK product whose options can push a cup below zero and whose add-on group allows one."""
    product = await create_product(owner.client, menu.unit, "KOPI_HITAM", name="Kopi Hitam")
    recipe = await create_recipe(
        owner.client,
        f"products/{product['id']}",
        {
            "waste_percent": "0",
            "lines": [
                {"item_id": menu.items["KOPI"], "quantity": "18"},
                {"item_id": menu.items["GELAS_12OZ"], "quantity": "1"},
            ],
            "groups": [
                {
                    "code": "SAJI",
                    "name": "Saji",
                    "rule": "PILIH_SATU",
                    "max_select": 1,
                    "options": [
                        option("GELAS", menu.items, default=True),
                        option("BAWA_SENDIRI", menu.items, GELAS_12OZ="-1"),
                    ],
                },
                {
                    "code": "EXTRA",
                    "name": "Extra",
                    "rule": "TAMBAHAN",
                    "max_select": 1,
                    "options": [
                        option("EXTRA_SHOT", menu.items, KOPI="18"),
                        option("HEMAT", menu.items, GELAS_12OZ="-1"),
                    ],
                },
            ],
        },
    )
    recipe = await activate_recipe(owner.client, recipe)
    await publish_price(
        owner.client,
        product["id"],
        "15000",
        option_add_ons={"GELAS": "0", "BAWA_SENDIRI": "0", "EXTRA_SHOT": "4000", "HEMAT": "0"},
    )
    return product, {o["code"]: o["id"] for g in recipe["groups"] for o in g["options"]}


# ---------------------------------------------------------------------- the menu
async def test_the_menu_shows_each_product_with_its_price_options_and_stock(
    owner: Member,
    kasir: Member,
    marketing: Member,
    creative: Member,
    outsider: Member,
    stranger: Member,
    menu: SaleMenu,
) -> None:
    unpriced = await create_product(owner.client, menu.unit, "TEH_TARIK", name="Teh Tarik")
    await publish_price(
        owner.client, menu.botol["id"], "85000", channel_prices={menu.pesan_antar["id"]: "90000"}
    )
    params = {"business_unit_id": str(menu.unit), "channel_id": menu.langsung["id"]}

    response = await kasir.client.get(MENU, params=params)
    assert response.status_code == 200, response.text
    products = {product["code"]: product for product in response.json()["products"]}
    susu_item = products["KOPI_SUSU"]
    assert (susu_item["kind"], susu_item["unit_price"], susu_item["sellable"], susu_item["on_hand"]) == (
        "RACIK",
        "25000",
        True,
        None,
    )
    assert [(g["code"], g["rule"], g["max_select"]) for g in susu_item["groups"]] == [
        ("UKURAN", "PILIH_SATU", 1),
        ("SUHU", "PILIH_SATU", 1),
        ("SUSU", "PILIH_SATU", 1),
        ("TAMBAHAN", "TAMBAHAN", 2),
    ]
    assert [
        (o["code"], o["name"], o["is_default"], o["add_on"]) for o in susu_item["groups"][0]["options"]
    ] == [
        ("REGULER", "Reguler", True, "0"),
        ("BESAR", "Besar", False, "5000"),
    ]
    assert susu_item["groups"][0]["options"][1]["id"] == menu.options["BESAR"]
    bottle = products["KOPI_BOTOL_1L"]
    assert (bottle["kind"], bottle["unit_price"], bottle["on_hand"], bottle["groups"]) == (
        "STOK",
        "85000",
        "10.000",
        [],
    )
    assert (products["TEH_TARIK"]["unit_price"], products["TEH_TARIK"]["sellable"]) == (None, False)
    assert products["TEH_TARIK"]["id"] == unpriced["id"]

    on_marketplace = await kasir.client.get(MENU, params=params | {"channel_id": menu.pesan_antar["id"]})
    assert {p["code"]: p["unit_price"] for p in on_marketplace.json()["products"]}["KOPI_BOTOL_1L"] == "90000"

    # Catalog readers see the menu; nobody else does.
    assert (await marketing.client.get(MENU, params=params)).status_code == 200
    assert error_of(await creative.client.get(MENU, params=params)) == (403, "PERMISSION_DENIED")
    assert error_of(await outsider.client.get(MENU, params=params)) == (403, "SCOPE_DENIED")
    assert error_of(await stranger.client.get(MENU, params=params)) == (403, "SCOPE_DENIED")
    assert field_errors(await kasir.client.get(MENU, params=params | {"channel_id": str(uuid.uuid4())})) == [
        ("channel_id", "unknown")
    ]


async def test_a_longer_menu_takes_no_more_queries(harness: Harness, owner: Member, menu: SaleMenu) -> None:
    """The cashier loads the menu before every order: prices are read for all products together."""
    params = {"business_unit_id": str(menu.unit), "channel_id": menu.langsung["id"]}
    statements: list[str] = []

    def count(_conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        statements.append(statement)

    engine = harness.services.database.engine.sync_engine
    event.listen(engine, "before_cursor_execute", count)
    try:
        assert (await owner.client.get(MENU, params=params)).status_code == 200
        short = len(statements)
        for number in range(5):
            product = await create_product(owner.client, menu.unit, f"TEH_{number}", name=f"Teh {number}")
            await publish_price(owner.client, product["id"], str(8000 + number))
        statements.clear()
        longer = await owner.client.get(MENU, params=params)
    finally:
        event.remove(engine, "before_cursor_execute", count)

    prices = {product["code"]: product["unit_price"] for product in longer.json()["products"]}
    assert [prices[f"TEH_{number}"] for number in range(5)] == ["8000", "8001", "8002", "8003", "8004"]
    assert len(statements) == short


# ---------------------------------------------------------------------- drafts
async def test_identical_lines_merge_and_different_options_stay_apart(
    kasir: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    besar_es_oat = susu(menu, 1)
    same_in_another_order = order_line(menu.kopi_susu["id"], 1, menu.picks("OAT", "ES", "BESAR"))
    plain = susu(menu, 1, "REGULER", "PANAS", "SAPI")
    order = await create_order(
        kasir.client, order_body(menu.unit, menu.langsung, besar_es_oat, plain, same_in_another_order)
    )
    assert [(line["line_no"], line["quantity"], line["unit_price"]) for line in order["lines"]] == [
        (1, 2, "33000"),
        (2, 1, "25000"),
    ]
    assert order["totals"]["subtotal"] == "91000"
    assert order["business_date"] == str(await business_date_of(admin_db, order["id"]))
    [(action, actor, _)] = await client_events(admin_db, "kopi_order", order["id"], "kopi.order.created")
    assert (action, actor) == ("kopi.order.created", kasir.user.id)

    # Replacing the lines keeps the merge rule; the version moves on.
    changed = await kasir.client.put(
        f"{ORDERS}/{order['id']}", json=update_body(order, lines=[besar_es_oat, besar_es_oat, botol(menu)])
    )
    assert changed.status_code == 200, changed.text
    assert [(line["product_code"], line["quantity"]) for line in changed.json()["lines"]] == [
        ("KOPI_SUSU", 2),
        ("KOPI_BOTOL_1L", 1),
    ]
    assert (changed.json()["totals"]["total"], changed.json()["version"]) == ("151000", order["version"] + 1)
    assert error_of(await kasir.client.put(f"{ORDERS}/{order['id']}", json=update_body(order))) == (
        409,
        "STALE_ORDER",
    )
    many = [order_line(menu.botol["id"], 1)] * 51
    assert (
        error_of(
            await kasir.client.put(f"{ORDERS}/{order['id']}", json=update_body(changed.json(), lines=many))
        )[0]
        == 400
    )
    assert error_of(await kasir.client.post(ORDERS, json=order_body(menu.unit, menu.langsung))) == (
        400,
        "VALIDATION_FAILED",
    )


async def business_date_of(admin_db: asyncpg.Connection, order_id: str) -> Any:
    return await admin_db.fetchval(
        "SELECT business_date FROM app.kopi_orders WHERE id = $1", uuid.UUID(order_id)
    )


async def test_every_bad_option_selection_is_named(owner: Member, kasir: Member, menu: SaleMenu) -> None:
    hitam, picks = await kopi_hitam(owner, menu)

    async def post(*lines: dict[str, Any]) -> Any:
        return await kasir.client.post(ORDERS, json=order_body(menu.unit, menu.langsung, *lines))

    assert problems(
        await post(order_line(menu.kopi_susu["id"], 1, [*menu.picks("BESAR", "ES"), picks["GELAS"]]))
    ) == [
        "NOT_FOR_PRODUCT",
        "PILIH_SATU_MISSING",
    ]
    assert problems(await post(susu(menu, 1, "BESAR", "ES"))) == ["PILIH_SATU_MISSING"]
    assert problems(await post(susu(menu, 1, "REGULER", "BESAR", "ES", "OAT"))) == ["PILIH_SATU_TWICE"]
    assert problems(
        await post(order_line(hitam["id"], 1, [picks["GELAS"], picks["EXTRA_SHOT"], picks["HEMAT"]]))
    ) == ["TOO_MANY_IN_GROUP"]
    eleven = [str(uuid.uuid4()) for _ in range(11)]
    assert problems(await post(order_line(menu.kopi_susu["id"], 1, eleven))) == ["TOO_MANY_OPTIONS"]
    assert problems(await post(order_line(menu.botol["id"], 1, menu.picks("BESAR")))) == ["OPTIONS_ON_STOK"]
    refused = await post(susu(menu), order_line(menu.botol["id"], 1, menu.picks("ES")))
    assert problems(refused) == ["OPTIONS_ON_STOK"]
    named = [(error["field"], error["code"]) for error in refused.json()["field_errors"]]
    assert named == [("lines[1].option_ids", "options_on_stok")]
    assert field_errors(await post(susu(menu, 1, "BESAR", "BESAR", "ES", "OAT"))) == [
        ("lines[0].option_ids", "duplicate")
    ]
    # Bring-your-own cup and the "hemat" add-on both take the cup away: below zero.
    below = await post(order_line(hitam["id"], 1, [picks["BAWA_SENDIRI"], picks["HEMAT"]]))
    assert error_of(below) == (400, "OPTION_USAGE_NEGATIVE")
    fine = await post(order_line(hitam["id"], 1, [picks["BAWA_SENDIRI"], picks["EXTRA_SHOT"]]))
    assert fine.status_code == 201, fine.text
    assert fine.json()["totals"]["total"] == "19000"


async def test_unsellable_products_and_missing_add_ons_are_refused(
    owner: Member, kasir: Member, menu: SaleMenu
) -> None:
    unpriced = await create_product(owner.client, menu.unit, "TEH_TARIK", name="Teh Tarik")
    no_recipe = await create_product(owner.client, menu.unit, "AIR_JAHE", name="Air Jahe")
    await publish_price(owner.client, no_recipe["id"], "8000")
    archived = await create_product(owner.client, menu.unit, "BOTOL_LAMA", kind="STOK", name="Botol Lama")
    await publish_price(owner.client, archived["id"], "50000")
    gone = await owner.client.patch(
        f"{PRODUCTS}/{archived['id']}", json={"expected_version": archived["version"], "status": "ARCHIVED"}
    )
    assert gone.status_code == 200, gone.text
    for product in (unpriced, no_recipe, archived):
        refused = await kasir.client.post(
            ORDERS, json=order_body(menu.unit, menu.langsung, order_line(product["id"]))
        )
        assert error_of(refused) == (409, "PRODUCT_NOT_SELLABLE"), product["code"]
        assert refused.json()["details"] == {"product_ids": [product["id"]]}
    unknown = await kasir.client.post(
        ORDERS, json=order_body(menu.unit, menu.langsung, order_line(str(uuid.uuid4())))
    )
    assert field_errors(unknown) == [("lines[0].product_id", "unknown")]

    # A new price version without the Extra Shot add-on.
    without_extra = {code: add_on for code, add_on in KOPI_SUSU_ADD_ONS.items() if code != "EXTRA_SHOT"}
    await publish_price(owner.client, menu.kopi_susu["id"], "25000", option_add_ons=without_extra)
    missing = await kasir.client.post(
        ORDERS, json=order_body(menu.unit, menu.langsung, susu(menu, 1, "BESAR", "ES", "OAT", "EXTRA_SHOT"))
    )
    assert error_of(missing) == (409, "OPTION_PRICE_MISSING")
    assert missing.json()["details"] == {"option_codes": ["EXTRA_SHOT"]}
    assert (
        await kasir.client.post(ORDERS, json=order_body(menu.unit, menu.langsung, susu(menu)))
    ).status_code == 201


async def test_a_draft_names_its_customer_and_channel_from_its_own_unit(
    owner: Member, kasir: Member, stranger: Member, menu: SaleMenu, business_units: dict[str, uuid.UUID]
) -> None:
    customer = await create_customer(kasir.client, menu.unit, "Kantor Pak Budi")
    order = await create_order(
        kasir.client,
        order_body(menu.unit, menu.langsung, susu(menu), customer_id=customer["id"], note="Antar jam 10"),
    )
    assert (order["customer_id"], order["customer_name"], order["note"]) == (
        customer["id"],
        "Kantor Pak Budi",
        "Antar jam 10",
    )
    archived = await kasir.client.post(f"{CUSTOMERS}/{customer['id']}/archive")
    assert archived.status_code == 200, archived.text
    for customer_id, code in ((customer["id"], "archived"), (str(uuid.uuid4()), "unknown")):
        assert field_errors(
            await kasir.client.post(
                ORDERS, json=order_body(menu.unit, menu.langsung, susu(menu), customer_id=customer_id)
            )
        ) == [("customer_id", code)]
    paused = await create_channel(owner.client, menu.unit, "TOKO_LAMA")
    stopped = await owner.client.patch(
        f"{CHANNELS}/{paused['id']}", json={"expected_version": paused["version"], "status": "ARCHIVED"}
    )
    assert stopped.status_code == 200, stopped.text
    assert field_errors(await kasir.client.post(ORDERS, json=order_body(menu.unit, paused, susu(menu)))) == [
        ("channel_id", "not_active")
    ]
    elsewhere = business_units["CLIENT_SERVICES"]
    assert error_of(
        await kasir.client.post(ORDERS, json=order_body(elsewhere, menu.langsung, susu(menu)))
    ) == (
        403,
        "SCOPE_DENIED",
    )
    assert error_of(
        await stranger.client.post(ORDERS, json=order_body(elsewhere, menu.langsung, susu(menu)))
    ) == (409, "NOT_A_KOPI_UNIT")


async def test_a_channel_promo_applies_only_in_its_period_and_the_fee_follows_the_total(
    harness: Harness, owner: Member, kasir: Member, menu: SaleMenu
) -> None:
    async with unit_session(harness, owner) as session:
        today = await current_business_date(session, menu.unit, harness.services.clock)
    path = f"{CHANNELS}/{menu.pesan_antar['id']}/promos"
    now = await owner.client.post(
        path, json={"promo_percent": 30, "starts_on": str(today), "ends_on": str(today + timedelta(days=3))}
    )
    assert now.status_code == 201, now.text
    later_channel = await create_channel(
        owner.client, menu.unit, "GOFOOD", kind="MARKETPLACE", fee_percent="20"
    )
    later = await owner.client.post(
        f"{CHANNELS}/{later_channel['id']}/promos",
        json={
            "promo_percent": 30,
            "starts_on": str(today + timedelta(days=1)),
            "ends_on": str(today + timedelta(days=3)),
        },
    )
    assert later.status_code == 201, later.text

    order = await create_order(kasir.client, order_body(menu.unit, menu.pesan_antar, susu(menu)))
    assert order["totals"] == {
        "subtotal": "66000",
        "promo_percent": 30,
        "promo": "19800",
        "discount": "0",
        "total": "46200",
        "fee_percent": "20.00",
        "platform_fee": "9240",
        "hpp_total": None,
    }
    # A channel promo is not a manual discount: no approval, whatever the policy.
    assert (order["status"], order["needs_discount_approval"]) == ("DRAFT", False)
    done = await confirmed(kasir.client, order, "46200", "konfirmasi-promo-01")
    assert done["totals"]["promo"] == "19800"
    assert (done["lines"][0]["line_promo"], done["lines"][0]["line_fee"]) == ("19800", "9240")

    outside = await create_order(kasir.client, order_body(menu.unit, later_channel, susu(menu)))
    assert (outside["totals"]["promo_percent"], outside["totals"]["promo"], outside["totals"]["total"]) == (
        None,
        "0",
        "66000",
    )
    assert outside["totals"]["platform_fee"] == "13200"


# ---------------------------------------------------------------------- who sees what
async def test_costs_are_shown_to_cost_readers_and_orders_stay_in_their_unit(
    owner: Member,
    kasir: Member,
    finance: Member,
    marketing: Member,
    outsider: Member,
    stranger: Member,
    menu: SaleMenu,
    admin_db: asyncpg.Connection,
) -> None:
    order = await create_order(kasir.client, order_body(menu.unit, menu.langsung, susu(menu), botol(menu)))
    assert all(line["hpp_unit"] is None for line in order["lines"])
    preview = await get_order(finance.client, order)
    assert [line["hpp_unit"] for line in preview["lines"]] == ["13800.0000", "30000.0000"]
    assert preview["totals"]["hpp_total"] == "57600.0000"

    done = await confirmed(kasir.client, order, "151000", "konfirmasi-lihat-01")
    assert (await get_order(kasir.client, done))["totals"]["hpp_total"] is None
    assert (await get_order(finance.client, done))["totals"]["hpp_total"] == "57600.0000"
    assert (await get_order(owner.client, done))["lines"][0]["hpp_unit"] == "13800.0000"

    assert error_of(await stranger.client.get(f"{ORDERS}/{order['id']}")) == (404, "NOT_FOUND")
    assert error_of(await outsider.client.get(f"{ORDERS}/{order['id']}")) == (404, "NOT_FOUND")
    assert error_of(await marketing.client.get(f"{ORDERS}/{order['id']}")) == (403, "PERMISSION_DENIED")
    assert error_of(
        await finance.client.post(ORDERS, json=order_body(menu.unit, menu.langsung, susu(menu)))
    ) == (
        403,
        "PERMISSION_DENIED",
    )
    assert await last_denial(admin_db, finance.user.id) == (
        "permission_denied",
        "kopi.order.create",
        "kopi.orders.manage",
    )
    assert error_of(await stranger.client.post(f"{ORDERS}/{order['id']}/cancel", json={"reason": "x"})) == (
        404,
        "NOT_FOUND",
    )

    draft = await create_order(kasir.client, order_body(menu.unit, menu.langsung, botol(menu)))
    listed = await finance.client.get(ORDERS, params={"business_unit_id": str(menu.unit)})
    assert listed.status_code == 200, listed.text
    assert [(o["id"], o["status"], o["number"], o["total"]) for o in listed.json()["items"]] == [
        (draft["id"], "DRAFT", None, None),
        (done["id"], "DIKONFIRMASI", done["number"], "151000"),
    ]
    only_drafts = await kasir.client.get(
        ORDERS,
        params={
            "business_unit_id": str(menu.unit),
            "status": "DRAFT",
            "business_date": done["business_date"],
        },
    )
    assert [o["id"] for o in only_drafts.json()["items"]] == [draft["id"]]
    assert error_of(await stranger.client.get(ORDERS, params={"business_unit_id": str(menu.unit)})) == (
        403,
        "SCOPE_DENIED",
    )


# ---------------------------------------------------------------------- cancel and finish
async def test_cancelling_reverses_the_stock_only_when_nothing_was_made(
    owner: Member, kasir: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    coffee = menu.items["KOPI"]
    draft = await create_order(kasir.client, order_body(menu.unit, menu.langsung, susu(menu)))
    assert field_errors(
        await kasir.client.post(
            f"{ORDERS}/{draft['id']}/cancel", json={"reason": "Salah", "stock": "BELUM_DIBUAT"}
        )
    ) == [("stock", "not_for_draft")]
    assert error_of(await kasir.client.post(f"{ORDERS}/{draft['id']}/cancel", json={})) == (
        400,
        "VALIDATION_FAILED",
    )
    gone = await kasir.client.post(f"{ORDERS}/{draft['id']}/cancel", json={"reason": "Pelanggan batal"})
    assert gone.status_code == 200, gone.text
    assert (gone.json()["status"], gone.json()["cancel_reason"], gone.json()["cancel_stock"]) == (
        "DIBATALKAN",
        "Pelanggan batal",
        None,
    )
    assert error_of(await kasir.client.post(f"{ORDERS}/{draft['id']}/cancel", json={"reason": "Lagi"})) == (
        409,
        "INVALID_ORDER_TRANSITION",
    )

    # Not made yet: the stock comes back at the cost it left with, and the average follows the formula.
    order = await create_order(kasir.client, order_body(menu.unit, menu.langsung, susu(menu)))
    done = await confirmed(kasir.client, order, "66000", "konfirmasi-batal-01")
    assert await balance(admin_db, coffee) == (Decimal("948.000"), Decimal("250.000000"))
    today = done["business_date"]
    receipt = await kasir.client.post(
        RECEIPTS,
        json=receipt_body(menu.unit, [receipt_line(coffee, "1000", "BASE", "300000")], received_on=today),
        headers=key("terima-kopi-batal-01"),
    )
    assert receipt.status_code == 201, receipt.text
    assert await balance(admin_db, coffee) == (Decimal("1948.000"), Decimal("275.667351"))
    assert error_of(await kasir.client.post(f"{ORDERS}/{order['id']}/cancel", json={"reason": "Batal"})) == (
        400,
        "VALIDATION_FAILED",
    )
    back = await kasir.client.post(
        f"{ORDERS}/{order['id']}/cancel", json={"reason": "Mesin rusak", "stock": "BELUM_DIBUAT"}
    )
    assert back.status_code == 200, back.text
    assert (back.json()["status"], back.json()["cancel_stock"], back.json()["number"]) == (
        "DIBATALKAN",
        "BELUM_DIBUAT",
        done["number"],
    )
    returned = await order_moves(admin_db, order["id"], "ORDER_CANCEL")
    assert [(code, kind, quantity, cost) for code, kind, quantity, cost in returned if code == "KOPI"] == [
        ("KOPI", "PEMBALIKAN", Decimal("52.000"), Decimal("250.000000"))
    ]
    assert len(returned) == 5
    # (1948 x 275.667351 + 52 x 250) / 2000, half up to six places.
    assert await balance(admin_db, coffee) == (Decimal("2000.000"), Decimal("275.000000"))
    assert await balance(admin_db, menu.items["GELAS_16OZ"]) == (Decimal("100.000"), Decimal("1000.000000"))

    # Already made: the stock stays used.
    made = await create_order(kasir.client, order_body(menu.unit, menu.langsung, botol(menu)))
    made = await confirmed(kasir.client, made, "85000", "konfirmasi-batal-02")
    kept = await kasir.client.post(
        f"{ORDERS}/{made['id']}/cancel", json={"reason": "Tumpah", "stock": "SUDAH_DIBUAT"}
    )
    assert kept.status_code == 200, kept.text
    assert await order_moves(admin_db, made["id"], "ORDER_CANCEL") == []
    assert await balance(admin_db, menu.items["PJ_KOPI_BOTOL_1L"]) == (
        Decimal("9.000"),
        Decimal("30000.000000"),
    )
    [(_, actor, metadata)] = await client_events(admin_db, "kopi_order", made["id"], "kopi.order.cancelled")
    assert (actor, metadata["stock"], metadata["from_status"]) == (
        kasir.user.id,
        "SUDAH_DIBUAT",
        "DIKONFIRMASI",
    )


async def test_finishing_a_direct_order_waits_for_payment_or_a_named_pay_later_customer(
    kasir: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    draft = await create_order(kasir.client, order_body(menu.unit, menu.langsung, botol(menu)))
    assert error_of(await kasir.client.post(f"{ORDERS}/{draft['id']}/fulfil", json={})) == (
        409,
        "INVALID_ORDER_TRANSITION",
    )
    order = await confirmed(kasir.client, draft, "85000", "konfirmasi-selesai-01")
    assert error_of(await kasir.client.post(f"{ORDERS}/{order['id']}/fulfil", json={})) == (
        409,
        "UNPAID_ORDER",
    )
    assert error_of(await kasir.client.post(f"{ORDERS}/{order['id']}/fulfil", json={"pay_later": True})) == (
        400,
        "PAY_LATER_NEEDS_CUSTOMER",
    )
    customer = await create_customer(kasir.client, menu.unit, "Kantor Bu Sari")
    later = await kasir.client.post(
        f"{ORDERS}/{order['id']}/fulfil", json={"pay_later": True, "customer_id": customer["id"]}
    )
    assert later.status_code == 200, later.text
    assert (later.json()["status"], later.json()["pay_later"], later.json()["customer_id"]) == (
        "SELESAI",
        True,
        customer["id"],
    )
    assert later.json()["fulfilled_at"] is not None
    assert error_of(await kasir.client.post(f"{ORDERS}/{order['id']}/fulfil", json={})) == (
        409,
        "INVALID_ORDER_TRANSITION",
    )
    assert error_of(
        await kasir.client.post(
            f"{ORDERS}/{order['id']}/cancel", json={"reason": "Telat", "stock": "SUDAH_DIBUAT"}
        )
    ) == (409, "INVALID_ORDER_TRANSITION")

    # A marketplace order is paid out by the platform later: it finishes unpaid.
    online = await create_order(kasir.client, order_body(menu.unit, menu.pesan_antar, botol(menu)))
    online = await confirmed(kasir.client, online, "85000", "konfirmasi-selesai-02")
    finished = await kasir.client.post(f"{ORDERS}/{online['id']}/fulfil", json={})
    assert finished.status_code == 200, finished.text
    assert (finished.json()["status"], finished.json()["pay_later"]) == ("SELESAI", False)
    assert await order_moves(admin_db, online["id"], "ORDER_CANCEL") == []
