"""Fills the load test's database: people and their sessions, the coffee shop's catalogue through the API, a
year of its orders by ``COPY`` (``history.py``), and client and stock records of a reasonable size
(``other_units.py``).

``COPY`` runs as the superuser with triggers and foreign keys off (``session_replication_role``): the guard
triggers refuse rows on a closed day, which is what a year of history is. CHECK constraints still hold.
"""

from __future__ import annotations

import random
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
from app.container import Services
from app.core.csrf import CSRF_HEADER, csrf_token_for
from app.domains.identity.sessions import SESSION_COOKIE

from loadtest import other_units
from loadtest.database import APP_ORIGIN
from loadtest.history import ChannelInfo, History, OptionInfo, ProductInfo, Rows, Shop, Supply

KOPI = "/api/v1/kopi"
CASHIERS, REPORT_READERS, VIEWERS = 10, 5, 10
COPY_DAYS = 15  # days per COPY

COLUMNS: Mapping[str, Sequence[str]] = {
    "kopi_purchase_receipts": [
        "id",
        "business_unit_id",
        "received_on",
        "business_date",
        "payment_source",
        "total",
        "recorded_by",
        "recorded_at",
        "idempotency_key",
        "request_fingerprint",
    ],
    "kopi_purchase_receipt_lines": [
        "id",
        "business_unit_id",
        "receipt_id",
        "line_no",
        "item_id",
        "entered_quantity",
        "entered_in",
        "base_quantity",
        "total_cost",
        "unit_cost",
    ],
    "kopi_stock_movements": [
        "id",
        "business_unit_id",
        "item_id",
        "business_date",
        "kind",
        "quantity",
        "unit_cost",
        "value",
        "on_hand_after",
        "avg_after",
        "source_type",
        "source_id",
        "recorded_by",
        "created_at",
    ],
    "kopi_order_counters": ["business_unit_id", "business_date", "last_value"],
    "kopi_orders": [
        "id",
        "business_unit_id",
        "number",
        "business_date",
        "channel_id",
        "status",
        "discount_kind",
        "subtotal",
        "promo_amount",
        "discount_amount",
        "total",
        "fee_percent",
        "platform_fee",
        "hpp_total",
        "confirm_idempotency_key",
        "confirm_fingerprint",
        "created_by",
        "created_at",
        "confirmed_by",
        "confirmed_at",
        "fulfilled_by",
        "fulfilled_at",
        "updated_at",
        "version",
    ],
    "kopi_order_lines": [
        "id",
        "business_unit_id",
        "order_id",
        "line_no",
        "product_id",
        "quantity",
        "option_key",
        "product_code",
        "product_name",
        "product_kind",
        "price_id",
        "unit_price",
        "line_total",
        "line_promo",
        "line_discount",
        "line_net",
        "line_fee",
        "recipe_id",
        "hpp_unit",
        "hpp_total",
    ],
    "kopi_order_line_options": [
        "id",
        "business_unit_id",
        "line_id",
        "option_id",
        "option_code",
        "option_name",
        "group_name",
        "add_on",
    ],
    "kopi_order_transitions": [
        "id",
        "business_unit_id",
        "order_id",
        "from_status",
        "to_status",
        "actor_id",
        "created_at",
    ],
    "kopi_payments": [
        "id",
        "business_unit_id",
        "order_id",
        "business_date",
        "method",
        "amount",
        "reference",
        "status",
        "recorded_by",
        "recorded_at",
        "idempotency_key",
        "request_fingerprint",
        "updated_at",
    ],
    "kopi_cash_movements": [
        "id",
        "business_unit_id",
        "business_date",
        "kind",
        "amount",
        "reason",
        "status",
        "recorded_by",
        "recorded_at",
        "idempotency_key",
        "request_fingerprint",
        "updated_at",
    ],
    "kopi_day_closes": [
        "id",
        "business_unit_id",
        "business_date",
        "expected_cash",
        "expected_qris",
        "expected_transfer",
        "counted_cash",
        "counted_qris",
        "counted_transfer",
        "note",
        "closed_by",
        "closed_at",
        "step_up_at",
        "closed_by_recorder",
        "idempotency_key",
        "request_fingerprint",
    ],
    "kopi_marketplace_payouts": [
        "id",
        "business_unit_id",
        "channel_id",
        "period_start",
        "period_end",
        "amount",
        "bank_reference",
        "recorded_by",
        "recorded_at",
        "idempotency_key",
        "request_fingerprint",
    ],
}

