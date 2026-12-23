"""Helpers for the KOPI BUKA TUTUP tests (docs/phase-5/DESIGN.md, IMPLEMENTATION_PLAN.md Task 3).

``kopi_menu`` builds the Kopi Susu fixture the later tasks extend: its items, the RACIK product, and the
``LANGSUNG`` and ``PESAN_ANTAR`` (marketplace, 20 %) channels. Recipes join it in Task 4.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
from app.domains.kopi.business_day import DEFAULT_CUTOFF_HOUR, business_date

from tests.support.creative import Member

KOPI = "/api/v1/kopi"
SETTINGS = f"{KOPI}/settings"
ITEMS = f"{KOPI}/items"
PRODUCTS = f"{KOPI}/products"
SUPPLIERS = f"{KOPI}/suppliers"
CHANNELS = f"{KOPI}/channels"
PROMOS = f"{KOPI}/channel-promos"
DISCOUNT_POLICY = f"{KOPI}/discount-policy"


def kopi_unit(business_units: dict[str, uuid.UUID]) -> uuid.UUID:
    return business_units["KOPI_RETAIL"]


def item_body(unit: uuid.UUID, code: str, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "business_unit_id": str(unit),
        "code": code,
        "name": code.replace("_", " ").title(),
        "kind": "BAHAN",
        "base_unit": "GRAM",
    }
    body.update(overrides)
    return body


async def create_item(
    http: httpx.AsyncClient, unit: uuid.UUID, code: str, **overrides: Any
) -> dict[str, Any]:
    response = await http.post(ITEMS, json=item_body(unit, code, **overrides))
    assert response.status_code == 201, response.text
    return dict(response.json())


async def create_product(
    http: httpx.AsyncClient, unit: uuid.UUID, code: str, *, kind: str = "RACIK", **overrides: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "business_unit_id": str(unit),
        "code": code,
        "name": code.replace("_", " ").title(),
        "kind": kind,
    }
    body.update(overrides)
    response = await http.post(PRODUCTS, json=body)
    assert response.status_code == 201, response.text
    return dict(response.json())


async def create_channel(
    http: httpx.AsyncClient,
    unit: uuid.UUID,
    code: str,
    *,
    kind: str = "LANGSUNG",
    fee_percent: str | None = None,
) -> dict[str, Any]:
    response = await http.post(
        CHANNELS,
        json={
            "business_unit_id": str(unit),
            "code": code,
            "name": code.replace("_", " ").title(),
            "kind": kind,
        },
    )
    assert response.status_code == 201, response.text
    channel = dict(response.json())
    if fee_percent is not None:
        fee = await http.post(f"{CHANNELS}/{channel['id']}/fees", json={"fee_percent": fee_percent})
        assert fee.status_code == 201, fee.text
        channel = await get_channel(http, unit, channel["id"])
    return channel


async def get_channel(http: httpx.AsyncClient, unit: uuid.UUID, channel_id: str) -> dict[str, Any]:
    listed = await http.get(CHANNELS, params={"business_unit_id": str(unit)})
    assert listed.status_code == 200, listed.text
    return next(dict(channel) for channel in listed.json()["items"] if channel["id"] == channel_id)


async def publish_price(
    http: httpx.AsyncClient,
    product_id: str,
    base_price: str,
    *,
    channel_prices: dict[str, str] | None = None,
    option_add_ons: dict[str, str] | None = None,
) -> dict[str, Any]:
    response = await http.post(
        f"{PRODUCTS}/{product_id}/prices",
        json={
            "base_price": base_price,
            "channel_prices": [
                {"channel_id": channel, "price": price} for channel, price in (channel_prices or {}).items()
            ],
            "option_add_ons": [
                {"option_code": code, "add_on": add_on} for code, add_on in (option_add_ons or {}).items()
            ],
        },
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


async def seed_balance(
    admin_db: asyncpg.Connection, item_id: uuid.UUID | str, on_hand: Decimal | str, avg_cost: Decimal | str
) -> None:
    """Give an item that has no stock yet a balance (tests only): one ``PENERIMAAN`` movement of ``on_hand``
    at ``avg_cost``, recorded by whoever created the item, so the balance and its movements agree and
    ``kopi-verify-stock`` stays clean."""
    item = uuid.UUID(str(item_id))
    quantity, cost = Decimal(on_hand), Decimal(avg_cost)
    assert quantity > 0
    row = await admin_db.fetchrow(
        "SELECT i.business_unit_id, i.created_by, b.on_hand FROM app.kopi_items i "
        "JOIN app.kopi_stock_balances b ON b.item_id = i.id WHERE i.id = $1",
        item,
    )
    assert row is not None
    assert row["on_hand"] == 0, "seed_balance only starts an empty balance"
    now = datetime.now(UTC)
    await admin_db.execute(
        "INSERT INTO app.kopi_stock_movements (id, business_unit_id, item_id, business_date, kind, quantity, "
        "unit_cost, value, on_hand_after, avg_after, source_type, source_id, recorded_by, created_at) "
        "VALUES ($1, $2, $3, $4, 'PENERIMAAN', $5, $6, $7, $5, $6, 'RECEIPT', $8, $9, $10)",
        uuid.uuid4(),
        row["business_unit_id"],
        item,
        business_date(now, DEFAULT_CUTOFF_HOUR),
        quantity,
        cost,
        (quantity * cost).quantize(Decimal("0.0001")),
        uuid.uuid4(),
        row["created_by"],
        now,
    )
    await admin_db.execute(
        "UPDATE app.kopi_stock_balances SET on_hand = $2, avg_cost = $3, updated_at = $4 WHERE item_id = $1",
        item,
        quantity,
        cost,
        now,
    )


async def balance(admin_db: asyncpg.Connection, item_id: uuid.UUID | str) -> tuple[Decimal, Decimal]:
    row = await admin_db.fetchrow(
        "SELECT on_hand, avg_cost FROM app.kopi_stock_balances WHERE item_id = $1", uuid.UUID(str(item_id))
    )
    assert row is not None
    return row["on_hand"], row["avg_cost"]


@dataclass(frozen=True)
class KopiMenu:
    """The Kopi Susu fixture: item ids by code, the product, and the two channels."""

    unit: uuid.UUID
    items: dict[str, str]
    product: dict[str, Any]
    langsung: dict[str, Any]
    pesan_antar: dict[str, Any]


MENU_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("KOPI", "BAHAN", "GRAM"),
    ("SUSU_SAPI", "BAHAN", "ML"),
    ("SUSU_OAT", "BAHAN", "ML"),
    ("SIRUP_AREN", "BAHAN_OLAHAN", "ML"),
    ("GELAS_12OZ", "KEMASAN", "PCS"),
    ("GELAS_16OZ", "KEMASAN", "PCS"),
)


async def kopi_menu(owner: Member, unit: uuid.UUID) -> KopiMenu:
    items = {}
    for code, kind, base_unit in MENU_ITEMS:
        extra: dict[str, Any] = {}
        if code.startswith("SUSU"):
            extra = {"purchase_unit_name": "liter", "purchase_factor": "1000"}
        items[code] = (await create_item(owner.client, unit, code, kind=kind, base_unit=base_unit, **extra))[
            "id"
        ]
    product = await create_product(owner.client, unit, "KOPI_SUSU", name="Kopi Susu Gula Aren")
    langsung = await create_channel(owner.client, unit, "LANGSUNG")
    pesan_antar = await create_channel(
        owner.client, unit, "PESAN_ANTAR", kind="MARKETPLACE", fee_percent="20"
    )
    return KopiMenu(unit=unit, items=items, product=product, langsung=langsung, pesan_antar=pesan_antar)


RECIPES = f"{KOPI}/recipes"


def delta(items: dict[str, str], **changes: str) -> list[dict[str, str]]:
    return [{"item_id": items[code], "delta": value} for code, value in changes.items()]


def option(code: str, items: dict[str, str], *, default: bool = False, **changes: str) -> dict[str, Any]:
    return {
        "code": code,
        "name": code.replace("_", " ").title(),
        "is_default": default,
        "deltas": delta(items, **changes),
    }


def kopi_susu_recipe(items: dict[str, str], *, waste_percent: str = "0") -> dict[str, Any]:
    """Kopi Susu: base {KOPI 18, SUSU_SAPI 150, SIRUP_AREN 20, GELAS_12OZ 1} and four option groups."""
    return {
        "waste_percent": waste_percent,
        "note": "Resep dasar",
        "lines": [
            {"item_id": items["KOPI"], "quantity": "18"},
            {"item_id": items["SUSU_SAPI"], "quantity": "150"},
            {"item_id": items["SIRUP_AREN"], "quantity": "20"},
            {"item_id": items["GELAS_12OZ"], "quantity": "1"},
        ],
        "groups": [
            {
                "code": "UKURAN",
                "name": "Ukuran",
                "rule": "PILIH_SATU",
                "max_select": 1,
                "options": [
                    option("REGULER", items, default=True),
                    option("BESAR", items, KOPI="8", SUSU_SAPI="60", GELAS_12OZ="-1", GELAS_16OZ="1"),
                ],
            },
            {
                "code": "SUHU",
                "name": "Suhu",
                "rule": "PILIH_SATU",
                "max_select": 1,
                "options": [option("PANAS", items, default=True), option("ES", items)],
            },
            {
                "code": "SUSU",
                "name": "Susu",
                "rule": "PILIH_SATU",
                "max_select": 1,
                "options": [
                    option("SAPI", items, default=True),
                    option("OAT", items, SUSU_SAPI="-150", SUSU_OAT="150"),
                ],
            },
            {
                "code": "TAMBAHAN",
                "name": "Tambahan",
                "rule": "TAMBAHAN",
                "max_select": 2,
                "options": [
                    option("EXTRA_SHOT", items, KOPI="18"),
                    option("KURANG_MANIS", items, SIRUP_AREN="-10"),
                ],
            },
        ],
    }


async def create_recipe(http: httpx.AsyncClient, owner_path: str, body: dict[str, Any]) -> dict[str, Any]:
    """``owner_path`` is ``products/{id}`` or ``items/{id}``."""
    response = await http.post(f"{KOPI}/{owner_path}/recipes", json=body)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


async def activate_recipe(http: httpx.AsyncClient, recipe: dict[str, Any]) -> dict[str, Any]:
    response = await http.post(
        f"{RECIPES}/{recipe['id']}/activate", json={"expected_version": recipe["version"]}
    )
    assert response.status_code == 200, response.text
    activated: dict[str, Any] = response.json()
    return activated


async def kopi_menu_with_recipe(owner: Member, unit: uuid.UUID) -> tuple[KopiMenu, dict[str, Any]]:
    """The Kopi Susu fixture with its four-group recipe active."""
    menu = await kopi_menu(owner, unit)
    recipe = await create_recipe(owner.client, f"products/{menu.product['id']}", kopi_susu_recipe(menu.items))
    return menu, await activate_recipe(owner.client, recipe)


# ---------------------------------------------------------------------- inventory (Task 5)
STOCK = f"{KOPI}/stock"
RECEIPTS = f"{KOPI}/receipts"
WASTE = f"{KOPI}/waste"


def key(value: str) -> dict[str, str]:
    return {"Idempotency-Key": value}


def receipt_line(item_id: str, quantity: str, entered_in: str, total_cost: str) -> dict[str, str]:
    return {"item_id": item_id, "quantity": quantity, "entered_in": entered_in, "total_cost": total_cost}


def receipt_body(
    unit: uuid.UUID,
    lines: list[dict[str, str]],
    *,
    received_on: str,
    payment_source: str = "TRANSFER",
    **extra: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "business_unit_id": str(unit),
        "received_on": received_on,
        "payment_source": payment_source,
        "lines": lines,
    }
    body.update(extra)
    return body


async def create_supplier(http: httpx.AsyncClient, unit: uuid.UUID, name: str) -> dict[str, Any]:
    response = await http.post(SUPPLIERS, json={"business_unit_id": str(unit), "name": name})
    assert response.status_code == 201, response.text
    return dict(response.json())


async def business_day(http: httpx.AsyncClient, unit: uuid.UUID) -> str:
    """The unit's current business date (ISO), as the settings endpoint gives it."""
    response = await http.get(SETTINGS, params={"business_unit_id": str(unit)})
    assert response.status_code == 200, response.text
    return str(response.json()["business_date"])


async def movements(admin_db: asyncpg.Connection, item_id: uuid.UUID | str) -> list[Any]:
    """An item's stock movements, oldest first."""
    return list(
        await admin_db.fetch(
            "SELECT * FROM app.kopi_stock_movements WHERE item_id = $1 ORDER BY seq", uuid.UUID(str(item_id))
        )
    )


# ---------------------------------------------------------------------- production and stock counts (Task 6)
PRODUCTION = f"{KOPI}/production-batches"
STOCK_COUNTS = f"{KOPI}/stock-counts"
