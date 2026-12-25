"""KOPI BUKA TUTUP goods received (docs/phase-5/DESIGN.md sections 5.2, 5.6 and 6; IMPLEMENTATION_PLAN.md
Task 5 and Review Focus 1): purchase units, the moving average, cash paid from the drawer, typing mistakes
in the total, idempotency and who may record."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, timedelta
from decimal import Decimal

import asyncpg
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import client_events
from tests.support.creative import Member, member
from tests.support.kopi import (
    ITEMS,
    RECEIPTS,
    balance,
    business_day,
    create_item,
    create_product,
    create_supplier,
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


async def cash_rows(admin_db: asyncpg.Connection, unit: uuid.UUID) -> list[asyncpg.Record]:
    return list(
        await admin_db.fetch(
            "SELECT * FROM app.kopi_cash_movements WHERE business_unit_id = $1 ORDER BY recorded_at", unit
        )
    )


# ---------------------------------------------------------------------- purchase units and the average
async def test_milk_received_in_litres_moves_the_moving_average(
    owner: Member, kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    menu = await kopi_menu(owner, unit)
    milk = menu.items["SUSU_SAPI"]
    await seed_balance(admin_db, milk, "3000", "18")
    today = await business_day(kasir.client, unit)
    supplier = await create_supplier(owner.client, unit, "Peternakan Sapi Lembang")

    body = receipt_body(
        unit,
        [receipt_line(milk, "12", "PURCHASE", "240000")],
        received_on=today,
        supplier_id=supplier["id"],
        note="Nota 0042",
    )
    response = await kasir.client.post(RECEIPTS, json=body, headers=key("terima-susu-0001"))
    assert response.status_code == 201, response.text
    receipt = response.json()
    assert receipt["business_unit_id"] == str(unit)
    assert (receipt["supplier_id"], receipt["received_on"], receipt["business_date"]) == (
        supplier["id"],
        today,
        today,
    )
    assert (receipt["payment_source"], receipt["total"], receipt["note"]) == (
        "TRANSFER",
        "240000",
        "Nota 0042",
    )
    assert receipt["cash_movement_id"] is None
    assert receipt["recorded_by"] == str(kasir.user.id)
    assert receipt["lines"] == [
        {
            "line_no": 1,
            "item_id": milk,
            "item_code": "SUSU_SAPI",
            "item_name": "Susu Sapi",
            "entered_quantity": "12.000",
            "entered_in": "PURCHASE",
            "base_quantity": "12000.000",
            "total_cost": "240000",
            "unit_cost": "20.000000",
        }
    ]
    assert "avg_cost" not in receipt["lines"][0]

    assert await balance(admin_db, milk) == (Decimal("15000.000"), Decimal("19.600000"))
    received = (await movements(admin_db, milk))[-1]
    assert (received["kind"], received["source_type"], received["source_id"]) == (
        "PENERIMAAN",
        "RECEIPT",
        uuid.UUID(receipt["id"]),
    )
    assert (received["quantity"], received["unit_cost"], received["value"]) == (
        Decimal("12000.000"),
        Decimal("20.000000"),
        Decimal("240000.0000"),
    )
    assert (received["on_hand_after"], received["avg_after"]) == (Decimal("15000.000"), Decimal("19.600000"))
    assert (received["business_date"], received["recorded_by"]) == (date.fromisoformat(today), kasir.user.id)
    assert await cash_rows(admin_db, unit) == []
    assert await client_events(admin_db, "kopi_receipt", receipt["id"], "kopi.receipt.recorded") == [
        (
            "kopi.receipt.recorded",
            kasir.user.id,
            {"lines": 1, "payment_source": "TRANSFER", "total": "240000"},
        )
    ]

    listed = await owner.client.get(RECEIPTS, params={"business_unit_id": str(unit)})
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()["receipts"]] == [receipt["id"]]
    assert listed.json()["truncated"] is False


async def test_a_receipt_paid_from_the_drawer_records_cash_out_the_same_business_day(
    owner: Member, kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    menu = await kopi_menu(owner, unit)
    today = await business_day(kasir.client, unit)
    yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    lines = [
        receipt_line(menu.items["SUSU_SAPI"], "12", "PURCHASE", "240000"),
        receipt_line(menu.items["GELAS_12OZ"], "50", "BASE", "40000"),
    ]
    response = await kasir.client.post(
        RECEIPTS,
        json=receipt_body(unit, lines, received_on=yesterday, payment_source="KAS_LACI"),
        headers=key("terima-laci-0001"),
    )
    assert response.status_code == 201, response.text
    receipt = response.json()
    assert (receipt["received_on"], receipt["business_date"], receipt["total"]) == (
        yesterday,
        today,
        "280000",
    )
    [cash] = await cash_rows(admin_db, unit)
    assert receipt["cash_movement_id"] == str(cash["id"])
    assert (cash["kind"], cash["amount"], cash["reason"], cash["status"]) == (
        "KAS_KELUAR",
        Decimal("280000.00"),
        "Pembelian barang",
        "TERCATAT",
    )
    assert (cash["source_type"], cash["source_id"], cash["business_date"]) == (
        "RECEIPT",
        uuid.UUID(receipt["id"]),
        date.fromisoformat(today),
    )
    assert (cash["recorded_by"], cash["idempotency_key"]) == (kasir.user.id, None)
    assert await client_events(admin_db, "kopi_cash_movement", cash["id"], "kopi.cash.recorded") == [
        (
            "kopi.cash.recorded",
            kasir.user.id,
            {"kind": "KAS_KELUAR", "amount": "280000", "source_type": "RECEIPT"},
        )
    ]
    # A free delivery (total 0) from the drawer moves no cash.
    free = await kasir.client.post(
        RECEIPTS,
        json=receipt_body(
            unit,
            [receipt_line(menu.items["GELAS_16OZ"], "10", "BASE", "0")],
            received_on=today,
            payment_source="KAS_LACI",
        ),
        headers=key("terima-laci-0002"),
    )
    assert free.status_code == 201, free.text
    assert free.json()["cash_movement_id"] is None
    assert free.json()["lines"][0]["unit_cost"] == "0.000000"
    assert len(await cash_rows(admin_db, unit)) == 1


# ---------------------------------------------------------------------- Review Focus 1
async def test_a_mistyped_total_is_flagged_in_the_preview_but_may_still_be_recorded(
    owner: Member, kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    menu = await kopi_menu(owner, unit)
    milk = menu.items["SUSU_SAPI"]
    await seed_balance(admin_db, milk, "3000", "18")
    today = await business_day(kasir.client, unit)
    typo = receipt_body(unit, [receipt_line(milk, "12", "PURCHASE", "2400000")], received_on=today)

    preview = await kasir.client.post(f"{RECEIPTS}/preview", json=typo)
    assert preview.status_code == 200, preview.text
    assert preview.json() == {
        "total": "2400000",
        "lines": [
            {
                "line_no": 1,
                "item_id": milk,
                "base_quantity": "12000.000",
                "unit_cost": "200.000000",
                "avg_cost": None,
                "cost_jump": True,
            }
        ],
    }
    seen_by_owner = await owner.client.post(f"{RECEIPTS}/preview", json=typo)
    assert seen_by_owner.json()["lines"][0]["avg_cost"] == "18.000000"
    honest = receipt_body(unit, [receipt_line(milk, "12", "PURCHASE", "240000")], received_on=today)
    assert (await kasir.client.post(f"{RECEIPTS}/preview", json=honest)).json()["lines"][0][
        "cost_jump"
    ] is False
    too_cheap = receipt_body(unit, [receipt_line(milk, "12", "PURCHASE", "24000")], received_on=today)
    assert (await kasir.client.post(f"{RECEIPTS}/preview", json=too_cheap)).json()["lines"][0][
        "cost_jump"
    ] is True
    # A first delivery has no average to compare with.
    first = receipt_body(
        unit, [receipt_line(menu.items["KOPI"], "1000", "BASE", "250000")], received_on=today
    )
    assert (await kasir.client.post(f"{RECEIPTS}/preview", json=first)).json()["lines"][0][
        "cost_jump"
    ] is False
    # The preview records nothing; the person may still record the typed total.
    assert len(await movements(admin_db, milk)) == 1
    recorded = await kasir.client.post(RECEIPTS, json=typo, headers=key("terima-salah-0001"))
    assert recorded.status_code == 201, recorded.text
    assert await balance(admin_db, milk) == (Decimal("15000.000"), Decimal("163.600000"))


# ---------------------------------------------------------------------- idempotency
async def test_the_same_key_records_one_receipt_and_another_body_with_it_is_refused(
    owner: Member, kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    menu = await kopi_menu(owner, unit)
    cups = menu.items["GELAS_12OZ"]
    today = await business_day(kasir.client, unit)
    body = receipt_body(
        unit, [receipt_line(cups, "100", "BASE", "80000")], received_on=today, payment_source="KAS_LACI"
    )
    first = await kasir.client.post(RECEIPTS, json=body, headers=key("terima-gelas-0001"))
    again = await kasir.client.post(RECEIPTS, json=body, headers=key("terima-gelas-0001"))
    assert (first.status_code, again.status_code) == (201, 201)
    assert again.json() == first.json()
    assert await balance(admin_db, cups) == (Decimal("100.000"), Decimal("800.000000"))
    assert len(await movements(admin_db, cups)) == 1
    assert len(await cash_rows(admin_db, unit)) == 1

    changed = receipt_body(unit, [receipt_line(cups, "100", "BASE", "90000")], received_on=today)
    reused = await kasir.client.post(RECEIPTS, json=changed, headers=key("terima-gelas-0001"))
    assert error_of(reused) == (409, "IDEMPOTENCY_KEY_REUSED")
    # Keys belong to the person who used them.
    owners = await owner.client.post(RECEIPTS, json=body, headers=key("terima-gelas-0001"))
    assert owners.status_code == 201, owners.text
    assert owners.json()["id"] != first.json()["id"]
    assert await balance(admin_db, cups) == (Decimal("200.000"), Decimal("800.000000"))
    for bad in ({}, key("short"), key("bad key with spaces")):
        assert error_of(await kasir.client.post(RECEIPTS, json=body, headers=bad))[0] == 400


# ---------------------------------------------------------------------- validation
async def test_a_receipt_is_validated_before_anything_is_recorded(
    owner: Member, kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    menu = await kopi_menu(owner, unit)
    today = date.fromisoformat(await business_day(kasir.client, unit))
    kopi, milk = menu.items["KOPI"], menu.items["SUSU_SAPI"]
    old = await create_item(owner.client, unit, "GULA_PASIR")
    archived = await owner.client.patch(
        f"{ITEMS}/{old['id']}", json={"expected_version": old["version"], "status": "ARCHIVED"}
    )
    assert archived.status_code == 200, archived.text
    tea = await create_item(owner.client, unit, "TEH")

    async def refused(body: dict[str, object]) -> list[tuple[str, str]]:
        return field_errors(await kasir.client.post(RECEIPTS, json=body, headers=key(f"k-{uuid.uuid4()}")))

    def body(lines: list[dict[str, str]], received_on: date = today, **extra: object) -> dict[str, object]:
        return receipt_body(unit, lines, received_on=received_on.isoformat(), **extra)

    assert await refused(body([receipt_line(kopi, "1", "PURCHASE", "250000")])) == [
        ("lines[0].entered_in", "no_purchase_unit")
    ]
    assert await refused(body([receipt_line(kopi, "1000", "BASE", "1")], today + timedelta(days=1))) == [
        ("received_on", "out_of_range")
    ]
    assert await refused(body([receipt_line(kopi, "1000", "BASE", "1")], today - timedelta(days=31))) == [
        ("received_on", "out_of_range")
    ]
    assert await refused(
        body([receipt_line(kopi, "1000", "BASE", "1"), receipt_line(kopi, "5", "BASE", "1")])
    ) == [("lines[1].item_id", "duplicate")]
    assert await refused(body([receipt_line(str(uuid.uuid4()), "1", "BASE", "1")])) == [
        ("lines[0].item_id", "unknown")
    ]
    assert await refused(body([receipt_line(old["id"], "1", "BASE", "1")])) == [
        ("lines[0].item_id", "inactive")
    ]
    assert await refused(body([receipt_line(kopi, "0", "BASE", "1")])) == [
        ("lines[0].quantity", "out_of_range")
    ]
    assert await refused(body([receipt_line(milk, "10001", "PURCHASE", "1")])) == [
        ("lines[0].quantity", "out_of_range")
    ]
    assert await refused(body([receipt_line(kopi, "1", "BASE", "1000000001")])) == [
        ("lines[0].total_cost", "out_of_range")
    ]
    assert await refused(body([receipt_line(kopi, "1", "BASE", "1")], supplier_id=str(uuid.uuid4()))) == [
        ("supplier_id", "unknown")
    ]
    assert await refused(body([receipt_line(kopi, "1", "BASE", "1")], note=f"nota {BIDI}")) == [
        ("note", "bidi_control_characters")
    ]
    for shape in (
        body([]),
        body([receipt_line(kopi, "1", "BASE", "1.5")]),
        body([receipt_line(kopi, "1", "BASE", "-1")]),
        body([receipt_line(kopi, "1", "KG", "1")]),
        body([receipt_line(kopi, "1", "BASE", "1")], payment_source="CASH"),
        body([receipt_line(tea["id"], "1", "BASE", "1")] * 51),
    ):
        response = await kasir.client.post(RECEIPTS, json=shape, headers=key(f"k-{uuid.uuid4()}"))
        assert error_of(response) == (400, "VALIDATION_FAILED"), response.text
    # Thirty days back is still allowed.
    ok = await kasir.client.post(
        RECEIPTS,
        json=body([receipt_line(kopi, "1000", "BASE", "250000")], today - timedelta(days=30)),
        headers=key("terima-lama-0001"),
    )
    assert ok.status_code == 201, ok.text
    assert await admin_db.fetchval("SELECT count(*) FROM app.kopi_purchase_receipts") == 1


# ---------------------------------------------------------------------- permissions
async def test_only_people_who_record_stock_may_receive_goods_in_the_kopi_unit(
    owner: Member,
    kasir: Member,
    finance: Member,
    marketing: Member,
    outsider: Member,
    unit: uuid.UUID,
    business_units: dict[str, uuid.UUID],
    admin_db: asyncpg.Connection,
) -> None:
    menu = await kopi_menu(owner, unit)
    today = await business_day(kasir.client, unit)
    body = receipt_body(unit, [receipt_line(menu.items["KOPI"], "1000", "BASE", "250000")], received_on=today)
    for who in (marketing, finance):
        for path in (RECEIPTS, f"{RECEIPTS}/preview"):
            response = await who.client.post(path, json=body, headers=key("terima-izin-0001"))
            assert error_of(response) == (403, "PERMISSION_DENIED"), path
        assert await last_denial(admin_db, who.user.id) == (
            "permission_denied",
            "kopi.receipt.preview",
            "kopi.inventory.record",
        )
    assert error_of(await marketing.client.get(RECEIPTS, params={"business_unit_id": str(unit)})) == (
        403,
        "PERMISSION_DENIED",
    )
    outside = await outsider.client.post(RECEIPTS, json=body, headers=key("terima-izin-0002"))
    assert error_of(outside) == (403, "SCOPE_DENIED")
    elsewhere = {**body, "business_unit_id": str(business_units["CLIENT_SERVICES"])}
    assert error_of(await owner.client.post(RECEIPTS, json=elsewhere, headers=key("terima-izin-0003"))) == (
        409,
        "NOT_A_KOPI_UNIT",
    )
    assert await admin_db.fetchval("SELECT count(*) FROM app.kopi_purchase_receipts") == 0
    assert await admin_db.fetchval("SELECT count(*) FROM app.kopi_stock_movements") == 0


# ---------------------------------------------------------------------- M1 review
async def test_finished_goods_come_in_by_production_and_are_never_received(
    owner: Member, kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    """A STOK product's PJ_ item enters stock by production only (DESIGN 5.1 #2, 18 #29; M1 review #4)."""
    await create_product(owner.client, unit, "KOPI_BOTOL_1L", kind="STOK", name="Kopi Botol 1 Liter")
    items = (await owner.client.get(ITEMS, params={"business_unit_id": str(unit)})).json()["items"]
    bottle = next(row for row in items if row["code"] == "PJ_KOPI_BOTOL_1L")
    today = await business_day(kasir.client, unit)
    body = receipt_body(unit, [receipt_line(bottle["id"], "10", "BASE", "500000")], received_on=today)
    for path in (f"{RECEIPTS}/preview", RECEIPTS):
        refused = await kasir.client.post(path, json=body, headers=key("terima-botol-01"))
        assert field_errors(refused) == [("lines[0].item_id", "produced_item")]
    assert await movements(admin_db, bottle["id"]) == []
    assert await cash_rows(admin_db, unit) == []


async def test_the_same_receipt_sent_twice_at_once_is_recorded_once(
    owner: Member, kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    menu = await kopi_menu(owner, unit)
    cups = menu.items["GELAS_12OZ"]
    today = await business_day(kasir.client, unit)
    body = receipt_body(
        unit, [receipt_line(cups, "100", "BASE", "80000")], received_on=today, payment_source="KAS_LACI"
    )
    responses = await asyncio.gather(
        *(kasir.client.post(RECEIPTS, json=body, headers=key("terima-ketuk-dua")) for _ in range(2))
    )
    assert [response.status_code for response in responses] == [201, 201], [r.text for r in responses]
    assert responses[0].json() == responses[1].json()
    assert await balance(admin_db, cups) == (Decimal("100.000"), Decimal("800.000000"))
    assert len(await cash_rows(admin_db, unit)) == 1
