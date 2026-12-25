"""KOPI BUKA TUTUP recipes (docs/phase-5/DESIGN.md sections 5.1 #3-#4 and 7; IMPLEMENTATION_PLAN.md Task 4):
versions, option groups with recipe deltas, activation checks and the unit cost of a recipe."""

from __future__ import annotations

import copy
import uuid
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from app.domains.kopi.recipes import active_recipe

from tests.conftest import Harness, SeedUser
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import client_events, unit_session
from tests.support.creative import Member, member
from tests.support.kopi import (
    ITEMS,
    KOPI,
    RECIPES,
    activate_recipe,
    create_item,
    create_product,
    create_recipe,
    kopi_menu,
    kopi_menu_with_recipe,
    kopi_susu_recipe,
    option,
    seed_balance,
)

BIDI = "\u202e"  # RIGHT-TO-LEFT OVERRIDE, built from an escape (make unicode-scan)
AVERAGES = {
    "KOPI": "250",
    "SUSU_SAPI": "20",
    "SUSU_OAT": "32",
    "SIRUP_AREN": "15",
    "GELAS_12OZ": "800",
    "GELAS_16OZ": "1000",
}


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


def problems(response: Any) -> list[str]:
    assert error_of(response) == (409, "RECIPE_INVALID"), response.text
    found: list[str] = response.json()["details"]["problems"]
    return found


async def post_recipe(http: Any, owner_path: str, body: dict[str, Any]) -> Any:
    return await http.post(f"{KOPI}/{owner_path}/recipes", json=body)


