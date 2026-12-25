"""KOPI BUKA TUTUP stock (docs/phase-5/DESIGN.md sections 5.2 and 6; IMPLEMENTATION_PLAN.md Task 5):
waste, the stock list and the stock card with who sees costs, parallel movements on one item, and
``kopi-verify-stock``."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import urlsplit

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser, TestDatabase, cli_env
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.cli import run_cli
from tests.support.clients import client_events
from tests.support.creative import Member, member
from tests.support.kopi import (
    ITEMS,
    RECEIPTS,
    STOCK,
    WASTE,
    balance,
    business_day,
    create_item,
    key,
    kopi_menu,
    movements,
    receipt_body,
    receipt_line,
    seed_balance,
)

BIDI = "\u202e"  # RIGHT-TO-LEFT OVERRIDE, built from an escape (make unicode-scan)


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
    return await member(harness, seed_user, business_units, "luar", "sales_cs", "CLIENT_SERVICES")


def waste(item_id: str, quantity: str, reason: str = "Tumpah") -> dict[str, str]:
    return {"item_id": item_id, "quantity": quantity, "reason": reason}


# ---------------------------------------------------------------------- waste
async def test_ten_parallel_waste_entries_take_one_item_below_zero_one_at_a_time(
    owner: Member, kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    ice = await create_item(owner.client, unit, "ES_BATU")
    responses = await asyncio.gather(
        *(
            kasir.client.post(
                WASTE, json=waste(ice["id"], "1", "Mencair"), headers=key(f"waste-paralel-{n:02d}")
            )
            for n in range(10)
        )
    )
    assert [response.status_code for response in responses] == [201] * 10, [r.text for r in responses]
    assert len({response.json()["id"] for response in responses}) == 10
    assert await balance(admin_db, ice["id"]) == (Decimal("-10.000"), Decimal("0.000000"))
    rows = await movements(admin_db, ice["id"])
    assert [row["on_hand_after"] for row in rows] == [Decimal(-n) for n in range(1, 11)]
    assert {(row["kind"], row["quantity"], row["source_type"]) for row in rows} == {
        ("WASTE", Decimal("-1.000"), "WASTE")
    }
    assert (
        await admin_db.fetchval(
            "SELECT count(*) FROM app.kopi_waste_entries WHERE item_id = $1", uuid.UUID(ice["id"])
        )
        == 10
    )


async def test_waste_is_valued_at_the_moving_average_and_replayed_by_its_key(
    owner: Member,
    kasir: Member,
    marketing: Member,
    outsider: Member,
    unit: uuid.UUID,
    admin_db: asyncpg.Connection,
) -> None:
    menu = await kopi_menu(owner, unit)
    milk = menu.items["SUSU_SAPI"]
    await seed_balance(admin_db, milk, "3000", "18")
    today = await business_day(kasir.client, unit)

    response = await kasir.client.post(
        WASTE, json=waste(milk, "250", "Susu basi"), headers=key("waste-susu-0001")
    )
    assert response.status_code == 201, response.text
    entry = response.json()
    assert entry == {
        "id": entry["id"],
        "business_unit_id": str(unit),
        "item_id": milk,
        "item_code": "SUSU_SAPI",
        "item_name": "Susu Sapi",
        "quantity": "250.000",
        "reason": "Susu basi",
        "value": None,
        "business_date": today,
        "recorded_by": str(kasir.user.id),
        "recorded_at": entry["recorded_at"],
    }
    assert await balance(admin_db, milk) == (Decimal("2750.000"), Decimal("18.000000"))
    wasted = (await movements(admin_db, milk))[-1]
    assert (wasted["kind"], wasted["quantity"], wasted["unit_cost"], wasted["value"]) == (
        "WASTE",
        Decimal("-250.000"),
        Decimal("18.000000"),
        Decimal("-4500.0000"),
    )
    assert (wasted["source_type"], wasted["source_id"], wasted["on_hand_after"]) == (
        "WASTE",
        uuid.UUID(entry["id"]),
        Decimal("2750.000"),
    )
    stored = await admin_db.fetchval(
        "SELECT value FROM app.kopi_waste_entries WHERE id = $1", uuid.UUID(entry["id"])
    )
    assert stored == Decimal("4500.0000")
    assert await client_events(admin_db, "kopi_waste_entry", entry["id"], "kopi.waste.recorded") == [
        ("kopi.waste.recorded", kasir.user.id, {"item_id": milk, "quantity": "250.000"})
    ]

    again = await kasir.client.post(
        WASTE, json=waste(milk, "250", "Susu basi"), headers=key("waste-susu-0001")
    )
    assert (again.status_code, again.json()) == (201, entry)
    reused = await kasir.client.post(
        WASTE, json=waste(milk, "300", "Susu basi"), headers=key("waste-susu-0001")
    )
    assert error_of(reused) == (409, "IDEMPOTENCY_KEY_REUSED")
    assert await balance(admin_db, milk) == (Decimal("2750.000"), Decimal("18.000000"))

    listed = await owner.client.get(WASTE, params={"business_unit_id": str(unit)})
    assert listed.status_code == 200, listed.text
    [row] = listed.json()["entries"]
    assert (row["id"], row["value"]) == (entry["id"], "4500.0000")
    assert (await kasir.client.get(WASTE, params={"business_unit_id": str(unit)})).json()["entries"][0][
        "value"
    ] is None

    assert field_errors(
        await kasir.client.post(WASTE, json=waste(milk, "0"), headers=key("waste-susu-0002"))
    ) == [("quantity", "out_of_range")]
    assert field_errors(
        await kasir.client.post(
            WASTE, json=waste(milk, "1", f"tumpah {BIDI}"), headers=key("waste-susu-0003")
        )
    ) == [("reason", "bidi_control_characters")]
    for shape in (waste(milk, "1", ""), waste(milk, "-1"), waste(milk, "1", "x" * 201)):
        assert error_of(await kasir.client.post(WASTE, json=shape, headers=key("waste-susu-0004")))[0] == 400
    missing = await kasir.client.post(
        WASTE, json=waste(str(uuid.uuid4()), "1"), headers=key("waste-susu-0005")
    )
    assert error_of(missing) == (404, "NOT_FOUND")
    assert error_of(
        await outsider.client.post(WASTE, json=waste(milk, "1"), headers=key("waste-susu-0006"))
    ) == (404, "NOT_FOUND")
    denied = await marketing.client.post(WASTE, json=waste(milk, "1"), headers=key("waste-susu-0007"))
    assert error_of(denied) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, marketing.user.id) == (
        "permission_denied",
        "kopi.waste.record",
        "kopi.inventory.record",
    )
    # Leftover stock of an archived item can still be thrown away.
    item = await admin_db.fetchrow("SELECT version FROM app.kopi_items WHERE id = $1", uuid.UUID(milk))
    archived = await owner.client.patch(
        f"{ITEMS}/{milk}", json={"expected_version": item["version"], "status": "ARCHIVED"}
    )
    assert archived.status_code == 200, archived.text
    late = await kasir.client.post(WASTE, json=waste(milk, "750", "Dibuang"), headers=key("waste-susu-0008"))
    assert late.status_code == 201, late.text
    assert await balance(admin_db, milk) == (Decimal("2000.000"), Decimal("18.000000"))


# ---------------------------------------------------------------------- the stock list
async def test_the_stock_list_shows_costs_only_to_those_who_read_costs(
    owner: Member,
    kasir: Member,
    finance: Member,
    marketing: Member,
    outsider: Member,
    unit: uuid.UUID,
    admin_db: asyncpg.Connection,
) -> None:
    menu = await kopi_menu(owner, unit)
    await seed_balance(admin_db, menu.items["SUSU_SAPI"], "3000", "18")
    coffee = await admin_db.fetchrow(
        "SELECT version FROM app.kopi_items WHERE id = $1", uuid.UUID(menu.items["KOPI"])
    )
    low = await owner.client.patch(
        f"{ITEMS}/{menu.items['KOPI']}", json={"expected_version": coffee["version"], "min_stock": "500"}
    )
    assert low.status_code == 200, low.text
    spilled = await kasir.client.post(
        WASTE, json=waste(menu.items["GELAS_12OZ"], "2"), headers=key("waste-gelas-0001")
    )
    assert spilled.status_code == 201, spilled.text
    old = await create_item(owner.client, unit, "GULA_PASIR")
    gone = await owner.client.patch(
        f"{ITEMS}/{old['id']}", json={"expected_version": old["version"], "status": "ARCHIVED"}
    )
    assert gone.status_code == 200, gone.text

    def by_code(response: httpx.Response) -> dict[str, dict[str, object]]:
        assert response.status_code == 200, response.text
        return {row["code"]: row for row in response.json()["items"]}

    params = {"business_unit_id": str(unit)}
    seen_by_kasir = by_code(await kasir.client.get(STOCK, params=params))
    assert sorted(seen_by_kasir) == [
        "GELAS_12OZ",
        "GELAS_16OZ",
        "KOPI",
        "SIRUP_AREN",
        "SUSU_OAT",
        "SUSU_SAPI",
    ]
    assert seen_by_kasir["SUSU_SAPI"] == {
        "item_id": menu.items["SUSU_SAPI"],
        "business_unit_id": str(unit),
        "code": "SUSU_SAPI",
        "name": "Susu Sapi",
        "kind": "BAHAN",
        "base_unit": "ML",
        "on_hand": "3000.000",
        "min_stock": "0.000",
        "below_min": False,
        "negative": False,
        "avg_cost": None,
        "value": None,
    }
    assert (seen_by_kasir["KOPI"]["below_min"], seen_by_kasir["KOPI"]["negative"]) == (True, False)
    assert (seen_by_kasir["GELAS_12OZ"]["on_hand"], seen_by_kasir["GELAS_12OZ"]["negative"]) == (
        "-2.000",
        True,
    )
    assert all(row["avg_cost"] is None and row["value"] is None for row in seen_by_kasir.values())
    assert by_code(await marketing.client.get(STOCK, params=params))["SUSU_SAPI"]["avg_cost"] is None

    seen_by_finance = by_code(await finance.client.get(STOCK, params=params))
    assert (seen_by_finance["SUSU_SAPI"]["avg_cost"], seen_by_finance["SUSU_SAPI"]["value"]) == (
        "18.000000",
        "54000.0000",
    )
    assert (seen_by_finance["KOPI"]["avg_cost"], seen_by_finance["KOPI"]["value"]) == ("0.000000", "0.0000")
    assert by_code(await owner.client.get(STOCK))["SUSU_SAPI"]["value"] == "54000.0000"
    assert error_of(await outsider.client.get(STOCK, params=params)) == (403, "SCOPE_DENIED")


# ---------------------------------------------------------------------- the stock card
async def test_the_stock_card_lists_movements_with_the_running_balance(
    owner: Member,
    kasir: Member,
    finance: Member,
    marketing: Member,
    outsider: Member,
    unit: uuid.UUID,
    admin_db: asyncpg.Connection,
) -> None:
    menu = await kopi_menu(owner, unit)
    milk = menu.items["SUSU_SAPI"]
    await seed_balance(admin_db, milk, "3000", "18")
    today = await business_day(kasir.client, unit)
    received = await kasir.client.post(
        RECEIPTS,
        json=receipt_body(unit, [receipt_line(milk, "12", "PURCHASE", "240000")], received_on=today),
        headers=key("kartu-terima-0001"),
    )
    assert received.status_code == 201, received.text
    spilled = await kasir.client.post(WASTE, json=waste(milk, "500"), headers=key("kartu-waste-0001"))
    assert spilled.status_code == 201, spilled.text

    path = f"{STOCK}/{milk}/card"
    card = await kasir.client.get(path, params={"from": today, "to": today})
    assert card.status_code == 200, card.text
    body = card.json()
    assert (body["item_id"], body["code"], body["base_unit"], body["from"], body["to"]) == (
        milk,
        "SUSU_SAPI",
        "ML",
        today,
        today,
    )
    rows = body["movements"]
    assert [(row["kind"], row["quantity"], row["on_hand_after"]) for row in rows] == [
        ("PENERIMAAN", "3000.000", "3000.000"),
        ("PENERIMAAN", "12000.000", "15000.000"),
        ("WASTE", "-500.000", "14500.000"),
    ]
    assert rows[1]["source_type"] == "RECEIPT"
    assert rows[1]["source_id"] == received.json()["id"]
    assert rows[2]["source_id"] == spilled.json()["id"]
    assert rows[2]["recorded_by"] == str(kasir.user.id)
    assert [row["seq"] for row in rows] == sorted(row["seq"] for row in rows)
    assert all(row["unit_cost"] is None and row["value"] is None for row in rows)
    assert body["next_after_seq"] is None
    assert (await marketing.client.get(path)).status_code == 200

    costed = (await finance.client.get(path, params={"from": today, "to": today})).json()["movements"]
    assert [(row["unit_cost"], row["value"]) for row in costed] == [
        ("18.000000", "54000.0000"),
        ("20.000000", "240000.0000"),
        ("19.600000", "-9800.0000"),
    ]
    # The default period ends on the current business day.
    assert [row["seq"] for row in (await kasir.client.get(path)).json()["movements"]] == [
        row["seq"] for row in rows
    ]
    # Pages follow the sequence.
    first = (await kasir.client.get(path, params={"limit": 2})).json()
    assert [row["seq"] for row in first["movements"]] == [rows[0]["seq"], rows[1]["seq"]]
    assert first["next_after_seq"] == rows[1]["seq"]
    rest = (await kasir.client.get(path, params={"limit": 2, "after_seq": first["next_after_seq"]})).json()
    assert ([row["seq"] for row in rest["movements"]], rest["next_after_seq"]) == ([rows[2]["seq"]], None)

    end = date.fromisoformat(today)
    year = await kasir.client.get(path, params={"from": (end - timedelta(days=365)).isoformat(), "to": today})
    assert year.status_code == 200, year.text
    for start, stop in ((end - timedelta(days=366), end), (end, end - timedelta(days=1))):
        response = await kasir.client.get(path, params={"from": start.isoformat(), "to": stop.isoformat()})
        assert error_of(response) == (400, "PERIOD_TOO_LONG")
    assert error_of(await kasir.client.get(path, params={"limit": 0})) == (400, "VALIDATION_FAILED")
    assert error_of(await outsider.client.get(path)) == (404, "NOT_FOUND")
    assert error_of(await kasir.client.get(f"{STOCK}/{uuid.uuid4()}/card")) == (404, "NOT_FOUND")


# ---------------------------------------------------------------------- kopi-verify-stock
async def test_kopi_verify_stock_finds_balances_that_disagree_with_their_movements(
    test_database: TestDatabase, owner: Member, kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    menu = await kopi_menu(owner, unit)
    milk, cups = menu.items["SUSU_SAPI"], menu.items["GELAS_12OZ"]
    await seed_balance(admin_db, milk, "3000", "18")
    spilled = await kasir.client.post(WASTE, json=waste(cups, "2"), headers=key("verify-waste-0001"))
    assert spilled.status_code == 201, spilled.text
    env = cli_env(test_database)

    result = await run_cli("kopi-verify-stock", env=env)
    assert result.code == 0, result.output
    assert result.report == {
        "command": "kopi-verify-stock",
        "ok": True,
        "items_checked": 6,
        "mismatched_item_ids": [],
    }
    assert (urlsplit(test_database.app_url).password or "?") not in result.output

    # A balance changed by hand no longer matches the sum of its movements.
    await admin_db.execute(
        "UPDATE app.kopi_stock_balances SET on_hand = on_hand + 1 WHERE item_id = $1", uuid.UUID(milk)
    )
    result = await run_cli("kopi-verify-stock", env=env)
    assert result.code == 1, result.output
    assert (result.report["ok"], result.report["mismatched_item_ids"]) == (False, [milk])
    await admin_db.execute(
        "UPDATE app.kopi_stock_balances SET on_hand = on_hand - 1 WHERE item_id = $1", uuid.UUID(milk)
    )
    assert (await run_cli("kopi-verify-stock", env=env)).code == 0

    # A movement whose running balance is wrong is found even when the sum agrees.
    last = (await movements(admin_db, cups))[-1]
    await admin_db.execute(
        "INSERT INTO app.kopi_stock_movements (id, business_unit_id, item_id, business_date, kind, quantity, "
        "unit_cost, value, on_hand_after, avg_after, source_type, source_id, recorded_by, created_at) "
        "VALUES ($1, $2, $3, $4, 'WASTE', -1, 0, 0, 99, 0, 'WASTE', $5, $6, now())",
        uuid.uuid4(),
        unit,
        uuid.UUID(cups),
        last["business_date"],
        uuid.uuid4(),
        kasir.user.id,
    )
    await admin_db.execute(
        "UPDATE app.kopi_stock_balances SET on_hand = on_hand - 1 WHERE item_id = $1", uuid.UUID(cups)
    )
    result = await run_cli("kopi-verify-stock", env=env)
    assert result.code == 1, result.output
    assert result.report["mismatched_item_ids"] == [cups]


async def test_the_same_waste_sent_twice_at_once_is_recorded_once(
    owner: Member, kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    ice = await create_item(owner.client, unit, "ES_KRISTAL")
    responses = await asyncio.gather(
        *(
            kasir.client.post(WASTE, json=waste(ice["id"], "2", "Mencair"), headers=key("waste-ketuk-dua"))
            for _ in range(2)
        )
    )
    assert [response.status_code for response in responses] == [201, 201], [r.text for r in responses]
    assert responses[0].json() == responses[1].json()
    assert await balance(admin_db, ice["id"]) == (Decimal("-2.000"), Decimal("0.000000"))
