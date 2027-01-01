"""KOPI BUKA TUTUP settings, catalog, channels and prices (docs/phase-5/DESIGN.md sections 5 and 9;
IMPLEMENTATION_PLAN.md Task 3): who reads and changes them, what is versioned, and what is refused."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta

import asyncpg
import httpx
import pytest
from app.domains.clients.numbering import JAKARTA
from app.domains.kopi.business_day import business_date, current_business_date
from app.domains.kopi.channels import active_promo, current_policy
from app.domains.kopi.prices import prices_on_channel

from tests.conftest import Harness, SeedUser, login
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import client_events, stale, unit_session
from tests.support.creative import Member, member
from tests.support.kopi import (
    CHANNELS,
    DISCOUNT_POLICY,
    ITEMS,
    PRODUCTS,
    PROMOS,
    SETTINGS,
    SUPPLIERS,
    balance,
    create_channel,
    create_item,
    create_product,
    get_channel,
    item_body,
    kopi_unit,
    publish_price,
)

BIDI = "\u202e"  # RIGHT-TO-LEFT OVERRIDE, built from an escape (make unicode-scan)


@pytest.fixture
def unit(business_units: dict[str, uuid.UUID]) -> uuid.UUID:
    return kopi_unit(business_units)


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "KOPI_RETAIL")


@pytest.fixture
async def kasir(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kasir", "sales_cs", "KOPI_RETAIL")


@pytest.fixture
async def marketing(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kopi", "marketing_operator", "KOPI_RETAIL")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    """A Sales/CS person of Client Services: kopi.catalog.read in that unit only."""
    return await member(harness, seed_user, business_units, "luar", "sales_cs", "CLIENT_SERVICES")


# ---------------------------------------------------------------------- permissions
async def test_owner_builds_the_catalog_and_the_cashier_and_marketing_read_it(
    owner: Member, kasir: Member, marketing: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    item = await create_item(owner.client, unit, "KOPI", name="  Kopi Arabika ")
    assert {
        key: item[key] for key in ("code", "name", "kind", "base_unit", "min_stock", "status", "version")
    } == {
        "code": "KOPI",
        "name": "Kopi Arabika",
        "kind": "BAHAN",
        "base_unit": "GRAM",
        "min_stock": "0.000",
        "status": "ACTIVE",
        "version": 1,
    }
    assert await balance(admin_db, item["id"]) == (0, 0)
    product = await create_product(owner.client, unit, "KOPI_SUSU")
    channel = await create_channel(owner.client, unit, "LANGSUNG")
    assert channel["fee_percent"] == "0.00"
    assert channel["fee_version"] == 1
    assert await client_events(admin_db, "kopi_item", item["id"], "kopi.item.created") == [
        ("kopi.item.created", owner.user.id, {"code": "KOPI"})
    ]

    for reader in (kasir, marketing):
        for path, record in ((ITEMS, item), (PRODUCTS, product), (CHANNELS, channel)):
            listed = await reader.client.get(path, params={"business_unit_id": str(unit)})
            assert listed.status_code == 200, listed.text
            assert [row["id"] for row in listed.json()["items"]] == [record["id"]]

    refused = await kasir.client.post(ITEMS, json=item_body(unit, "GULA"))
    assert error_of(refused) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, kasir.user.id) == (
        "permission_denied",
        "kopi.item.create",
        "kopi.catalog.manage",
    )
    patched = await kasir.client.patch(f"{ITEMS}/{item['id']}", json={"expected_version": 1, "name": "x"})
    assert error_of(patched) == (403, "PERMISSION_DENIED")


async def test_other_units_see_nothing_and_cannot_hold_kopi_data(
    owner: Member, outsider: Member, unit: uuid.UUID, business_units: dict[str, uuid.UUID]
) -> None:
    item = await create_item(owner.client, unit, "KOPI")
    patched = await outsider.client.patch(f"{ITEMS}/{item['id']}", json={"expected_version": 1, "name": "x"})
    assert error_of(patched) == (404, "NOT_FOUND")
    listed = await outsider.client.get(ITEMS, params={"business_unit_id": str(unit)})
    assert error_of(listed) == (403, "SCOPE_DENIED")
    own_unit = await outsider.client.get(ITEMS)
    assert own_unit.status_code == 200
    assert own_unit.json()["items"] == []

    elsewhere = business_units["CLIENT_SERVICES"]
    for path, body in (
        (ITEMS, item_body(elsewhere, "GULA")),
        (PRODUCTS, {"business_unit_id": str(elsewhere), "code": "TEH", "name": "Teh", "kind": "RACIK"}),
        (CHANNELS, {"business_unit_id": str(elsewhere), "code": "TOKO", "name": "Toko", "kind": "LANGSUNG"}),
        (SUPPLIERS, {"business_unit_id": str(elsewhere), "name": "Pemasok"}),
        (DISCOUNT_POLICY, {"business_unit_id": str(elsewhere), "max_manual_percent": 15}),
    ):
        assert error_of(await owner.client.post(path, json=body)) == (409, "NOT_A_KOPI_UNIT"), path
    settings = await owner.client.put(
        SETTINGS, json={"business_unit_id": str(elsewhere), "day_cutoff_hour": 5}
    )
    assert error_of(settings) == (409, "NOT_A_KOPI_UNIT")


# ---------------------------------------------------------------------- items
async def test_item_codes_are_refused_not_rewritten_and_unique_per_unit(
    owner: Member, unit: uuid.UUID
) -> None:
    await create_item(owner.client, unit, "KOPI")
    assert error_of(await owner.client.post(ITEMS, json=item_body(unit, "KOPI"))) == (409, "CODE_TAKEN")
    assert field_errors(await owner.client.post(ITEMS, json=item_body(unit, "kopi susu"))) == [
        ("code", "invalid_code")
    ]
    reserved = await owner.client.post(ITEMS, json=item_body(unit, "PJ_X"))
    assert error_of(reserved) == (400, "CODE_RESERVED")
    finished = await owner.client.post(
        ITEMS, json=item_body(unit, "BOTOL", kind="PRODUK_JADI", base_unit="PCS")
    )
    assert error_of(finished) == (400, "VALIDATION_FAILED")
    bidi = await owner.client.post(ITEMS, json=item_body(unit, "GULA", name=f"Gula {BIDI}Aren"))
    assert field_errors(bidi) == [("name", "bidi_control_characters")]
    half = await owner.client.post(ITEMS, json=item_body(unit, "SUSU", purchase_unit_name="liter"))
    assert field_errors(half) == [("purchase_factor", "required_with_purchase_unit")]


async def test_an_item_keeps_its_code_and_cannot_be_archived_while_an_active_recipe_uses_it(
    owner: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    item = await create_item(owner.client, unit, "SUSU_SAPI", base_unit="ML")
    changed = await owner.client.patch(
        f"{ITEMS}/{item['id']}",
        json={
            "expected_version": 1,
            "purchase_unit_name": "liter",
            "purchase_factor": "1000",
            "min_stock": "2000",
        },
    )
    assert changed.status_code == 200, changed.text
    assert {
        key: changed.json()[key] for key in ("purchase_unit_name", "purchase_factor", "min_stock", "version")
    } == {
        "purchase_unit_name": "liter",
        "purchase_factor": "1000.000",
        "min_stock": "2000.000",
        "version": 2,
    }
    stale_version = await owner.client.patch(
        f"{ITEMS}/{item['id']}", json={"expected_version": 1, "name": "x"}
    )
    assert error_of(stale_version) == (409, "VERSION_CONFLICT")
    not_editable = await owner.client.patch(
        f"{ITEMS}/{item['id']}", json={"expected_version": 2, "code": "SUSU"}
    )
    assert error_of(not_editable) == (400, "VALIDATION_FAILED")

    product = await create_product(owner.client, unit, "KOPI_SUSU")
    recipe_id = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.kopi_recipes (id, business_unit_id, purpose, product_id, version_number, status, "
        "created_by, created_at, activated_by, activated_at, updated_at) "
        "VALUES ($1, $2, 'PENJUALAN', $3, 1, 'DRAFT', $4, now(), NULL, NULL, now())",
        recipe_id,
        unit,
        uuid.UUID(product["id"]),
        owner.user.id,
    )
    await admin_db.execute(
        "INSERT INTO app.kopi_recipe_lines (id, business_unit_id, recipe_id, item_id, quantity, position) "
        "VALUES ($1, $2, $3, $4, 150, 1)",
        uuid.uuid4(),
        unit,
        recipe_id,
        uuid.UUID(item["id"]),
    )
    await admin_db.execute(
        "UPDATE app.kopi_recipes SET status = 'ACTIVE', activated_by = $2, activated_at = now() "
        "WHERE id = $1",
        recipe_id,
        owner.user.id,
    )
    archived = await owner.client.patch(
        f"{ITEMS}/{item['id']}", json={"expected_version": 2, "status": "ARCHIVED"}
    )
    assert error_of(archived) == (409, "ITEM_IN_USE")
    unused = await create_item(owner.client, unit, "GULA")
    gone = await owner.client.patch(
        f"{ITEMS}/{unused['id']}", json={"expected_version": 1, "status": "ARCHIVED"}
    )
    assert gone.status_code == 200
    assert gone.json()["status"] == "ARCHIVED"
    active = await owner.client.get(ITEMS, params={"business_unit_id": str(unit), "status": "ACTIVE"})
    assert [row["code"] for row in active.json()["items"]] == ["SUSU_SAPI"]


# ---------------------------------------------------------------------- products
async def test_a_stok_product_makes_its_finished_goods_item(
    owner: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    product = await create_product(owner.client, unit, "KOPI_BOTOL_1L", kind="STOK", name="Kopi Botol 1 L")
    assert product["stock_item_id"] is not None
    items = (await owner.client.get(ITEMS, params={"business_unit_id": str(unit)})).json()["items"]
    finished = next(row for row in items if row["id"] == product["stock_item_id"])
    assert {key: finished[key] for key in ("code", "kind", "base_unit", "name")} == {
        "code": "PJ_KOPI_BOTOL_1L",
        "kind": "PRODUK_JADI",
        "base_unit": "PCS",
        "name": "Kopi Botol 1 L",
    }
    assert await balance(admin_db, finished["id"]) == (0, 0)
    racik = await create_product(owner.client, unit, "ES_KOPI")
    assert racik["stock_item_id"] is None
    too_long = await owner.client.post(
        PRODUCTS, json={"business_unit_id": str(unit), "code": "P" * 28, "name": "Panjang", "kind": "STOK"}
    )
    assert field_errors(too_long) == [("code", "invalid_code")]
    duplicate = await owner.client.post(
        PRODUCTS, json={"business_unit_id": str(unit), "code": "ES_KOPI", "name": "Lagi", "kind": "RACIK"}
    )
    assert error_of(duplicate) == (409, "CODE_TAKEN")
    moved = await owner.client.patch(
        f"{PRODUCTS}/{racik['id']}", json={"expected_version": 1, "position": 5, "status": "ARCHIVED"}
    )
    assert moved.status_code == 200, moved.text
    assert (moved.json()["position"], moved.json()["status"], moved.json()["version"]) == (5, "ARCHIVED", 2)


# ---------------------------------------------------------------------- suppliers
async def test_suppliers_are_kept_with_a_note(owner: Member, kasir: Member, unit: uuid.UUID) -> None:
    created = await owner.client.post(
        SUPPLIERS,
        json={"business_unit_id": str(unit), "name": "Toko Susu Segar", "note": "Antar pagi\nSenin"},
    )
    assert created.status_code == 201, created.text
    supplier = created.json()
    assert (supplier["name"], supplier["note"], supplier["status"]) == (
        "Toko Susu Segar",
        "Antar pagi\nSenin",
        "ACTIVE",
    )
    changed = await owner.client.patch(
        f"{SUPPLIERS}/{supplier['id']}", json={"expected_version": 1, "note": None, "status": "ARCHIVED"}
    )
    assert (changed.json()["note"], changed.json()["status"]) == (None, "ARCHIVED")
    listed = await kasir.client.get(SUPPLIERS, params={"business_unit_id": str(unit)})
    assert [row["id"] for row in listed.json()["items"]] == [supplier["id"]]


# ---------------------------------------------------------------------- channels and fees
async def test_fees_are_versions_and_a_direct_channel_takes_none(
    owner: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    langsung = await create_channel(owner.client, unit, "LANGSUNG")
    refused = await owner.client.post(f"{CHANNELS}/{langsung['id']}/fees", json={"fee_percent": "5"})
    assert error_of(refused) == (400, "FEE_NOT_ALLOWED")
    zero = await owner.client.post(f"{CHANNELS}/{langsung['id']}/fees", json={"fee_percent": "0"})
    assert zero.status_code == 201

    marketplace = await create_channel(
        owner.client, unit, "PESAN_ANTAR", kind="MARKETPLACE", fee_percent="20"
    )
    assert (marketplace["fee_percent"], marketplace["fee_version"]) == ("20.00", 2)
    second = await owner.client.post(f"{CHANNELS}/{marketplace['id']}/fees", json={"fee_percent": "22.5"})
    assert second.status_code == 201, second.text
    assert (second.json()["version_number"], second.json()["fee_percent"]) == (3, "22.50")
    rows = await admin_db.fetch(
        "SELECT version_number, fee_percent FROM app.kopi_channel_fees WHERE channel_id = $1 ORDER BY 1",
        uuid.UUID(marketplace["id"]),
    )
    assert [(row["version_number"], str(row["fee_percent"])) for row in rows] == [
        (1, "0.00"),
        (2, "20.00"),
        (3, "22.50"),
    ]
    assert (await get_channel(owner.client, unit, marketplace["id"]))["fee_percent"] == "22.50"
    too_high = await owner.client.post(f"{CHANNELS}/{marketplace['id']}/fees", json={"fee_percent": "51"})
    assert field_errors(too_high) == [("fee_percent", "out_of_range")]
    assert await client_events(admin_db, "kopi_channel", marketplace["id"], "kopi.channel_fee.published") == [
        ("kopi.channel_fee.published", owner.user.id, {"version_number": 2, "fee_percent": "20.00"}),
        ("kopi.channel_fee.published", owner.user.id, {"version_number": 3, "fee_percent": "22.50"}),
    ]


# ---------------------------------------------------------------------- promos
async def test_promos_need_a_step_up_do_not_overlap_and_end_once(
    owner: Member, harness: Harness, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    channel = await create_channel(owner.client, unit, "PESAN_ANTAR", kind="MARKETPLACE", fee_percent="20")
    async with unit_session(harness, owner) as session:
        today = await current_business_date(session, unit, harness.services.clock)
    path = f"{CHANNELS}/{channel['id']}/promos"
    body = {"promo_percent": 30, "starts_on": str(today), "ends_on": str(today + timedelta(days=7))}

    tired = await stale(harness, owner)
    assert error_of(await tired.post(path, json=body)) == (401, "STEP_UP_REQUIRED")

    published = await owner.client.post(path, json=body)
    assert published.status_code == 201, published.text
    promo = published.json()
    assert (promo["promo_percent"], promo["status"], promo["starts_on"]) == (30, "ACTIVE", str(today))

    overlap = {
        "promo_percent": 10,
        "starts_on": str(today + timedelta(days=7)),
        "ends_on": str(today + timedelta(days=9)),
    }
    assert error_of(await owner.client.post(path, json=overlap)) == (409, "PROMO_OVERLAP")
    after = {
        "promo_percent": 10,
        "starts_on": str(today + timedelta(days=8)),
        "ends_on": str(today + timedelta(days=9)),
    }
    assert (await owner.client.post(path, json=after)).status_code == 201
    past = {"promo_percent": 10, "starts_on": str(today - timedelta(days=1)), "ends_on": str(today)}
    assert field_errors(await owner.client.post(path, json=past)) == [("starts_on", "before_business_date")]
    long = {
        "promo_percent": 10,
        "starts_on": str(today + timedelta(days=20)),
        "ends_on": str(today + timedelta(days=113)),
    }
    assert field_errors(await owner.client.post(path, json=long)) == [("ends_on", "period_too_long")]

    async with unit_session(harness, owner) as session:
        found = await active_promo(session, uuid.UUID(channel["id"]), today)
        assert found is not None
        assert found.id == uuid.UUID(promo["id"])

    assert error_of(await tired.post(f"{PROMOS}/{promo['id']}/end")) == (401, "STEP_UP_REQUIRED")
    ended = await owner.client.post(f"{PROMOS}/{promo['id']}/end")
    assert ended.status_code == 200, ended.text
    assert ended.json()["status"] == "ENDED"
    again = await owner.client.post(f"{PROMOS}/{promo['id']}/end")
    assert again.json()["status"] == "ENDED"
    assert [
        action
        for action, _, _ in await client_events(
            admin_db,
            "kopi_channel_promo",
            promo["id"],
            "kopi.channel_promo.published",
            "kopi.channel_promo.ended",
        )
    ] == ["kopi.channel_promo.published", "kopi.channel_promo.ended"]
    async with unit_session(harness, owner) as session:
        assert await active_promo(session, uuid.UUID(channel["id"]), today) is None
    listed = await owner.client.get(path)
    assert [row["status"] for row in listed.json()["items"]] == ["ACTIVE", "ENDED"]


# ---------------------------------------------------------------------- discount policy and settings
async def test_the_discount_policy_defaults_to_ten_and_is_versioned(
    owner: Member, kasir: Member, harness: Harness, unit: uuid.UUID
) -> None:
    default = await kasir.client.get(DISCOUNT_POLICY, params={"business_unit_id": str(unit)})
    assert default.status_code == 200, default.text
    assert (default.json()["max_manual_percent"], default.json()["version_number"]) == (10, None)
    async with unit_session(harness, owner) as session:
        assert await current_policy(session, unit) == 10
    published = await owner.client.post(
        DISCOUNT_POLICY, json={"business_unit_id": str(unit), "max_manual_percent": 15}
    )
    assert published.status_code == 201, published.text
    assert (published.json()["max_manual_percent"], published.json()["version_number"]) == (15, 1)
    async with unit_session(harness, owner) as session:
        assert await current_policy(session, unit) == 15
    too_high = await owner.client.post(
        DISCOUNT_POLICY, json={"business_unit_id": str(unit), "max_manual_percent": 101}
    )
    assert error_of(too_high) == (400, "VALIDATION_FAILED")
    assert error_of(
        await kasir.client.post(
            DISCOUNT_POLICY, json={"business_unit_id": str(unit), "max_manual_percent": 50}
        )
    ) == (403, "PERMISSION_DENIED")


async def _cutoff(who: Member, unit: uuid.UUID, hour: int) -> httpx.Response:
    return await who.client.put(SETTINGS, json={"business_unit_id": str(unit), "day_cutoff_hour": hour})


async def test_the_day_does_not_turn_twice_or_back_in_one_night(
    harness: Harness, owner: Member, unit: uuid.UUID
) -> None:
    """At two in the morning the hour decides which day it is. A change that moved the running day would put
    orders into a day that may be closed already, so it waits until the morning."""
    now = datetime.now(UTC)
    noon = datetime.combine(business_date(now, 4), time(12), JAKARTA)
    harness.clock.offset = noon - now
    assert (await _cutoff(owner, unit, 5)).status_code == 200
    assert (await _cutoff(owner, unit, 4)).status_code == 200
    harness.clock.offset = noon + timedelta(hours=14) - now  # two in the morning
    await login(harness, owner.client, owner.user)
    for hour in (0, 1, 2):
        assert error_of(await _cutoff(owner, unit, hour)) == (409, "DAY_IS_TURNING"), hour
    moved = await _cutoff(owner, unit, 3)
    assert (moved.status_code, moved.json()["business_date"]) == (200, noon.date().isoformat())
    assert (await _cutoff(owner, unit, 3)).status_code == 200  # nothing changes


async def test_settings_change_the_business_day_and_are_audited(
    owner: Member, kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection, midday: None
) -> None:
    read = await kasir.client.get(SETTINGS, params={"business_unit_id": str(unit)})
    assert read.status_code == 200, read.text
    assert read.json()["day_cutoff_hour"] == 4
    date.fromisoformat(read.json()["business_date"])

    refused = await owner.client.put(SETTINGS, json={"business_unit_id": str(unit), "day_cutoff_hour": 7})
    assert error_of(refused) == (400, "VALIDATION_FAILED")
    changed = await owner.client.put(SETTINGS, json={"business_unit_id": str(unit), "day_cutoff_hour": 5})
    assert changed.status_code == 200, changed.text
    assert changed.json()["day_cutoff_hour"] == 5
    again = await owner.client.put(SETTINGS, json={"business_unit_id": str(unit), "day_cutoff_hour": 2})
    assert again.json()["day_cutoff_hour"] == 2
    events = await client_events(admin_db, "kopi_settings", unit, "kopi.settings.changed")
    assert events[-2:] == [
        ("kopi.settings.changed", owner.user.id, {"day_cutoff_hour": {"old": "4", "new": "5"}}),
        ("kopi.settings.changed", owner.user.id, {"day_cutoff_hour": {"old": "5", "new": "2"}}),
    ]
    assert error_of(
        await kasir.client.put(SETTINGS, json={"business_unit_id": str(unit), "day_cutoff_hour": 3})
    ) == (403, "PERMISSION_DENIED")


# ---------------------------------------------------------------------- prices
async def test_prices_are_versions_resolved_per_channel(
    owner: Member, kasir: Member, harness: Harness, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    product = await create_product(owner.client, unit, "KOPI_SUSU")
    langsung = await create_channel(owner.client, unit, "LANGSUNG")
    pesan_antar = await create_channel(
        owner.client, unit, "PESAN_ANTAR", kind="MARKETPLACE", fee_percent="20"
    )

    unpriced = await create_product(owner.client, unit, "TEH_TARIK", name="Teh Tarik")
    first = await publish_price(owner.client, product["id"], "22000")
    second = await publish_price(
        owner.client, product["id"], "25000", channel_prices={pesan_antar["id"]: "30000"}
    )
    assert (first["version_number"], second["version_number"]) == (1, 2)
    assert second["channel_prices"] == [{"channel_id": pesan_antar["id"], "price": "30000"}]

    async with unit_session(harness, owner) as session:
        both = [uuid.UUID(product["id"]), uuid.UUID(unpriced["id"])]
        at_counter = await prices_on_channel(session, both, uuid.UUID(langsung["id"]))
        delivered = await prices_on_channel(session, both, uuid.UUID(pesan_antar["id"]))
    assert set(at_counter) == set(delivered) == {uuid.UUID(product["id"])}  # never priced: left out
    direct, delivery = at_counter[uuid.UUID(product["id"])], delivered[uuid.UUID(product["id"])]
    assert (direct.price_id, direct.unit_price) == (uuid.UUID(second["id"]), 25000)
    assert (delivery.price_id, delivery.unit_price) == (uuid.UUID(second["id"]), 30000)
    stored = await admin_db.fetchrow(
        "SELECT base_price FROM app.kopi_product_prices WHERE id = $1", uuid.UUID(first["id"])
    )
    assert stored is not None
    assert stored["base_price"] == 22000

    listed = await kasir.client.get(f"{PRODUCTS}/{product['id']}/prices")
    assert [row["version_number"] for row in listed.json()["items"]] == [2, 1]

    unknown = await owner.client.post(
        f"{PRODUCTS}/{product['id']}/prices",
        json={"base_price": "25000", "option_add_ons": [{"option_code": "OAT", "add_on": "5000"}]},
    )
    assert error_of(unknown) == (400, "UNKNOWN_OPTION_CODE")
    zero = await owner.client.post(f"{PRODUCTS}/{product['id']}/prices", json={"base_price": "0"})
    assert field_errors(zero) == [("base_price", "out_of_range")]
    fraction = await owner.client.post(f"{PRODUCTS}/{product['id']}/prices", json={"base_price": "25000.5"})
    assert error_of(fraction) == (400, "VALIDATION_FAILED")
    archived = await owner.client.patch(
        f"{CHANNELS}/{langsung['id']}", json={"expected_version": 1, "status": "ARCHIVED"}
    )
    assert archived.status_code == 200, archived.text
    inactive = await owner.client.post(
        f"{PRODUCTS}/{product['id']}/prices",
        json={"base_price": "25000", "channel_prices": [{"channel_id": langsung["id"], "price": "26000"}]},
    )
    assert field_errors(inactive) == [("channel_prices[0].channel_id", "channel_not_active")]
    assert error_of(
        await kasir.client.post(f"{PRODUCTS}/{product['id']}/prices", json={"base_price": "1"})
    ) == (403, "PERMISSION_DENIED")
    assert await client_events(admin_db, "kopi_product", product["id"], "kopi.price.published") == [
        ("kopi.price.published", owner.user.id, {"version_number": 1, "base_price": "22000"}),
        ("kopi.price.published", owner.user.id, {"version_number": 2, "base_price": "25000"}),
    ]