# ---------------------------------------------------------------------- versions
async def test_a_kopi_susu_recipe_with_four_option_groups_is_versioned(
    harness: Harness,
    owner: Member,
    kasir: Member,
    outsider: Member,
    unit: uuid.UUID,
    admin_db: asyncpg.Connection,
) -> None:
    menu = await kopi_menu(owner, unit)
    items = menu.items
    product_path = f"products/{menu.product['id']}"
    first = await create_recipe(owner.client, product_path, kopi_susu_recipe(items))
    assert {
        key: first[key] for key in ("purpose", "version_number", "status", "waste_percent", "version")
    } == {
        "purpose": "PENJUALAN",
        "version_number": 1,
        "status": "DRAFT",
        "waste_percent": "0.00",
        "version": 1,
    }
    assert (first["product_id"], first["output_item_id"]) == (menu.product["id"], None)
    assert (first["standard_yield"], first["note"]) == (None, "Resep dasar")
    assert [(line["item_code"], line["quantity"], line["position"]) for line in first["lines"]] == [
        ("KOPI", "18.000", 1),
        ("SUSU_SAPI", "150.000", 2),
        ("SIRUP_AREN", "20.000", 3),
        ("GELAS_12OZ", "1.000", 4),
    ]
    groups = {group["code"]: group for group in first["groups"]}
    assert [group["code"] for group in first["groups"]] == ["UKURAN", "SUHU", "SUSU", "TAMBAHAN"]
    assert (groups["TAMBAHAN"]["rule"], groups["TAMBAHAN"]["max_select"]) == ("TAMBAHAN", 2)
    besar = groups["UKURAN"]["options"][1]
    assert (besar["code"], besar["name"], besar["is_default"], besar["position"]) == (
        "BESAR",
        "Besar",
        False,
        2,
    )
    assert [(delta["item_code"], delta["delta"]) for delta in besar["deltas"]] == [
        ("KOPI", "8.000"),
        ("SUSU_SAPI", "60.000"),
        ("GELAS_12OZ", "-1.000"),
        ("GELAS_16OZ", "1.000"),
    ]

    # The cashier reads the recipe (amounts, no costs); a person of another unit sees nothing.
    read = await kasir.client.get(f"{RECIPES}/{first['id']}")
    assert read.status_code == 200
    assert read.json()["groups"] == first["groups"]
    assert (await kasir.client.get(f"{KOPI}/{product_path}/recipes")).json()["items"][0]["id"] == first["id"]
    assert (await outsider.client.get(f"{RECIPES}/{first['id']}")).status_code == 404
    assert error_of(await post_recipe(kasir.client, product_path, kopi_susu_recipe(items))) == (
        403,
        "PERMISSION_DENIED",
    )

    active = await activate_recipe(owner.client, first)
    assert (active["status"], active["version"]) == ("ACTIVE", 2)
    assert active["activated_at"]
    locked = await owner.client.put(
        f"{RECIPES}/{first['id']}", json={**kopi_susu_recipe(items), "expected_version": active["version"]}
    )
    assert error_of(locked) == (409, "RECIPE_LOCKED")

    # Version 2 is a draft until activated; its content is replaced whole while it is a draft.
    second = await create_recipe(owner.client, product_path, kopi_susu_recipe(items, waste_percent="5"))
    assert (second["version_number"], second["status"]) == (2, "DRAFT")
    stale_put = await owner.client.put(
        f"{RECIPES}/{second['id']}", json={**kopi_susu_recipe(items), "expected_version": 7}
    )
    assert error_of(stale_put) == (409, "VERSION_CONFLICT")
    changed = kopi_susu_recipe(items, waste_percent="5")
    changed["note"] = "Lebih banyak kopi"
    changed["lines"][0]["quantity"] = "20"
    replaced = await owner.client.put(
        f"{RECIPES}/{second['id']}", json={**changed, "expected_version": second["version"]}
    )
    assert replaced.status_code == 200, replaced.text
    second = replaced.json()
    assert (second["note"], second["lines"][0]["quantity"], second["version"]) == (
        "Lebih banyak kopi",
        "20.000",
        2,
    )
    second = await activate_recipe(owner.client, second)
    retired = (await owner.client.get(f"{RECIPES}/{first['id']}")).json()
    assert (retired["status"], second["status"]) == ("RETIRED", "ACTIVE")
    assert retired["retired_at"]
    listed = (await owner.client.get(f"{KOPI}/{product_path}/recipes")).json()["items"]
    assert [(row["version_number"], row["status"]) for row in listed] == [(2, "ACTIVE"), (1, "RETIRED")]

    async with unit_session(harness, owner) as session:
        loaded = await active_recipe(session, product_id=uuid.UUID(menu.product["id"]))
    assert loaded is not None
    assert (loaded.id, loaded.version_number) == (uuid.UUID(second["id"]), 2)
    assert (loaded.waste_percent, loaded.standard_yield) == (Decimal("5.00"), None)
    assert loaded.lines[uuid.UUID(items["KOPI"])] == Decimal("20.000")
    assert [group.code for group in loaded.groups] == ["UKURAN", "SUHU", "SUSU", "TAMBAHAN"]
    oat = loaded.option("OAT")
    assert oat is not None
    assert (oat.group, oat.is_default) == ("SUSU", False)
    assert oat.deltas == {
        uuid.UUID(items["SUSU_SAPI"]): Decimal("-150.000"),
        uuid.UUID(items["SUSU_OAT"]): Decimal("150.000"),
    }
    assert loaded.option("TIDAK_ADA") is None
    assert [option.code for option in loaded.defaults()] == ["REGULER", "PANAS", "SAPI"]

    # The database keeps an activated recipe's content, whoever asks.
    with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError, match="draft recipe"):
        await admin_db.execute(
            "UPDATE app.kopi_recipe_lines SET quantity = 1 WHERE recipe_id = $1", uuid.UUID(second["id"])
        )
    events = await client_events(
        admin_db,
        "kopi_recipe",
        second["id"],
        "kopi.recipe.created",
        "kopi.recipe.updated",
        "kopi.recipe.activated",
    )
    assert [(action, metadata) for action, _, metadata in events] == [
        ("kopi.recipe.created", {"version_number": 2, "purpose": "PENJUALAN"}),
        ("kopi.recipe.updated", {"version": 2}),
        ("kopi.recipe.activated", {"version_number": 2, "retired_recipe_id": first["id"]}),
    ]