# Drinks: a base and a syrup each, in four option groups. (code, name, rupiah per gram)
BASES = (("KOPI", "Kopi", 180), ("TEH", "Teh", 90), ("MATCHA", "Matcha", 450), ("COKLAT", "Coklat", 160))
SYRUPS = (
    ("AREN", "Gula Aren", 45),
    ("VANILA", "Vanila", 60),
    ("KARAMEL", "Karamel", 60),
    ("PANDAN", "Pandan", 50),
    ("HAZELNUT", "Hazelnut", 65),
)
OTHER_ITEMS = (  # code, kind, base unit, rupiah per base unit
    ("SUSU_SAPI", "BAHAN", "ML", 18),
    ("SUSU_OAT", "BAHAN", "ML", 40),
    ("GELAS_12OZ", "KEMASAN", "PCS", 650),
    ("GELAS_16OZ", "KEMASAN", "PCS", 850),
    ("TUTUP", "KEMASAN", "PCS", 250),
    ("SEDOTAN", "KEMASAN", "PCS", 100),
)
BOTTLES = 8
BOTTLE_COST = 14_000
# Items whose minimum is above what they ever hold: always on the restocking list, the costliest case for it.
SHORT_ITEMS = ("KOPI", "SUSU_SAPI", "GELAS_12OZ", "TUTUP")


@dataclass(frozen=True)
class Person:
    """A signed-in user, from an address of their own (the API limits requests per address)."""

    id: uuid.UUID
    headers: Mapping[str, str]


@dataclass(frozen=True)
class People:
    owner: Person
    cashiers: Sequence[Person]
    report_readers: Sequence[Person]
    viewers: Sequence[Person]


# ---------------------------------------------------------------------- people
async def _person(
    db: asyncpg.Connection, services: Services, name: str, role: str, unit: uuid.UUID | None, address: str
) -> Person:
    email = f"{name}@kbt.test"
    user_id = await db.fetchval("SELECT id FROM app.users WHERE email = $1", email)
    if user_id is None:
        user_id = uuid.uuid4()
        await db.execute(
            "INSERT INTO app.users (id, email, display_name, status, identity_issuer, identity_subject, "
            "created_at, updated_at) VALUES ($1, $2, $3, 'ACTIVE', 'https://idp.kbt.test', $3, now(), now())",
            user_id,
            email,
            name,
        )
        await db.execute(
            "INSERT INTO app.user_roles (id, user_id, role_code, scope_type, business_unit_id, granted_at) "
            "VALUES ($1, $2, $3, $4, $5, now())",
            uuid.uuid4(),
            user_id,
            role,
            "GLOBAL" if unit is None else "BUSINESS_UNIT",
            unit,
        )
    async with services.database.session() as session:
        token, _row = await services.sessions.create(
            session,
            user_id=user_id,
            auth_time=datetime.now(UTC),
            mfa_authenticated=True,
            amr=["mfa"],
            client_ip=address,
            user_agent="kbt-loadtest",
        )
        await session.commit()
    return Person(
        id=user_id,
        headers={
            "Cookie": f"{SESSION_COOKIE}={token}",
            CSRF_HEADER: csrf_token_for(token),
            "Origin": APP_ORIGIN,
            "Sec-Fetch-Site": "same-origin",
            "X-Forwarded-For": address,
        },
    )


async def sign_in(db: asyncpg.Connection, services: Services, unit: uuid.UUID) -> People:
    """Everyone of the scenario with a new session. The pages the viewers open are the Owner's alone."""
    owner = await _person(db, services, "load-owner", "owner", None, "10.9.0.1")
    return People(
        owner=owner,
        cashiers=[
            await _person(db, services, f"load-cashier-{n}", "sales_cs", unit, f"10.9.1.{n}")
            for n in range(1, CASHIERS + 1)
        ],
        report_readers=[
            await _person(db, services, f"load-finance-{n}", "finance", None, f"10.9.2.{n}")
            for n in range(1, REPORT_READERS + 1)
        ],
        viewers=[
            await _person(db, services, f"load-viewer-{n}", "owner", None, f"10.9.3.{n}")
            for n in range(1, VIEWERS + 1)
        ],
    )


