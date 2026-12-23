"""Database-level defences of the Phase 5 Kopi tables (docs/phase-5/DESIGN.md section 8), proven as the real
roles: ``kbt_test_app`` (API), ``kbt_test_media`` and ``kbt_test_agent_worker``.

* Every Kopi table has row-level security by business unit, and composite foreign keys keep a row's references
  inside its unit (a recipe never names an item of another unit).
* Money is whole rupiah in IDR; quantities are never zero on a movement; fees and promos stay in bounds.
* Stock movements, goods received, waste, production batches and published versions are appended and never
  changed or deleted, by any role; a stock balance is never removed; an active recipe's content never changes;
  a cash entry keeps its amount and is reversed once; a stock count is decided once.
* The API inserts only the rows its commands start with; the media and agent workers read no Kopi table.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import pytest

from tests.conftest import TestDatabase

HASH = "c" * 64
ACTIVATE = (
    "UPDATE app.kopi_recipes SET status = 'ACTIVE', activated_by = $2, activated_at = now() WHERE id = $1"
)
DAY = date(2026, 12, 23)
KOPI_TABLES = (
    "kopi_settings",
    "kopi_items",
    "kopi_stock_balances",
    "kopi_products",
    "kopi_suppliers",
    "kopi_channels",
    "kopi_channel_fees",
    "kopi_channel_promos",
    "kopi_discount_policies",
    "kopi_product_prices",
    "kopi_product_channel_prices",
    "kopi_option_prices",
    "kopi_recipes",
    "kopi_recipe_lines",
    "kopi_option_groups",
    "kopi_options",
    "kopi_option_recipe_lines",
    "kopi_stock_movements",
    "kopi_purchase_receipts",
    "kopi_purchase_receipt_lines",
    "kopi_waste_entries",
    "kopi_production_batches",
    "kopi_stock_counts",
    "kopi_stock_count_lines",
    "kopi_cash_movements",
)
Denied = asyncpg.exceptions.InsufficientPrivilegeError
CheckFailed = asyncpg.exceptions.CheckViolationError
ForeignKeyFailed = asyncpg.exceptions.ForeignKeyViolationError
Duplicate = asyncpg.exceptions.UniqueViolationError


async def _connect(url: str) -> asyncpg.Connection:
    conn = await asyncpg.connect(url)
    for json_type in ("json", "jsonb"):
        await conn.set_type_codec(json_type, encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
    return conn


@pytest.fixture
async def app_db(test_database: TestDatabase) -> AsyncIterator[asyncpg.Connection]:
    conn = await _connect(test_database.app_url)
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
async def agent_db(test_database: TestDatabase) -> AsyncIterator[asyncpg.Connection]:
    conn = await _connect(test_database.agent_worker_url)
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
async def media_db(test_database: TestDatabase) -> AsyncIterator[asyncpg.Connection]:
    conn = await _connect(test_database.media_url)
    try:
        yield conn
    finally:
        await conn.close()


async def _in_unit(conn: asyncpg.Connection, *units: uuid.UUID) -> None:
    """Row-level security context of the current transaction (as ``RlsContext`` sets it)."""
    await conn.execute(
        "SELECT set_config('app.business_unit_ids', $1, true)", "{" + ",".join(str(u) for u in units) + "}"
    )


def _value(value: Any) -> Any:
    """``"now"`` stands for the current time."""
    return datetime.now(UTC) if value == "now" else value


async def _insert(conn: asyncpg.Connection, table: str, row: dict[str, Any]) -> None:
    columns = ", ".join(row)
    params = ", ".join(f"${i}" for i in range(1, len(row) + 1))
    await conn.execute(
        f"INSERT INTO app.{table} ({columns}) VALUES ({params})", *[_value(v) for v in row.values()]
    )


async def _user(admin_db: asyncpg.Connection, name: str) -> uuid.UUID:
    user_id = uuid.uuid4()
    await admin_db.execute(
        "INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject, "
        "created_at, updated_at) VALUES ($1, $2, $3, 'ACTIVE', 'https://idp', $4, now(), now())",
        user_id,
        f"{name}-{user_id}@kbt.test",
        name.title(),
        f"sub-{name}-{user_id}",
    )
    return user_id


def _item(unit: uuid.UUID, user: uuid.UUID, code: str, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "code": code,
        "name": code.title(),
        "kind": "BAHAN",
        "base_unit": "GRAM",
        "status": "ACTIVE",
        "created_by": user,
        "created_at": "now",
        "updated_at": "now",
        **fields,
    }


def _movement(
    unit: uuid.UUID, user: uuid.UUID, item: uuid.UUID, source: uuid.UUID, **fields: Any
) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "item_id": item,
        "business_date": DAY,
        "kind": "PENERIMAAN",
        "quantity": Decimal("1000"),
        "unit_cost": Decimal("0.25"),
        "value": Decimal("250"),
        "on_hand_after": Decimal("1000"),
        "avg_after": Decimal("0.25"),
        "source_type": "RECEIPT",
        "source_id": source,
        "recorded_by": user,
        "created_at": "now",
        **fields,
    }


def _recipe(unit: uuid.UUID, user: uuid.UUID, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "purpose": "PENJUALAN",
        "version_number": 1,
        "status": "DRAFT",
        "created_by": user,
        "created_at": "now",
        "updated_at": "now",
        **fields,
    }


def _cash(unit: uuid.UUID, user: uuid.UUID, **fields: Any) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "business_unit_id": unit,
        "business_date": DAY,
        "kind": "MODAL_AWAL",
        "amount": Decimal("200000"),
        "reason": "Modal awal",
        "status": "TERCATAT",
        "recorded_by": user,
        "recorded_at": "now",
        "idempotency_key": f"cash-{uuid.uuid4()}",
        "request_fingerprint": HASH,
        "updated_at": "now",
        **fields,
    }


async def _seed_unit(admin: asyncpg.Connection, unit: uuid.UUID, user: uuid.UUID) -> dict[str, uuid.UUID]:
    """One row in every Kopi table of ``unit`` (an active sales recipe, a draft production recipe)."""
    ids: dict[str, uuid.UUID] = {"unit": unit}
    await _insert(admin, "kopi_settings", {"business_unit_id": unit, "updated_by": user, "updated_at": "now"})
    kopi = _item(unit, user, "KOPI")
    finished = _item(unit, user, "PJ_KOPI_BOTOL", kind="PRODUK_JADI", base_unit="PCS")
    for name, row in (("item", kopi), ("finished", finished)):
        await _insert(admin, "kopi_items", row)
        await _insert(
            admin,
            "kopi_stock_balances",
            {"item_id": row["id"], "business_unit_id": unit, "updated_at": "now"},
        )
        ids[name] = row["id"]
    for name, code, kind, stock_item in (
        ("racik", "KOPI_SUSU", "RACIK", None),
        ("stok", "KOPI_BOTOL", "STOK", finished["id"]),
    ):
        ids[name] = uuid.uuid4()
        await _insert(
            admin,
            "kopi_products",
            {
                "id": ids[name],
                "business_unit_id": unit,
                "code": code,
                "name": code.title(),
                "kind": kind,
                "stock_item_id": stock_item,
                "status": "ACTIVE",
                "created_by": user,
                "created_at": "now",
                "updated_at": "now",
            },
        )
    ids["supplier"], ids["channel"] = uuid.uuid4(), uuid.uuid4()
    base = {
        "business_unit_id": unit,
        "status": "ACTIVE",
        "created_by": user,
        "created_at": "now",
        "updated_at": "now",
    }
    await _insert(admin, "kopi_suppliers", {"id": ids["supplier"], "name": "Pemasok", **base})
    await _insert(
        admin,
        "kopi_channels",
        {"id": ids["channel"], "code": "LANGSUNG", "name": "Langsung", "kind": "LANGSUNG", **base},
    )
    ids["fee"], ids["promo"], ids["policy"], ids["price"] = (uuid.uuid4() for _ in range(4))
    await _insert(
        admin,
        "kopi_channel_fees",
        {
            "id": ids["fee"],
            "business_unit_id": unit,
            "channel_id": ids["channel"],
            "version_number": 1,
            "fee_percent": Decimal("0"),
            "created_by": user,
            "created_at": "now",
        },
    )
    await _insert(
        admin,
        "kopi_channel_promos",
        {
            "id": ids["promo"],
            "business_unit_id": unit,
            "channel_id": ids["channel"],
            "promo_percent": 30,
            "starts_on": DAY,
            "ends_on": DAY + timedelta(days=7),
            "status": "ACTIVE",
            "created_by": user,
            "created_at": "now",
            "step_up_at": "now",
        },
    )
    await _insert(
        admin,
        "kopi_discount_policies",
        {
            "id": ids["policy"],
            "business_unit_id": unit,
            "version_number": 1,
            "max_manual_percent": 10,
            "created_by": user,
            "created_at": "now",
        },
    )
    await _insert(
        admin,
        "kopi_product_prices",
        {
            "id": ids["price"],
            "business_unit_id": unit,
            "product_id": ids["racik"],
            "version_number": 1,
            "base_price": Decimal("22000"),
            "created_by": user,
            "created_at": "now",
        },
    )
    ids["channel_price"], ids["option_price"] = uuid.uuid4(), uuid.uuid4()
    await _insert(
        admin,
        "kopi_product_channel_prices",
        {
            "id": ids["channel_price"],
            "business_unit_id": unit,
            "price_id": ids["price"],
            "channel_id": ids["channel"],
            "price": Decimal("23000"),
        },
    )
    await _insert(
        admin,
        "kopi_option_prices",
        {
            "id": ids["option_price"],
            "business_unit_id": unit,
            "price_id": ids["price"],
            "option_code": "BESAR",
            "add_on": Decimal("5000"),
        },
    )
    # The sales recipe gets its content as a draft, then is activated; the production recipe stays a draft.
    sales = _recipe(unit, user, product_id=ids["racik"])
    production = _recipe(
        unit, user, purpose="PRODUKSI", output_item_id=finished["id"], standard_yield=Decimal("10")
    )
    await _insert(admin, "kopi_recipes", sales)
    await _insert(admin, "kopi_recipes", production)
    ids["recipe"], ids["production_recipe"] = sales["id"], production["id"]
    ids["line"], ids["draft_line"], ids["group"], ids["option"], ids["option_line"] = (
        uuid.uuid4() for _ in range(5)
    )
    for line_id, recipe_id, quantity in (
        (ids["line"], sales["id"], "18"),
        (ids["draft_line"], production["id"], "100"),
    ):
        await _insert(
            admin,
            "kopi_recipe_lines",
            {
                "id": line_id,
                "business_unit_id": unit,
                "recipe_id": recipe_id,
                "item_id": kopi["id"],
                "quantity": Decimal(quantity),
                "position": 1,
            },
        )
    await _insert(
        admin,
        "kopi_option_groups",
        {
            "id": ids["group"],
            "business_unit_id": unit,
            "recipe_id": sales["id"],
            "code": "UKURAN",
            "name": "Ukuran",
            "rule": "PILIH_SATU",
            "max_select": 1,
            "position": 1,
        },
    )
    await _insert(
        admin,
        "kopi_options",
        {
            "id": ids["option"],
            "business_unit_id": unit,
            "group_id": ids["group"],
            "recipe_id": sales["id"],
            "code": "BESAR",
            "name": "Besar",
            "is_default": True,
            "position": 1,
        },
    )
    await _insert(
        admin,
        "kopi_option_recipe_lines",
        {
            "id": ids["option_line"],
            "business_unit_id": unit,
            "option_id": ids["option"],
            "recipe_id": sales["id"],
            "item_id": kopi["id"],
            "delta": Decimal("8"),
        },
    )
    await admin.execute(
        ACTIVATE,
        sales["id"],
        user,
    )
    ids["receipt"], ids["receipt_line"] = uuid.uuid4(), uuid.uuid4()
    await _insert(
        admin,
        "kopi_purchase_receipts",
        {
            "id": ids["receipt"],
            "business_unit_id": unit,
            "supplier_id": ids["supplier"],
            "received_on": DAY,
            "business_date": DAY,
            "payment_source": "TRANSFER",
            "total": Decimal("250"),
            "recorded_by": user,
            "recorded_at": "now",
            "idempotency_key": f"receipt-{ids['receipt']}",
            "request_fingerprint": HASH,
        },
    )
    await _insert(
        admin,
        "kopi_purchase_receipt_lines",
        {
            "id": ids["receipt_line"],
            "business_unit_id": unit,
            "receipt_id": ids["receipt"],
            "line_no": 1,
            "item_id": kopi["id"],
            "entered_quantity": Decimal("1000"),
            "entered_in": "BASE",
            "base_quantity": Decimal("1000"),
            "total_cost": Decimal("250"),
            "unit_cost": Decimal("0.25"),
        },
    )
    movement = _movement(unit, user, kopi["id"], ids["receipt"])
    await _insert(admin, "kopi_stock_movements", movement)
    ids["movement"] = movement["id"]
    ids["waste"], ids["batch"], ids["count"], ids["count_line"] = (uuid.uuid4() for _ in range(4))
    await _insert(
        admin,
        "kopi_waste_entries",
        {
            "id": ids["waste"],
            "business_unit_id": unit,
            "item_id": kopi["id"],
            "quantity": Decimal("5"),
            "reason": "Tumpah",
            "value": Decimal("1.25"),
            "business_date": DAY,
            "recorded_by": user,
            "recorded_at": "now",
            "idempotency_key": f"waste-{ids['waste']}",
            "request_fingerprint": HASH,
        },
    )
    await _insert(
        admin,
        "kopi_production_batches",
        {
            "id": ids["batch"],
            "business_unit_id": unit,
            "recipe_id": production["id"],
            "output_item_id": finished["id"],
            "batch_count": Decimal("1"),
            "standard_yield_total": Decimal("10"),
            "actual_yield": Decimal("10"),
            "consumed_value": Decimal("25"),
            "unit_cost": Decimal("2.5"),
            "business_date": DAY,
            "recorded_by": user,
            "recorded_at": "now",
            "idempotency_key": f"batch-{ids['batch']}",
            "request_fingerprint": HASH,
        },
    )
    await _insert(
        admin,
        "kopi_stock_counts",
        {
            "id": ids["count"],
            "business_unit_id": unit,
            "status": "PENDING",
            "counted_at": "now",
            "business_date": DAY,
            "requested_by": user,
            "updated_at": "now",
            "idempotency_key": f"count-{ids['count']}",
            "request_fingerprint": HASH,
        },
    )
    await _insert(
        admin,
        "kopi_stock_count_lines",
        {
            "id": ids["count_line"],
            "business_unit_id": unit,
            "count_id": ids["count"],
            "item_id": kopi["id"],
            "counted_quantity": Decimal("990"),
            "system_quantity_at_count": Decimal("995"),
        },
    )
    cash = _cash(unit, user)
    await _insert(admin, "kopi_cash_movements", cash)
    ids["cash"] = cash["id"]
    return ids


@pytest.fixture
async def seeded(admin_db: asyncpg.Connection, business_units: dict[str, uuid.UUID]) -> dict[str, Any]:
    user = await _user(admin_db, "owner")
    return {
        "user": user,
        "mine": await _seed_unit(admin_db, business_units["KOPI_RETAIL"], user),
        "other": await _seed_unit(admin_db, business_units["CLIENT_SERVICES"], user),
    }


# --- row-level security and unit-bound references


async def test_every_kopi_table_has_row_level_security(admin_db: asyncpg.Connection) -> None:
    rows = await admin_db.fetch(
        "SELECT c.relname, c.relrowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'app' AND c.relname = ANY($1::text[])",
        list(KOPI_TABLES),
    )
    assert {row["relname"]: row["relrowsecurity"] for row in rows} == dict.fromkeys(KOPI_TABLES, True)


async def test_kopi_rows_of_other_units_are_invisible(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, other = seeded["mine"], seeded["other"]
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        for table in KOPI_TABLES:
            units = {r[0] for r in await app_db.fetch(f"SELECT DISTINCT business_unit_id FROM app.{table}")}
            assert units == {mine["unit"]}, table
    async with app_db.transaction():
        await _in_unit(app_db, other["unit"])
        assert await app_db.fetchval("SELECT count(*) FROM app.kopi_items WHERE id = $1", mine["item"]) == 0
        assert (
            await app_db.fetchval(
                "SELECT count(*) FROM app.kopi_stock_movements WHERE id = $1", mine["movement"]
            )
            == 0
        )
    async with app_db.transaction():  # no unit context at all: nothing
        for table in KOPI_TABLES:
            assert await app_db.fetchval(f"SELECT count(*) FROM app.{table}") == 0, table


async def test_api_cannot_write_into_another_unit(app_db: asyncpg.Connection, seeded: dict[str, Any]) -> None:
    async with app_db.transaction():
        await _in_unit(app_db, seeded["mine"]["unit"])
        with pytest.raises(Denied):
            await _insert(app_db, "kopi_items", _item(seeded["other"]["unit"], seeded["user"], "SUSU"))


async def test_a_recipe_never_names_an_item_of_another_unit(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, other = seeded["mine"], seeded["other"]
    with pytest.raises(ForeignKeyFailed):
        await _insert(
            admin_db,
            "kopi_recipe_lines",
            {
                "id": uuid.uuid4(),
                "business_unit_id": mine["unit"],
                "recipe_id": mine["production_recipe"],
                "item_id": other["finished"],
                "quantity": Decimal("1"),
                "position": 2,
            },
        )
    with pytest.raises(ForeignKeyFailed):  # nor does a movement, a price or a channel price
        await _insert(
            admin_db,
            "kopi_stock_movements",
            _movement(mine["unit"], seeded["user"], other["item"], uuid.uuid4()),
        )
    with pytest.raises(ForeignKeyFailed):
        await _insert(
            admin_db,
            "kopi_product_channel_prices",
            {
                "id": uuid.uuid4(),
                "business_unit_id": mine["unit"],
                "price_id": mine["price"],
                "channel_id": other["channel"],
                "price": Decimal("1000"),
            },
        )


# --- values the checks hold


@pytest.mark.parametrize(
    ("table", "column", "value"),
    [
        ("kopi_stock_movements", "quantity", Decimal("0")),
        ("kopi_stock_movements", "quantity", Decimal("-5")),  # a receipt adds stock
        ("kopi_stock_movements", "source_type", "ORDER"),  # a receipt comes from a receipt
        ("kopi_stock_movements", "avg_after", Decimal("-1")),
    ],
)
async def test_a_movement_is_signed_by_its_kind(
    admin_db: asyncpg.Connection, seeded: dict[str, Any], table: str, column: str, value: Any
) -> None:
    mine = seeded["mine"]
    with pytest.raises(CheckFailed):
        await _insert(
            admin_db,
            table,
            _movement(mine["unit"], seeded["user"], mine["item"], uuid.uuid4(), **{column: value}),
        )


@pytest.mark.parametrize(
    ("table", "values"),
    [
        ("kopi_product_prices", {"base_price": Decimal("1500.50")}),
        ("kopi_product_prices", {"base_price": Decimal("0")}),
        ("kopi_product_prices", {"base_price": Decimal("10000001")}),
        ("kopi_channel_fees", {"fee_percent": Decimal("50.01")}),
        ("kopi_discount_policies", {"max_manual_percent": 101}),
    ],
)
async def test_prices_and_percentages_stay_in_bounds(
    admin_db: asyncpg.Connection, seeded: dict[str, Any], table: str, values: dict[str, Any]
) -> None:
    mine = seeded["mine"]
    rows = {
        "kopi_product_prices": {
            "id": uuid.uuid4(),
            "business_unit_id": mine["unit"],
            "product_id": mine["stok"],
            "version_number": 1,
            "base_price": Decimal("85000"),
            "created_by": seeded["user"],
            "created_at": "now",
        },
        "kopi_channel_fees": {
            "id": uuid.uuid4(),
            "business_unit_id": mine["unit"],
            "channel_id": mine["channel"],
            "version_number": 2,
            "fee_percent": Decimal("20"),
            "created_by": seeded["user"],
            "created_at": "now",
        },
        "kopi_discount_policies": {
            "id": uuid.uuid4(),
            "business_unit_id": mine["unit"],
            "version_number": 2,
            "max_manual_percent": 10,
            "created_by": seeded["user"],
            "created_at": "now",
        },
    }
    await _insert(admin_db, table, rows[table])  # the row itself is valid
    with pytest.raises(CheckFailed):
        await _insert(admin_db, table, {**rows[table], "id": uuid.uuid4(), "version_number": 3, **values})


async def test_finished_goods_are_system_items(admin_db: asyncpg.Connection, seeded: dict[str, Any]) -> None:
    unit, user = seeded["mine"]["unit"], seeded["user"]
    with pytest.raises(CheckFailed):  # a PJ_ code is finished goods
        await _insert(admin_db, "kopi_items", _item(unit, user, "PJ_SUSU"))
    with pytest.raises(CheckFailed):  # finished goods are counted in pieces
        await _insert(
            admin_db, "kopi_items", _item(unit, user, "PJ_SUSU", kind="PRODUK_JADI", base_unit="ML")
        )


async def test_a_promo_lasts_at_most_92_days(admin_db: asyncpg.Connection, seeded: dict[str, Any]) -> None:
    mine = seeded["mine"]
    with pytest.raises(CheckFailed):
        await _insert(
            admin_db,
            "kopi_channel_promos",
            {
                "id": uuid.uuid4(),
                "business_unit_id": mine["unit"],
                "channel_id": mine["channel"],
                "promo_percent": 10,
                "starts_on": DAY,
                "ends_on": DAY + timedelta(days=93),
                "status": "ACTIVE",
                "created_by": seeded["user"],
                "created_at": "now",
                "step_up_at": "now",
            },
        )


# --- what never changes


@pytest.mark.parametrize(
    ("table", "column", "key"),
    [
        ("kopi_stock_movements", "quantity", "movement"),
        ("kopi_purchase_receipts", "total", "receipt"),
        ("kopi_purchase_receipt_lines", "total_cost", "receipt_line"),
        ("kopi_waste_entries", "quantity", "waste"),
        ("kopi_production_batches", "actual_yield", "batch"),
        ("kopi_product_prices", "base_price", "price"),
        ("kopi_product_channel_prices", "price", "channel_price"),
        ("kopi_option_prices", "add_on", "option_price"),
        ("kopi_channel_fees", "fee_percent", "fee"),
        ("kopi_discount_policies", "max_manual_percent", "policy"),
    ],
)
async def test_records_and_published_versions_never_change_for_any_role(
    app_db: asyncpg.Connection,
    admin_db: asyncpg.Connection,
    seeded: dict[str, Any],
    table: str,
    column: str,
    key: str,
) -> None:
    mine = seeded["mine"]
    update = f"UPDATE app.{table} SET {column} = {column} + 1 WHERE id = $1"
    delete = f"DELETE FROM app.{table} WHERE id = $1"
    async with app_db.transaction():  # the API has no grant on it
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await app_db.execute(update, mine[key])
    for statement in (update, delete):  # and the guard refuses even a superuser
        with pytest.raises(Denied, match="appended"):
            await admin_db.execute(statement, mine[key])


async def test_a_stock_balance_is_never_removed(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = seeded["mine"]
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):
            await app_db.execute("DELETE FROM app.kopi_stock_balances WHERE item_id = $1", mine["item"])
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await app_db.execute(  # its quantity and average move with the movements
            "UPDATE app.kopi_stock_balances SET on_hand = 1000, avg_cost = 0.25 WHERE item_id = $1",
            mine["item"],
        )
    with pytest.raises(Denied, match="never removed"):
        await admin_db.execute("DELETE FROM app.kopi_stock_balances WHERE item_id = $1", mine["item"])


async def test_an_active_recipe_never_changes(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = seeded["mine"]
    # The API replaces a draft's content (delete and insert); it never updates a line in place.
    deletes = [
        ("DELETE FROM app.kopi_recipe_lines WHERE id = $1", mine["line"]),
        ("DELETE FROM app.kopi_options WHERE id = $1", mine["option"]),
        ("DELETE FROM app.kopi_option_recipe_lines WHERE id = $1", mine["option_line"]),
        ("DELETE FROM app.kopi_option_groups WHERE id = $1", mine["group"]),
    ]
    for statement, row in deletes:
        async with app_db.transaction():
            await _in_unit(app_db, mine["unit"])
            with pytest.raises(Denied, match="draft recipe"):
                await app_db.execute(statement, row)
    for statement, row in [
        *deletes,
        ("UPDATE app.kopi_recipe_lines SET quantity = 20 WHERE id = $1", mine["line"]),
    ]:
        with pytest.raises(Denied, match="draft recipe"):  # nor does a superuser change it
            await admin_db.execute(statement, row)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):  # no grant to update a line
            await app_db.execute("UPDATE app.kopi_recipe_lines SET quantity = 20 WHERE id = $1", mine["line"])
    with pytest.raises(Denied, match="activated recipe"):
        await admin_db.execute("UPDATE app.kopi_recipes SET waste_percent = 5 WHERE id = $1", mine["recipe"])
    async with app_db.transaction():  # a draft's content still changes
        await _in_unit(app_db, mine["unit"])
        await app_db.execute("DELETE FROM app.kopi_recipe_lines WHERE id = $1", mine["draft_line"])


async def test_one_active_recipe_per_product(admin_db: asyncpg.Connection, seeded: dict[str, Any]) -> None:
    mine = seeded["mine"]
    second = _recipe(mine["unit"], seeded["user"], product_id=mine["racik"], version_number=2)
    await _insert(admin_db, "kopi_recipes", second)
    with pytest.raises(Duplicate):
        await admin_db.execute(
            ACTIVATE,
            second["id"],
            seeded["user"],
        )


async def test_recipe_statuses_move_forward_only(app_db: asyncpg.Connection, seeded: dict[str, Any]) -> None:
    mine = seeded["mine"]
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="does not move"):
            await app_db.execute(
                "UPDATE app.kopi_recipes SET status = 'DRAFT', activated_by = NULL, activated_at = NULL "
                "WHERE id = $1",
                mine["recipe"],
            )


async def test_a_cash_entry_keeps_its_amount_and_is_reversed_once(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = seeded["mine"]
    with pytest.raises(Denied, match="keeps its amount"):
        await admin_db.execute("UPDATE app.kopi_cash_movements SET amount = 1 WHERE id = $1", mine["cash"])
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):  # no grant on the amount
            await app_db.execute("UPDATE app.kopi_cash_movements SET amount = 1 WHERE id = $1", mine["cash"])
    reverse = (
        "UPDATE app.kopi_cash_movements SET status = 'DIBALIK', reversed_by = $2, reversed_at = now(), "
        "reverse_reason = 'Salah ketik' WHERE id = $1"
    )
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await app_db.execute(reverse, mine["cash"], seeded["user"])
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="reversed once"):
            await app_db.execute(
                "UPDATE app.kopi_cash_movements SET status = 'TERCATAT', reversed_by = NULL, "
                "reversed_at = NULL, reverse_reason = NULL WHERE id = $1",
                mine["cash"],
            )


async def test_a_stock_count_is_decided_once(
    app_db: asyncpg.Connection, admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    decide = (
        "UPDATE app.kopi_stock_counts SET status = $2, decided_by = $3, decided_at = now(), "
        "step_up_at = now(), decision_business_date = $4, decision_reason = $5 WHERE id = $1"
    )
    recount = "UPDATE app.kopi_stock_count_lines SET counted_quantity = 1 WHERE id = $1"
    with pytest.raises(Denied, match="never changes"):
        await admin_db.execute(recount, mine["count_line"])
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):  # no grant on what was counted
            await app_db.execute(recount, mine["count_line"])
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await app_db.execute(
            "UPDATE app.kopi_stock_count_lines SET difference_at_approval = -5, value_at_approval = -1.25 "
            "WHERE id = $1",
            mine["count_line"],
        )
        await app_db.execute(decide, mine["count"], "APPROVED", user, DAY, None)
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="decided once"):
            await app_db.execute(decide, mine["count"], "REJECTED", user, DAY, "Ulang")
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="pending stock count"):
            await _insert(
                app_db,
                "kopi_stock_count_lines",
                {
                    "id": uuid.uuid4(),
                    "business_unit_id": mine["unit"],
                    "count_id": mine["count"],
                    "item_id": mine["finished"],
                    "counted_quantity": Decimal("1"),
                    "system_quantity_at_count": Decimal("0"),
                },
            )


async def test_a_promo_keeps_its_terms_and_ends_once(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied):  # no grant on its terms
            await app_db.execute(
                "UPDATE app.kopi_channel_promos SET promo_percent = 50 WHERE id = $1", mine["promo"]
            )
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await app_db.execute(
            "UPDATE app.kopi_channel_promos SET status = 'ENDED', ended_by = $2, ended_at = now(), "
            "end_step_up_at = now() WHERE id = $1",
            mine["promo"],
            user,
        )
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        with pytest.raises(Denied, match="ends once"):
            await app_db.execute(
                "UPDATE app.kopi_channel_promos SET status = 'ACTIVE', ended_by = NULL, ended_at = NULL, "
                "end_step_up_at = NULL WHERE id = $1",
                mine["promo"],
            )


async def test_items_products_and_channels_keep_their_code_and_kind(
    admin_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine = seeded["mine"]
    for statement, row in (
        ("UPDATE app.kopi_items SET code = 'KOPI2' WHERE id = $1", mine["item"]),
        ("UPDATE app.kopi_items SET base_unit = 'ML' WHERE id = $1", mine["item"]),
        ("UPDATE app.kopi_products SET kind = 'RACIK', stock_item_id = NULL WHERE id = $1", mine["stok"]),
        ("UPDATE app.kopi_channels SET kind = 'MARKETPLACE' WHERE id = $1", mine["channel"]),
    ):
        with pytest.raises(Denied, match="keeps its code and kind"):
            await admin_db.execute(statement, row)


# --- what each role does


async def test_api_inserts_only_what_a_command_starts_with(
    app_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    mine, user = seeded["mine"], seeded["user"]
    rejected = [
        (
            "kopi_recipes",
            _recipe(
                mine["unit"],
                user,
                product_id=mine["racik"],
                version_number=9,
                status="ACTIVE",
                activated_by=user,
                activated_at="now",
            ),
        ),
        (
            "kopi_cash_movements",
            _cash(
                mine["unit"], user, status="DIBALIK", reversed_by=user, reversed_at="now", reverse_reason="x"
            ),
        ),
        (
            "kopi_stock_counts",
            {
                "id": uuid.uuid4(),
                "business_unit_id": mine["unit"],
                "status": "APPROVED",
                "counted_at": "now",
                "business_date": DAY,
                "requested_by": user,
                "decided_by": user,
                "decided_at": "now",
                "decision_business_date": DAY,
                "step_up_at": "now",
                "updated_at": "now",
                "idempotency_key": f"count-{uuid.uuid4()}",
                "request_fingerprint": HASH,
            },
        ),
    ]
    for table, row in rejected:
        async with app_db.transaction():
            await _in_unit(app_db, mine["unit"])
            with pytest.raises(Denied):
                await _insert(app_db, table, row)
    item = _item(mine["unit"], user, "SUSU", base_unit="ML")
    async with app_db.transaction():  # a new item starts with an empty balance
        await _in_unit(app_db, mine["unit"])
        await _insert(app_db, "kopi_items", item)
        with pytest.raises(Denied):
            await _insert(
                app_db,
                "kopi_stock_balances",
                {
                    "item_id": item["id"],
                    "business_unit_id": mine["unit"],
                    "on_hand": Decimal("5"),
                    "updated_at": "now",
                },
            )
    async with app_db.transaction():
        await _in_unit(app_db, mine["unit"])
        await _insert(app_db, "kopi_items", {**item, "id": uuid.uuid4(), "code": "SUSU_OAT"})
        await _insert(
            app_db, "kopi_recipes", _recipe(mine["unit"], user, product_id=mine["racik"], version_number=8)
        )
        await _insert(
            app_db,
            "kopi_cash_movements",
            _cash(mine["unit"], user, kind="KAS_KELUAR", amount=Decimal("1000")),
        )


async def test_workers_read_no_kopi_table(
    media_db: asyncpg.Connection, agent_db: asyncpg.Connection, seeded: dict[str, Any]
) -> None:
    for conn in (media_db, agent_db):
        for table in KOPI_TABLES:
            async with conn.transaction():
                await _in_unit(conn, seeded["mine"]["unit"])
                with pytest.raises(Denied):
                    await conn.fetch(f"SELECT 1 FROM app.{table} LIMIT 1")