async def test_an_option_group_needs_a_default_and_a_negative_delta_stays_within_the_base(
    owner: Member, unit: uuid.UUID
) -> None:
    menu = await kopi_menu(owner, unit)
    items = menu.items
    body = kopi_susu_recipe(items)
    body["groups"][2]["options"][1] = option("OAT", items, SUSU_SAPI="-200", SUSU_OAT="150")
    body["groups"][1]["options"][0]["is_default"] = False
    recipe = await create_recipe(owner.client, f"products/{menu.product['id']}", body)
    refused = await owner.client.post(f"{RECIPES}/{recipe['id']}/activate", json={"expected_version": 1})
    assert problems(refused) == [
        "DEFAULT_COUNT group=SUHU",
        "NEGATIVE_DELTA_EXCEEDS_BASE group=SUSU option=OAT item=SUSU_SAPI",
    ]
    assert (await owner.client.get(f"{RECIPES}/{recipe['id']}")).json()["status"] == "DRAFT"

    # Every other activation problem, collected in one answer.
    finished = await create_product(owner.client, unit, "KOPI_BOTOL", kind="STOK")
    finished_item = next(
        row
        for row in (await owner.client.get(ITEMS, params={"business_unit_id": str(unit)})).json()["items"]
        if row["code"] == "PJ_KOPI_BOTOL"
    )
    old_cup = await create_item(owner.client, unit, "GELAS_LAMA", kind="KEMASAN", base_unit="PCS")
    archived = await owner.client.patch(
        f"{ITEMS}/{old_cup['id']}", json={"expected_version": 1, "status": "ARCHIVED"}
    )
    assert archived.status_code == 200, archived.text
    assert finished["kind"] == "STOK"
    worse = kopi_susu_recipe(items)
    worse["lines"] += [
        {"item_id": finished_item["id"], "quantity": "1"},
        {"item_id": old_cup["id"], "quantity": "1"},
    ]
    worse["groups"][0]["options"][1]["is_default"] = True  # two defaults in UKURAN
    worse["groups"][3]["options"][0]["is_default"] = True  # a default in TAMBAHAN
    worse["groups"][3]["max_select"] = 3  # more than its two options
    worse["groups"][3]["options"][0]["deltas"].append({"item_id": old_cup["id"], "delta": "1"})
    worse["groups"][3]["options"][1] = option("KURANG_MANIS", items, SIRUP_AREN="-10", SUSU_OAT="-5")
    bad = await create_recipe(owner.client, f"products/{menu.product['id']}", worse)
    refused = await owner.client.post(f"{RECIPES}/{bad['id']}/activate", json={"expected_version": 1})
    assert problems(refused) == [
        "ITEM_KIND_NOT_ALLOWED item=PJ_KOPI_BOTOL",
        "ITEM_INACTIVE item=GELAS_LAMA",
        "DEFAULT_COUNT group=UKURAN",
        "DEFAULT_IN_TAMBAHAN group=TAMBAHAN",
        "MAX_SELECT_TOO_HIGH group=TAMBAHAN",
        "ITEM_INACTIVE group=TAMBAHAN option=EXTRA_SHOT item=GELAS_LAMA",
        "NEGATIVE_DELTA_EXCEEDS_BASE group=TAMBAHAN option=KURANG_MANIS item=SUSU_OAT",
    ]

    empty = await create_recipe(owner.client, f"products/{menu.product['id']}", {"lines": [], "groups": []})
    refused = await owner.client.post(f"{RECIPES}/{empty['id']}/activate", json={"expected_version": 1})
    assert problems(refused) == ["NO_LINES"]
    stale = await owner.client.post(f"{RECIPES}/{empty['id']}/activate", json={"expected_version": 4})
    assert error_of(stale) == (409, "VERSION_CONFLICT")

    # Fixed in place, the first draft activates.
    fixed = await owner.client.put(
        f"{RECIPES}/{recipe['id']}", json={**kopi_susu_recipe(items), "expected_version": recipe["version"]}
    )
    assert fixed.status_code == 200, fixed.text
    assert (await activate_recipe(owner.client, fixed.json()))["status"] == "ACTIVE"


