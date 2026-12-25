"""KOPI BUKA TUTUP production batches (docs/phase-5/DESIGN.md sections 5.2 and 6; IMPLEMENTATION_PLAN.md
Task 6): a syrup batch that yields less than its standard, bottled coffee into finished goods, a made item's
cost in a sale recipe, idempotency and who may record."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from typing import Any

import asyncpg
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import client_events
from tests.support.creative import Member, member
from tests.support.kopi import (
    ITEMS,
    PRODUCTION,
    RECIPES,
    activate_recipe,
    balance,
    business_day,
    create_item,
    create_product,
    create_recipe,
    key,
    kopi_menu,
    kopi_menu_with_recipe,
    kopi_susu_recipe,
    movements,
    seed_balance,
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
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "luar", "sales_cs", "CLIENT_SERVICES")


def batch(recipe_id: str, batch_count: str, actual_yield: str, **extra: Any) -> dict[str, Any]:
    return {"recipe_id": recipe_id, "batch_count": batch_count, "actual_yield": actual_yield, **extra}


async def syrup_recipe(owner: Member, unit: uuid.UUID, syrup_item: str) -> tuple[dict[str, Any], str, str]:
    """SIRUP_AREN made from GULA_AREN 1000 g and AIR 1000 ml, standard yield 1200 ml, activated."""
    sugar = await create_item(owner.client, unit, "GULA_AREN", kind="BAHAN", base_unit="GRAM")
    water = await create_item(owner.client, unit, "AIR", kind="BAHAN", base_unit="ML")
    recipe = await create_recipe(
        owner.client,
        f"items/{syrup_item}",
        {
            "standard_yield": "1200",
            "lines": [
                {"item_id": sugar["id"], "quantity": "1000"},
                {"item_id": water["id"], "quantity": "1000"},
            ],
        },
    )
    return await activate_recipe(owner.client, recipe), sugar["id"], water["id"]


# ---------------------------------------------------------------------- a syrup batch
async def test_a_syrup_batch_costs_what_it_consumed_over_what_it_actually_yielded(
    owner: Member, kasir: Member, finance: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    menu, kopi_susu = await kopi_menu_with_recipe(owner, unit)
    syrup = menu.items["SIRUP_AREN"]
    recipe, sugar, water = await syrup_recipe(owner, unit, syrup)
    await seed_balance(admin_db, sugar, "5000", "30")
    await seed_balance(admin_db, water, "10000", "0")
    today = await business_day(kasir.client, unit)

    response = await kasir.client.post(
        PRODUCTION, json=batch(recipe["id"], "1", "1150", note="Sirup pagi"), headers=key("produksi-sirup-01")
    )
    assert response.status_code == 201, response.text
    made = response.json()
    assert made == {
        "id": made["id"],
        "business_unit_id": str(unit),
        "recipe_id": recipe["id"],
        "recipe_version": 1,
        "output_item_id": syrup,
        "output_item_code": "SIRUP_AREN",
        "output_item_name": "Sirup Aren",
        "batch_count": "1.00",
        "standard_yield_total": "1200.000",
        "actual_yield": "1150.000",
        "consumed_value": None,
        "unit_cost": None,
        "business_date": today,
        "note": "Sirup pagi",
        "recorded_by": str(kasir.user.id),
        "recorded_at": made["recorded_at"],
    }
    assert await balance(admin_db, sugar) == (Decimal("4000.000"), Decimal("30.000000"))
    assert await balance(admin_db, water) == (Decimal("9000.000"), Decimal("0.000000"))
    assert await balance(admin_db, syrup) == (Decimal("1150.000"), Decimal("26.086957"))
    used = [
        (row["kind"], row["quantity"], row["unit_cost"], row["value"])
        for row in await movements(admin_db, sugar)
    ]
    assert used[-1] == ("PRODUKSI_PAKAI", Decimal("-1000.000"), Decimal("30.000000"), Decimal("-30000.0000"))
    [made_row] = await movements(admin_db, syrup)
    assert (made_row["kind"], made_row["quantity"], made_row["unit_cost"], made_row["source_type"]) == (
        "PRODUKSI_HASIL",
        Decimal("1150.000"),
        Decimal("26.086957"),
        "PRODUCTION",
    )
    assert made_row["source_id"] == uuid.UUID(made["id"])
    stored = await admin_db.fetchrow(
        "SELECT consumed_value, unit_cost FROM app.kopi_production_batches WHERE id = $1",
        uuid.UUID(made["id"]),
    )
    assert (stored["consumed_value"], stored["unit_cost"]) == (Decimal("30000.0000"), Decimal("26.086957"))
    assert await client_events(admin_db, "kopi_production_batch", made["id"], "kopi.production.recorded") == [
        (
            "kopi.production.recorded",
            kasir.user.id,
            {
                "recipe_id": recipe["id"],
                "output_item_id": syrup,
                "batch_count": "1.00",
                "actual_yield": "1150.000",
            },
        )
    ]

    # Those who read costs see them; the replay returns the same batch.
    listed = await owner.client.get(PRODUCTION, params={"business_unit_id": str(unit)})
    assert listed.status_code == 200, listed.text
    [row] = listed.json()["batches"]
    assert (row["id"], row["consumed_value"], row["unit_cost"]) == (made["id"], "30000.0000", "26.086957")
    seen = (await kasir.client.get(PRODUCTION, params={"business_unit_id": str(unit)})).json()["batches"]
    assert [(row["id"], row["consumed_value"], row["unit_cost"]) for row in seen] == [
        (made["id"], None, None)
    ]
    assert (await finance.client.get(PRODUCTION, params={"business_unit_id": str(unit)})).status_code == 403
    again = await kasir.client.post(
        PRODUCTION, json=batch(recipe["id"], "1", "1150", note="Sirup pagi"), headers=key("produksi-sirup-01")
    )
    assert (again.status_code, again.json()) == (201, made)
    reused = await kasir.client.post(
        PRODUCTION, json=batch(recipe["id"], "1", "1100"), headers=key("produksi-sirup-01")
    )
    assert error_of(reused) == (409, "IDEMPOTENCY_KEY_REUSED")
    assert await balance(admin_db, syrup) == (Decimal("1150.000"), Decimal("26.086957"))

    # A made item is costed at its own moving average in the sale recipe: 20 ml of syrup.
    cost = await owner.client.get(f"{RECIPES}/{kopi_susu['id']}/cost")
    assert cost.status_code == 200, cost.text
    [syrup_line] = [line for line in cost.json()["lines"] if line["item_code"] == "SIRUP_AREN"]
    assert (syrup_line["avg_cost"], syrup_line["value"]) == ("26.086957", "521.7391")

    # Half a batch uses half of every line.
    half = await kasir.client.post(
        PRODUCTION, json=batch(recipe["id"], "0.5", "600"), headers=key("produksi-sirup-02")
    )
    assert half.status_code == 201, half.text
    assert half.json()["standard_yield_total"] == "600.000"
    assert await balance(admin_db, sugar) == (Decimal("3500.000"), Decimal("30.000000"))


# ---------------------------------------------------------------------- bottled coffee
async def test_bottled_coffee_is_produced_into_its_finished_goods_from_an_active_recipe_only(
    owner: Member,
    kasir: Member,
    outsider: Member,
    finance: Member,
    unit: uuid.UUID,
    admin_db: asyncpg.Connection,
) -> None:
    menu = await kopi_menu(owner, unit)
    await create_product(owner.client, unit, "KOPI_BOTOL_1L", kind="STOK", name="Kopi Botol 1 Liter")
    items = (await owner.client.get(ITEMS, params={"business_unit_id": str(unit)})).json()["items"]
    bottle = next(row for row in items if row["code"] == "PJ_KOPI_BOTOL_1L")
    content = {
        "standard_yield": "10",
        "lines": [
            {"item_id": menu.items["KOPI"], "quantity": "300"},
            {"item_id": menu.items["SUSU_SAPI"], "quantity": "8000"},
        ],
    }
    draft = await create_recipe(owner.client, f"items/{bottle['id']}", content)
    refused = await kasir.client.post(
        PRODUCTION, json=batch(draft["id"], "1", "10"), headers=key("botol-draft-01")
    )
    assert error_of(refused) == (409, "RECIPE_NOT_ACTIVE")
    active = await activate_recipe(owner.client, draft)
    made = await kasir.client.post(
        PRODUCTION, json=batch(active["id"], "1", "10"), headers=key("botol-aktif-01")
    )
    assert made.status_code == 201, made.text
    assert await balance(admin_db, bottle["id"]) == (Decimal("10.000"), Decimal("0.000000"))
    # Stock may go below zero; nothing had been received.
    assert await balance(admin_db, menu.items["KOPI"]) == (Decimal("-300.000"), Decimal("0.000000"))

    # A newer version retires this one: the retired version no longer produces.
    newer = await activate_recipe(
        owner.client, await create_recipe(owner.client, f"items/{bottle['id']}", content)
    )
    assert newer["version_number"] == 2
    retired = await kasir.client.post(
        PRODUCTION, json=batch(active["id"], "1", "10"), headers=key("botol-lama-01")
    )
    assert error_of(retired) == (409, "RECIPE_NOT_ACTIVE")
    # A sale recipe is not a production recipe.
    sale = await create_recipe(owner.client, f"products/{menu.product['id']}", kopi_susu_recipe(menu.items))
    sale = await activate_recipe(owner.client, sale)
    assert error_of(
        await kasir.client.post(PRODUCTION, json=batch(sale["id"], "1", "1"), headers=key("botol-jual-01"))
    ) == (409, "RECIPE_NOT_ACTIVE")

    # Input is checked; unknown recipes are 404, other units' too; finance does not record stock.
    for shape, field in (
        (batch(newer["id"], "0", "10"), "batch_count"),
        (batch(newer["id"], "100.01", "10"), "batch_count"),
        (batch(newer["id"], "1", "0"), "actual_yield"),
    ):
        assert field_errors(
            await kasir.client.post(PRODUCTION, json=shape, headers=key("botol-salah-01"))
        ) == [(field, "out_of_range")]
    for shape in (
        batch(newer["id"], "1.005", "10"),
        batch(newer["id"], "-1", "10"),
        batch(newer["id"], "1", "1.0001"),
    ):
        assert (
            error_of(await kasir.client.post(PRODUCTION, json=shape, headers=key("botol-bentuk-01")))[0]
            == 400
        )
    assert error_of(
        await kasir.client.post(
            PRODUCTION, json=batch(str(uuid.uuid4()), "1", "10"), headers=key("botol-tak-ada")
        )
    ) == (404, "NOT_FOUND")
    assert error_of(
        await outsider.client.post(
            PRODUCTION, json=batch(newer["id"], "1", "10"), headers=key("botol-luar-01")
        )
    ) == (404, "NOT_FOUND")
    denied = await finance.client.post(
        PRODUCTION, json=batch(newer["id"], "1", "10"), headers=key("botol-uang-01")
    )
    assert error_of(denied) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, finance.user.id) == (
        "permission_denied",
        "kopi.production.record",
        "kopi.inventory.record",
    )
    assert await balance(admin_db, bottle["id"]) == (Decimal("10.000"), Decimal("0.000000"))
    assert (await outsider.client.get(PRODUCTION, params={"business_unit_id": str(unit)})).status_code == 403


async def test_the_same_batch_sent_twice_at_once_is_recorded_once(
    owner: Member, kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    menu = await kopi_menu(owner, unit)
    syrup = menu.items["SIRUP_AREN"]
    recipe, sugar, water = await syrup_recipe(owner, unit, syrup)
    await seed_balance(admin_db, sugar, "5000", "30")
    await seed_balance(admin_db, water, "10000", "0")
    responses = await asyncio.gather(
        *(
            kasir.client.post(
                PRODUCTION, json=batch(recipe["id"], "1", "1150"), headers=key("produksi-ketuk-dua")
            )
            for _ in range(2)
        )
    )
    assert [response.status_code for response in responses] == [201, 201], [r.text for r in responses]
    assert responses[0].json() == responses[1].json()
    assert await balance(admin_db, sugar) == (Decimal("4000.000"), Decimal("30.000000"))
    assert await balance(admin_db, syrup) == (Decimal("1150.000"), Decimal("26.086957"))