# ---------------------------------------------------------------------- catalogue
class _Catalogue:
    """Creates the menu through the API, and keeps what the history needs to know about it."""

    def __init__(self, http: httpx.AsyncClient, owner: Person, unit: uuid.UUID) -> None:
        self._http, self._owner, self._unit = http, owner, unit
        self.items: dict[str, uuid.UUID] = {}
        self.costs: dict[uuid.UUID, Decimal] = {}

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        response = await self._http.post(f"{KOPI}{path}", json=body, headers=dict(self._owner.headers))
        if response.status_code not in (200, 201):
            raise RuntimeError(f"POST {path}: HTTP {response.status_code} {response.text[:500]}")
        return dict(response.json())

    async def _item(self, code: str, name: str, kind: str, base_unit: str, cost: int, minimum: int) -> None:
        body = {
            "business_unit_id": str(self._unit),
            "code": code,
            "name": name,
            "kind": kind,
            "base_unit": base_unit,
            "min_stock": str(minimum),
        }
        self.items[code] = uuid.UUID((await self._post("/items", body))["id"])
        self.costs[self.items[code]] = Decimal(cost)

    def _deltas(self, changes: Mapping[str, str]) -> list[dict[str, str]]:
        return [{"item_id": str(self.items[code]), "delta": value} for code, value in changes.items()]

    def _option(
        self, code: str, name: str, changes: Mapping[str, str] | None = None, *, default: bool = False
    ) -> dict[str, Any]:
        return {"code": code, "name": name, "is_default": default, "deltas": self._deltas(changes or {})}

    def _recipe(self, base: str, syrup: str) -> dict[str, Any]:
        usage = {base: "18", "SUSU_SAPI": "150", syrup: "20", "GELAS_12OZ": "1", "TUTUP": "1", "SEDOTAN": "1"}
        bigger = {base: "8", "SUSU_SAPI": "60", "GELAS_12OZ": "-1", "GELAS_16OZ": "1"}
        groups = [
            (
                "UKURAN",
                "Ukuran",
                [self._option("REGULER", "Reguler", default=True), self._option("BESAR", "Besar", bigger)],
            ),
            ("SUHU", "Suhu", [self._option("PANAS", "Panas", default=True), self._option("ES", "Es")]),
            (
                "SUSU",
                "Susu",
                [
                    self._option("SAPI", "Susu sapi", default=True),
                    self._option("OAT", "Susu oat", {"SUSU_SAPI": "-150", "SUSU_OAT": "150"}),
                ],
            ),
        ]
        extras = [
            self._option("EXTRA_SHOT", "Extra shot", {base: "18"}),
            self._option("KURANG_MANIS", "Kurang manis", {syrup: "-10"}),
        ]
        return {
            "waste_percent": "0",
            "note": "Resep uji beban",
            "lines": [{"item_id": str(self.items[code]), "quantity": value} for code, value in usage.items()],
            "groups": [
                {"code": code, "name": name, "rule": "PILIH_SATU", "max_select": 1, "options": options}
                for code, name, options in groups
            ]
            + [
                {
                    "code": "TAMBAHAN",
                    "name": "Tambahan",
                    "rule": "TAMBAHAN",
                    "max_select": 2,
                    "options": extras,
                }
            ],
        }

    async def create(self) -> None:
        for code, name, cost in BASES:
            await self._item(code, name, "BAHAN", "GRAM", cost, 9_000_000 if code in SHORT_ITEMS else 0)
        for code, name, cost in SYRUPS:
            await self._item(f"SIRUP_{code}", f"Sirup {name}", "BAHAN", "ML", cost, 0)
        for code, kind, base_unit, cost in OTHER_ITEMS:
            name = code.replace("_", " ").title()
            await self._item(code, name, kind, base_unit, cost, 9_000_000 if code in SHORT_ITEMS else 0)
        channels = [
            ("LANGSUNG", "LANGSUNG", None),
            ("ANTAR_A", "MARKETPLACE", "20"),
            ("ANTAR_B", "MARKETPLACE", "25"),
        ]
        for code, kind, fee in channels:
            body = {
                "business_unit_id": str(self._unit),
                "code": code,
                "name": code.replace("_", " ").title(),
                "kind": kind,
            }
            channel = await self._post("/channels", body)
            if fee is not None:
                await self._post(f"/channels/{channel['id']}/fees", {"fee_percent": fee})
        for position, (base, syrup) in enumerate((b, s) for b in BASES for s in SYRUPS):
            await self._drink(position, base, syrup)
        for number in range(1, BOTTLES + 1):
            body = self._product(f"BOTOL_{number}", f"Kopi botol {number}", "STOK", 100 + number)
            product = await self._post("/products", body)
            await self._post(
                f"/products/{product['id']}/prices", {"base_price": str(25_000 + number * 1_000)}
            )

    def _product(self, code: str, name: str, kind: str, position: int) -> dict[str, Any]:
        unit = str(self._unit)
        return {"business_unit_id": unit, "code": code, "name": name, "kind": kind, "position": position}

    async def _drink(self, position: int, base: tuple[str, str, int], syrup: tuple[str, str, int]) -> None:
        product = await self._post(
            "/products",
            self._product(f"{base[0]}_{syrup[0]}", f"{base[1]} Susu {syrup[1]}", "RACIK", position),
        )
        recipe = await self._post(
            f"/products/{product['id']}/recipes", self._recipe(base[0], f"SIRUP_{syrup[0]}")
        )
        await self._post(f"/recipes/{recipe['id']}/activate", {"expected_version": recipe["version"]})
        options = {"BESAR": "6000", "OAT": "8000", "EXTRA_SHOT": "5000"}
        free = ("REGULER", "PANAS", "ES", "SAPI", "KURANG_MANIS")
        add_ons = [{"option_code": code, "add_on": value} for code, value in options.items()]
        add_ons += [{"option_code": code, "add_on": "0"} for code in free]
        await self._post(
            f"/products/{product['id']}/prices",
            {"base_price": str(20_000 + position * 500), "channel_prices": [], "option_add_ons": add_ons},
        )