# ---------------------------------------------------------------------- production recipes
async def test_production_recipes_make_items_without_options_or_waste(owner: Member, unit: uuid.UUID) -> None:
    menu = await kopi_menu(owner, unit)
    sugar = await create_item(owner.client, unit, "GULA_AREN", kind="BAHAN", base_unit="GRAM")
    water = await create_item(owner.client, unit, "AIR", kind="BAHAN", base_unit="ML")
    syrup_path = f"items/{menu.items['SIRUP_AREN']}"
    batch = {
        "standard_yield": "1200",
        "lines": [
            {"item_id": sugar["id"], "quantity": "500"},
            {"item_id": water["id"], "quantity": "1000"},
        ],
    }
    with_groups = {**batch, "groups": kopi_susu_recipe(menu.items)["groups"][:1]}
    assert error_of(await post_recipe(owner.client, syrup_path, with_groups)) == (400, "OPTIONS_NOT_ALLOWED")
    assert field_errors(await post_recipe(owner.client, syrup_path, {**batch, "waste_percent": "5"})) == [
        ("waste_percent", "not_for_production")
    ]
    assert field_errors(await post_recipe(owner.client, syrup_path, {"lines": batch["lines"]})) == [
        ("standard_yield", "required")
    ]
    syrup = await create_recipe(owner.client, syrup_path, batch)
    assert (syrup["purpose"], syrup["output_item_id"], syrup["product_id"], syrup["standard_yield"]) == (
        "PRODUKSI",
        menu.items["SIRUP_AREN"],
        None,
        "1200.000",
    )
    assert (await activate_recipe(owner.client, syrup))["status"] == "ACTIVE"

    # A bottled product is produced through its finished-goods item, not sold by a recipe.
    bottle = await create_product(owner.client, unit, "KOPI_BOTOL", kind="STOK")
    bottle_item = next(
        row
        for row in (await owner.client.get(ITEMS, params={"business_unit_id": str(unit)})).json()["items"]
        if row["code"] == "PJ_KOPI_BOTOL"
    )
    assert field_errors(await post_recipe(owner.client, f"products/{bottle['id']}", batch)) == [
        ("product_id", "not_made_to_order")
    ]
    bottled = await create_recipe(owner.client, f"items/{bottle_item['id']}", batch)
    assert bottled["purpose"] == "PRODUKSI"
    assert field_errors(await post_recipe(owner.client, f"items/{menu.items['KOPI']}", batch)) == [
        ("item_id", "not_produced")
    ]
    assert field_errors(
        await post_recipe(owner.client, f"products/{menu.product['id']}", {**batch, "groups": []})
    ) == [("standard_yield", "not_allowed")]

    # A batch that uses its own output cannot be activated.
    loop = {**batch, "lines": [*batch["lines"], {"item_id": menu.items["SIRUP_AREN"], "quantity": "50"}]}
    looped = await create_recipe(owner.client, syrup_path, loop)
    refused = await owner.client.post(f"{RECIPES}/{looped['id']}/activate", json={"expected_version": 1})
    assert problems(refused) == ["OUTPUT_IN_LINES item=SIRUP_AREN"]
    missing = await owner.client.get(f"{KOPI}/items/{uuid.uuid4()}/recipes")
    assert missing.status_code == 404


async def test_recipe_content_is_validated_when_saved(owner: Member, unit: uuid.UUID) -> None:
    menu = await kopi_menu(owner, unit)
    items = menu.items
    path = f"products/{menu.product['id']}"
    base = kopi_susu_recipe(items)

    def variant(change: Any) -> dict[str, Any]:
        body = copy.deepcopy(base)
        change(body)
        return body

    cases: list[tuple[Any, list[tuple[str, str]]]] = [
        (
            lambda b: b["lines"].append({"item_id": items["KOPI"], "quantity": "2"}),
            [("lines[4].item_id", "duplicate")],
        ),
        (lambda b: b["lines"][0].update(quantity="0"), [("lines[0].quantity", "out_of_range")]),
        (lambda b: b["lines"][0].update(item_id=str(uuid.uuid4())), [("lines[0].item_id", "unknown")]),
        (
            lambda b: b["groups"][0]["options"][1]["deltas"][0].update(delta="0"),
            [("groups[0].options[1].deltas[0].delta", "out_of_range")],
        ),
        (
            lambda b: b["groups"][0]["options"][1]["deltas"].append({"item_id": items["KOPI"], "delta": "1"}),
            [("groups[0].options[1].deltas[4].item_id", "duplicate")],
        ),
        (
            lambda b: b["groups"][0]["options"][1]["deltas"][0].update(item_id=str(uuid.uuid4())),
            [("groups[0].options[1].deltas[0].item_id", "unknown")],
        ),
        (lambda b: b["groups"][0].update(max_select=2), [("groups[0].max_select", "must_be_one")]),
        (lambda b: b["groups"][1].update(code="UKURAN"), [("groups[1].code", "duplicate")]),
        (
            lambda b: b["groups"][1]["options"][0].update(code="REGULER"),
            [("groups[1].options[0].code", "duplicate")],
        ),
        (lambda b: b["groups"][0].update(code="ukuran"), [("groups[0].code", "invalid_code")]),
        (
            lambda b: b["groups"][0]["options"][0].update(name=f"Reguler{BIDI}"),
            [("groups[0].options[0].name", "bidi_control_characters")],
        ),
        (lambda b: b.update(waste_percent="51"), [("waste_percent", "out_of_range")]),
        (lambda b: b.update(note=f"Catatan{BIDI}"), [("note", "bidi_control_characters")]),
    ]
    for change, expected in cases:
        assert field_errors(await post_recipe(owner.client, path, variant(change))) == expected

    too_many_lines = variant(lambda b: b.update(lines=[{"item_id": items["KOPI"], "quantity": "1"}] * 31))
    too_many_groups = variant(lambda b: b.update(groups=[b["groups"][1]] * 9))
    for body in (too_many_lines, too_many_groups):
        assert error_of(await post_recipe(owner.client, path, body)) == (400, "VALIDATION_FAILED")
    assert error_of(await post_recipe(owner.client, f"products/{uuid.uuid4()}", base)) == (404, "NOT_FOUND")


