"""KOPI BUKA TUTUP customers (docs/phase-5/DESIGN.md sections 5.3, 7 and 9; IMPLEMENTATION_PLAN.md Task 8):
the cashier records them, anyone who reads orders sees their names, and only ``kopi.customers.read`` sees a
phone number, which never reaches the audit log."""

from __future__ import annotations

import uuid

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import audit_text, client_events
from tests.support.creative import Member, member
from tests.support.kopi import (
    KOPI,
    SaleMenu,
    botol,
    confirmed,
    create_customer,
    create_order,
    fulfil,
    kopi_unit,
    order_body,
    pay,
    sale_menu,
)

CUSTOMERS = f"{KOPI}/customers"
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
async def finance(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "keuangan", "finance", "KOPI_RETAIL")


@pytest.fixture
async def marketing(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kopi", "marketing_operator", "KOPI_RETAIL")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    """A Sales/CS person of Client Services."""
    return await member(harness, seed_user, business_units, "luar", "sales_cs", "CLIENT_SERVICES")


async def _create(who: Member, unit: uuid.UUID, name: str, phone: str | None = None) -> dict[str, object]:
    body: dict[str, object] = {"business_unit_id": str(unit), "name": name}
    if phone is not None:
        body["phone"] = phone
    response = await who.client.post(CUSTOMERS, json=body)
    assert response.status_code == 201, response.text
    return dict(response.json())


async def test_the_cashier_records_a_customer_with_a_phone_number(kasir: Member, unit: uuid.UUID) -> None:
    customer = await _create(kasir, unit, "  Kantor Maju Jaya ", "0812-3456-7890")
    assert {key: customer[key] for key in ("business_unit_id", "name", "phone", "status", "version")} == {
        "business_unit_id": str(unit),
        "name": "Kantor Maju Jaya",
        "phone": "0812-3456-7890",
        "status": "ACTIVE",
        "version": 1,
    }
    listed = await kasir.client.get(CUSTOMERS, params={"business_unit_id": str(unit)})
    assert listed.status_code == 200, listed.text
    assert [(row["name"], row["phone"]) for row in listed.json()["items"]] == [
        ("Kantor Maju Jaya", "0812-3456-7890")
    ]


async def test_a_customer_needs_no_phone_number(kasir: Member, unit: uuid.UUID) -> None:
    customer = await _create(kasir, unit, "Bu Rina")
    assert customer["phone"] is None


async def test_finance_sees_the_name_but_never_the_phone_number(
    kasir: Member, finance: Member, owner: Member, unit: uuid.UUID
) -> None:
    await _create(kasir, unit, "Pak Budi", "+62 812 1111 2222")
    seen = await finance.client.get(CUSTOMERS, params={"business_unit_id": str(unit)})
    assert seen.status_code == 200, seen.text
    assert [(row["name"], row["phone"]) for row in seen.json()["items"]] == [("Pak Budi", None)]
    by_owner = await owner.client.get(CUSTOMERS, params={"business_unit_id": str(unit)})
    assert [row["phone"] for row in by_owner.json()["items"]] == ["+62 812 1111 2222"]


async def test_finance_cannot_record_a_customer(
    finance: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    response = await finance.client.post(CUSTOMERS, json={"business_unit_id": str(unit), "name": "Pak Budi"})
    assert error_of(response) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, finance.user.id) == (
        "permission_denied",
        "kopi.customer.create",
        "kopi.orders.manage",
    )


async def test_marketing_cannot_list_customers(
    kasir: Member, marketing: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    await _create(kasir, unit, "Pak Budi", "0812345678")
    response = await marketing.client.get(CUSTOMERS, params={"business_unit_id": str(unit)})
    assert error_of(response) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, marketing.user.id) == (
        "permission_denied",
        "kopi.customer.list",
        "kopi.orders.read",
    )
    assert "0812345678" not in response.text
    assert "Budi" not in response.text


async def test_the_list_finds_customers_by_name_and_status(kasir: Member, unit: uuid.UUID) -> None:
    budi = await _create(kasir, unit, "Pak Budi")
    await _create(kasir, unit, "Bu Rina")
    await _create(kasir, unit, "Budiman 50%")
    archived = await kasir.client.post(f"{CUSTOMERS}/{budi['id']}/archive")
    assert archived.status_code == 200, archived.text

    async def names(**params: str) -> list[str]:
        response = await kasir.client.get(CUSTOMERS, params={"business_unit_id": str(unit), **params})
        assert response.status_code == 200, response.text
        return [row["name"] for row in response.json()["items"]]

    assert await names() == ["Bu Rina", "Budiman 50%", "Pak Budi"]
    assert await names(q="budi") == ["Budiman 50%", "Pak Budi"]
    assert await names(q="50%") == ["Budiman 50%"]
    assert await names(q="_") == []  # a LIKE wildcard is searched as itself
    assert await names(status="ACTIVE") == ["Bu Rina", "Budiman 50%"]
    assert await names(status="ARCHIVED", q="pak") == ["Pak Budi"]


async def test_archiving_a_customer_is_audited_by_id_only(
    kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    customer = await _create(kasir, unit, "Pelanggan Rahasia", "081299998888")
    archived = await kasir.client.post(f"{CUSTOMERS}/{customer['id']}/archive")
    assert archived.status_code == 200, archived.text
    assert (archived.json()["status"], archived.json()["version"]) == ("ARCHIVED", 2)
    again = await kasir.client.post(f"{CUSTOMERS}/{customer['id']}/archive")  # a retried click
    assert (again.status_code, again.json()["version"]) == (200, 2)
    events = await client_events(
        admin_db, "kopi_customer", customer["id"], "kopi.customer.created", "kopi.customer.archived"
    )
    assert [(action, actor) for action, actor, _ in events] == [
        ("kopi.customer.created", kasir.user.id),
        ("kopi.customer.archived", kasir.user.id),
    ]
    text = await audit_text(admin_db)
    assert "Rahasia" not in text
    assert "081299998888" not in text


@pytest.mark.parametrize(
    ("phone", "code"),
    [("0812;DROP", "invalid_phone"), ("12345", "invalid_phone"), ("0812\u202e3456", "invalid_phone")],
)
async def test_a_malformed_phone_number_is_refused(
    kasir: Member, unit: uuid.UUID, phone: str, code: str, admin_db: asyncpg.Connection
) -> None:
    response = await kasir.client.post(
        CUSTOMERS, json={"business_unit_id": str(unit), "name": "Pak Budi", "phone": phone}
    )
    assert error_of(response) == (400, "VALIDATION_FAILED")
    assert field_errors(response) == [("phone", code)]
    assert await admin_db.fetchval("SELECT count(*) FROM app.kopi_customers") == 0


async def test_a_name_with_hidden_characters_is_refused(kasir: Member, unit: uuid.UUID) -> None:
    response = await kasir.client.post(
        CUSTOMERS, json={"business_unit_id": str(unit), "name": f"Pak {BIDI}Budi"}
    )
    assert error_of(response) == (400, "VALIDATION_FAILED")
    assert [field for field, _ in field_errors(response)] == ["name"]


async def test_customers_belong_to_the_kopi_unit_only(
    owner: Member, kasir: Member, outsider: Member, unit: uuid.UUID, business_units: dict[str, uuid.UUID]
) -> None:
    elsewhere = await owner.client.post(
        CUSTOMERS, json={"business_unit_id": str(business_units["CLIENT_SERVICES"]), "name": "Pak Budi"}
    )
    assert error_of(elsewhere) == (409, "NOT_A_KOPI_UNIT")
    customer = await _create(kasir, unit, "Pak Budi")
    archive = await outsider.client.post(f"{CUSTOMERS}/{customer['id']}/archive")
    assert error_of(archive) == (404, "NOT_FOUND")
    unknown = await kasir.client.post(f"{CUSTOMERS}/{uuid.uuid4()}/archive")
    assert error_of(unknown) == (404, "NOT_FOUND")


# ---------------------------------------------------------------------- what a customer bought and still owes
@pytest.fixture
async def menu(owner: Member, unit: uuid.UUID, admin_db: asyncpg.Connection) -> SaleMenu:
    return await sale_menu(owner, unit, admin_db)


async def _row(who: Member, unit: uuid.UUID, customer_id: object) -> dict[str, object]:
    listed = await who.client.get(CUSTOMERS, params={"business_unit_id": str(unit)})
    assert listed.status_code == 200, listed.text
    return next(dict(row) for row in listed.json()["items"] if row["id"] == customer_id)


async def test_a_customer_owes_what_was_handed_over_and_not_paid(
    kasir: Member, finance: Member, menu: SaleMenu, unit: uuid.UUID
) -> None:
    office = await create_customer(kasir.client, unit, "Kantor Pak Dedi")
    await create_customer(kasir.client, unit, "Bu Rina")
    first = await confirmed(
        kasir.client,
        await create_order(
            kasir.client, order_body(unit, menu.langsung, botol(menu), customer_id=office["id"])
        ),
        "85000",
        "pelanggan-utang-01",
    )
    # Confirmed and not handed over yet: an order in the making is no debt.
    assert (await _row(kasir, unit, office["id"]))["owed"] == "0.00"
    await pay(kasir.client, first, "TUNAI", "25000", "pelanggan-utang-01")
    await fulfil(kasir.client, first, pay_later=True, customer_id=office["id"])
    row = await _row(kasir, unit, office["id"])
    assert (row["owed"], row["unpaid_orders"]) == ("60000.00", 1)

    detail = await finance.client.get(f"{CUSTOMERS}/{office['id']}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert (body["name"], body["phone"], body["owed"], body["unpaid_orders"]) == (
        "Kantor Pak Dedi",
        None,
        "60000.00",
        1,
    )
    assert [
        (row["number"], row["total"], row["remaining"], row["payment_status"]) for row in body["orders"]
    ] == [(first["number"], "85000.00", "60000.00", "BELUM_BAYAR")]
    assert body["more_orders"] is False

    owing = await kasir.client.get(CUSTOMERS, params={"business_unit_id": str(unit), "owing": "true"})
    assert [row["name"] for row in owing.json()["items"]] == ["Kantor Pak Dedi"]

    await pay(kasir.client, first, "TUNAI", "60000", "pelanggan-utang-02")
    row = await _row(kasir, unit, office["id"])
    assert (row["owed"], row["unpaid_orders"]) == ("0.00", 0)
    owing = await kasir.client.get(CUSTOMERS, params={"business_unit_id": str(unit), "owing": "true"})
    assert owing.json()["items"] == []


async def test_an_order_of_a_marketplace_is_no_debt_of_its_customer(
    kasir: Member, menu: SaleMenu, unit: uuid.UUID
) -> None:
    buyer = await create_customer(kasir.client, unit, "Pembeli aplikasi")
    order = await create_order(
        kasir.client, order_body(unit, menu.pesan_antar, botol(menu), customer_id=buyer["id"])
    )
    sold = await confirmed(kasir.client, order, "85000", "pelanggan-marketplace-01")
    await fulfil(kasir.client, sold)
    row = await _row(kasir, unit, buyer["id"])
    assert (row["owed"], row["unpaid_orders"]) == ("0.00", 0)
    detail = await kasir.client.get(f"{CUSTOMERS}/{buyer['id']}")
    assert [(row["number"], row["remaining"]) for row in detail.json()["orders"]] == [(sold["number"], None)]


async def test_a_customer_is_read_only_with_the_right_to_read_orders_of_the_unit(
    kasir: Member, marketing: Member, outsider: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    customer = await _create(kasir, unit, "Pak Budi", "0812345678")
    own = await kasir.client.get(f"{CUSTOMERS}/{customer['id']}")
    assert (own.status_code, own.json()["phone"], own.json()["orders"]) == (200, "0812345678", [])
    refused = await marketing.client.get(f"{CUSTOMERS}/{customer['id']}")
    assert error_of(refused) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, marketing.user.id) == (
        "permission_denied",
        "kopi.customer.read",
        "kopi.orders.read",
    )
    assert "Budi" not in refused.text
    assert error_of(await outsider.client.get(f"{CUSTOMERS}/{customer['id']}")) == (404, "NOT_FOUND")
    assert error_of(await kasir.client.get(f"{CUSTOMERS}/{uuid.uuid4()}")) == (404, "NOT_FOUND")


# ---------------------------------------------------------------------- corrections (docs/phase-10/DESIGN.md)
async def _change(who: Member, customer: dict[str, object], **changes: object) -> httpx.Response:
    body = {"expected_version": customer["version"], **changes}
    return await who.client.patch(f"{CUSTOMERS}/{customer['id']}", json=body)


async def test_the_cashier_corrects_a_name_and_a_number(
    kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    customer = await _create(kasir, unit, "Bu Rian", "0812-0000-1111")
    named = await _change(kasir, customer, name=" Bu Rina ")
    assert named.status_code == 200, named.text
    assert (named.json()["name"], named.json()["phone"], named.json()["version"]) == (
        "Bu Rina",
        "0812-0000-1111",
        2,
    )
    removed = await _change(kasir, named.json(), phone=None)
    assert (removed.json()["name"], removed.json()["phone"], removed.json()["version"]) == (
        "Bu Rina",
        None,
        3,
    )
    same = await _change(kasir, removed.json(), name="Bu Rina")
    assert same.json()["version"] == 3
    events = await client_events(admin_db, "kopi_customer", str(customer["id"]), "kopi.customer.updated")
    assert [event[2] for event in events] == [
        {"changed": ["name"], "version": 2},
        {"changed": ["phone"], "version": 3},
    ]
    audit = await audit_text(admin_db)
    assert "Rina" not in audit
    assert "0000-1111" not in audit
    assert "00001111" not in audit


async def test_somebody_who_was_archived_can_still_be_corrected(kasir: Member, unit: uuid.UUID) -> None:
    """Whoever asks that a wrong name or number is put right has that right, also after the last order."""
    customer = await _create(kasir, unit, "Bu Rina", "0812-0000-1111")
    archived = (await kasir.client.post(f"{CUSTOMERS}/{customer['id']}/archive")).json()
    corrected = await _change(kasir, archived, name="Bu Rani", phone="0812-0000-2222")
    assert corrected.status_code == 200, corrected.text
    after = corrected.json()
    assert (after["name"], after["status"], after["erased"]) == ("Bu Rani", "ARCHIVED", False)


async def test_a_correction_that_cannot_be_is_refused(kasir: Member, owner: Member, unit: uuid.UUID) -> None:
    customer = await _create(kasir, unit, "Bu Rina", "0812-0000-1111")
    assert field_errors(await _change(kasir, customer)) == [("body", "no_changes")]
    assert field_errors(await _change(kasir, customer, name=None)) == [("name", "null_not_allowed")]
    assert field_errors(await _change(kasir, customer, phone="bukan nomor")) == [("phone", "invalid_phone")]
    assert (await _change(kasir, customer, status="ACTIVE")).status_code == 400
    assert (await _change(kasir, customer, name="Bu Rini")).status_code == 200
    assert error_of(await _change(owner, customer, name="Bu Rani")) == (409, "VERSION_CONFLICT")


async def test_who_may_not_record_a_customer_may_not_correct_one(
    kasir: Member, finance: Member, outsider: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    customer = await _create(kasir, unit, "Bu Rina", "0812-0000-1111")
    assert error_of(await _change(finance, customer, name="Bu Rini")) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, finance.user.id) == (
        "permission_denied",
        "kopi.customer.update",
        "kopi.orders.manage",
    )
    assert error_of(await _change(outsider, customer, name="Bu Rini")) == (404, "NOT_FOUND")