async def _products(
    db: asyncpg.Connection, http: httpx.AsyncClient, owner: Person, unit: uuid.UUID, channel: uuid.UUID
) -> list[ProductInfo]:
    """The menu as the cashier gets it, with what each choice takes from stock."""
    response = await http.get(
        f"{KOPI}/menu",
        params={"business_unit_id": str(unit), "channel_id": str(channel)},
        headers=dict(owner.headers),
    )
    response.raise_for_status()
    prices = dict(await db.fetch("SELECT product_id, id FROM app.kopi_product_prices"))
    recipes = dict(await db.fetch("SELECT product_id, id FROM app.kopi_recipes WHERE product_id IS NOT NULL"))
    bottles = dict(await db.fetch("SELECT id, stock_item_id FROM app.kopi_products WHERE kind = 'STOK'"))
    lines = await db.fetch("SELECT recipe_id, item_id, quantity FROM app.kopi_recipe_lines")
    deltas = await db.fetch("SELECT option_id, item_id, delta FROM app.kopi_option_recipe_lines")
    found = []
    for product in response.json()["products"]:
        product_id = uuid.UUID(product["id"])
        recipe_id = recipes.get(product_id)
        usage = {row["item_id"]: row["quantity"] for row in lines if row["recipe_id"] == recipe_id}
        groups = []
        for group in product["groups"]:
            options = [
                OptionInfo(
                    id=uuid.UUID(option["id"]),
                    code=option["code"],
                    name=option["name"],
                    group_name=group["name"],
                    add_on=Decimal(option["add_on"]),
                    delta={r["item_id"]: r["delta"] for r in deltas if str(r["option_id"]) == option["id"]},
                )
                for option in group["options"]
            ]
            groups.append((group["rule"], group["max_select"], options))
        found.append(
            ProductInfo(
                id=product_id,
                code=product["code"],
                name=product["name"],
                kind=product["kind"],
                price_id=prices[product_id],
                unit_price=Decimal(product["unit_price"]),
                recipe_id=recipe_id,
                usage=usage if product["kind"] == "RACIK" else {bottles[product_id]: Decimal(1)},
                groups=groups,
            )
        )
    return found