# ---------------------------------------------------------------------- cost
async def test_recipe_cost_uses_the_items_averages(
    owner: Member,
    kasir: Member,
    finance: Member,
    outsider: Member,
    unit: uuid.UUID,
    admin_db: asyncpg.Connection,
) -> None:
    menu, recipe = await kopi_menu_with_recipe(owner, unit)
    for code, avg in AVERAGES.items():
        await seed_balance(admin_db, menu.items[code], "1000", avg)
    response = await finance.client.get(f"{RECIPES}/{recipe['id']}/cost")
    assert response.status_code == 200, response.text
    cost = response.json()
    assert (cost["recipe_id"], cost["base_hpp"], cost["standard_unit_cost"]) == (
        recipe["id"],
        "8600.0000",
        None,
    )
    assert [
        (line["item_code"], line["quantity"], line["avg_cost"], line["value"]) for line in cost["lines"]
    ] == [
        ("KOPI", "18.000", "250.000000", "4500.0000"),
        ("SUSU_SAPI", "150.000", "20.000000", "3000.0000"),
        ("SIRUP_AREN", "20.000", "15.000000", "300.0000"),
        ("GELAS_12OZ", "1.000", "800.000000", "800.0000"),
    ]
    assert {row["code"]: row["hpp_delta"] for row in cost["options"]} == {
        "REGULER": "0.0000",
        "BESAR": "3400.0000",
        "PANAS": "0.0000",
        "ES": "0.0000",
        "SAPI": "0.0000",
        "OAT": "1800.0000",
        "EXTRA_SHOT": "4500.0000",
        "KURANG_MANIS": "-150.0000",
    }
    assert (await owner.client.get(f"{RECIPES}/{recipe['id']}/cost")).json() == cost

    # Waste raises every quantity taken from stock.
    wasteful = await create_recipe(
        owner.client, f"products/{menu.product['id']}", kopi_susu_recipe(menu.items, waste_percent="5")
    )
    with_waste = (await owner.client.get(f"{RECIPES}/{wasteful['id']}/cost")).json()
    assert with_waste["base_hpp"] == "9030.0000"
    assert {row["code"]: row["hpp_delta"] for row in with_waste["options"]}["BESAR"] == "3570.0000"

    # A production recipe also gives the cost of one unit at the standard yield.
    sugar = await create_item(owner.client, unit, "GULA_AREN", kind="BAHAN", base_unit="GRAM")
    await seed_balance(admin_db, sugar["id"], "5000", "30")
    syrup = await create_recipe(
        owner.client,
        f"items/{menu.items['SIRUP_AREN']}",
        {"standard_yield": "1200", "lines": [{"item_id": sugar["id"], "quantity": "500"}]},
    )
    batch = (await owner.client.get(f"{RECIPES}/{syrup['id']}/cost")).json()
    assert (batch["base_hpp"], batch["standard_unit_cost"], batch["options"]) == (
        "15000.0000",
        "12.500000",
        [],
    )

    for who, code in ((kasir, "PERMISSION_DENIED"), (outsider, "PERMISSION_DENIED")):
        assert error_of(await who.client.get(f"{RECIPES}/{recipe['id']}/cost")) == (403, code)
    assert await last_denial(admin_db, kasir.user.id) == (
        "permission_denied",
        "kopi.recipe.cost",
        "kopi.costs.read",
    )
    assert (await finance.client.get(f"{RECIPES}/{uuid.uuid4()}/cost")).status_code == 404