def _supplies(
    channels: Sequence[ChannelInfo], costs: Mapping[uuid.UUID, Decimal], per_day: int
) -> dict[uuid.UUID, Supply]:
    """A week of an item at a time, bought when less than two days are left (every product sells alike)."""
    products = channels[0].products
    drinks = Decimal(per_day) * 4 / len(products)  # three lines of 1.25 each, rounded up
    daily: dict[uuid.UUID, Decimal] = {}
    for product in products:
        for item, quantity in product.usage.items():
            daily[item] = daily.get(item, Decimal(0)) + quantity * drinks
        for _rule, _max_select, options in product.groups:
            for option in options:
                for item, delta in option.delta.items():
                    daily[item] = daily.get(item, Decimal(0)) + max(delta, Decimal(0)) * drinks / 2
    return {
        item: Supply(
            quantity=(quantity * 7).quantize(Decimal(1)) + 1,
            unit_cost=costs.get(item, Decimal(BOTTLE_COST)),
            floor=quantity * 2,
        )
        for item, quantity in daily.items()
    }


# ---------------------------------------------------------------------- copying
async def _copy(db: asyncpg.Connection, rows: Rows) -> None:
    for table, columns in COLUMNS.items():
        records = rows.tables.get(table)
        if records:
            await db.copy_records_to_table(table, schema_name="app", columns=list(columns), records=records)


async def _copy_history(
    db: asyncpg.Connection, history: History, today: date, days: int, per_day: int
) -> None:
    first, last = today - timedelta(days=days), today - timedelta(days=1)
    pending = Rows()
    for number, (_day, rows) in enumerate(history.days(first, last, today, per_day), start=1):
        for table, records in rows.tables.items():
            pending.tables[table].extend(records)
        if number % COPY_DAYS == 0:
            await _copy(db, pending)
            pending = Rows()
    await _copy(db, pending)
    await _copy(db, history.payouts(first, today - timedelta(days=10)))
    await db.executemany(
        "UPDATE app.kopi_stock_balances SET on_hand = $2, avg_cost = $3, updated_at = now() "
        "WHERE item_id = $1",
        [(item, balance.on_hand, balance.avg_cost) for item, balance in history.balances.items()],
    )


async def fill(
    db: asyncpg.Connection,
    http: httpx.AsyncClient,
    people: People,
    units: Mapping[str, uuid.UUID],
    *,
    today: date,
    days: int,
    per_day: int,
) -> dict[str, int]:
    """Everything the scenario reads; returns how much of it there is."""
    unit = units["KOPI_RETAIL"]
    catalogue = _Catalogue(http, people.owner, unit)
    await catalogue.create()
    channels = [
        ChannelInfo(
            id=row["id"],
            marketplace=row["kind"] == "MARKETPLACE",
            fee_percent=row["fee_percent"],
            products=await _products(db, http, people.owner, unit, row["id"]),
        )
        for row in await db.fetch(
            "SELECT DISTINCT ON (c.id) c.id, c.code, c.kind, coalesce(f.fee_percent, 0) AS fee_percent "
            "FROM app.kopi_channels c LEFT JOIN app.kopi_channel_fees f ON f.channel_id = c.id "
            "ORDER BY c.id, f.version_number DESC"
        )
    ]
    channels.sort(key=lambda channel: channel.marketplace)
    shop = Shop(
        unit=unit,
        owner=people.owner.id,
        cashiers=[person.id for person in people.cashiers],
        channels=channels,
        supplies=_supplies(channels, catalogue.costs, per_day),
    )
    history = History(shop, random.Random(6))  # noqa: S311 - repeatable test data, not a secret
    await db.execute("SET session_replication_role = replica")
    try:
        await _copy_history(db, history, today, days, per_day)
        rest = await other_units.fill(db, units, people.owner.id, today)
    finally:
        await db.execute("SET session_replication_role = DEFAULT")
    await db.execute("VACUUM ANALYZE")  # what autovacuum would have done over a year
    movements = await db.fetchval("SELECT count(*) FROM app.kopi_stock_movements")
    return {"orders": history.orders, "order_lines": history.lines, "stock_movements": movements, **rest}
