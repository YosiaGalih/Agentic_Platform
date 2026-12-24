"""Payments of kopi orders (docs/phase-5/DESIGN.md section 5.4; IMPLEMENTATION_PLAN.md Task 10): recorded
by Sales/CS on a confirmed or finished order, split across methods, never past the total, reversed (never
edited); the order's payment status comes from SQL."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import client_events
from tests.support.creative import Member, member
from tests.support.kopi import (
    KOPI,
    ORDERS,
    SaleMenu,
    botol,
    business_day,
    confirmed,
    create_customer,
    create_order,
    get_order,
    key,
    order_body,
    sale_menu,
    susu,
)

PAYMENTS = f"{KOPI}/payments"
UNPAID = {"received": "0", "refunded": "0", "remaining": "151000", "refundable": "0", "status": "BELUM_BAYAR"}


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
    return await member(harness, seed_user, business_units, "luar", "finance", "CLIENT_SERVICES")


@pytest.fixture
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "KOPI_RETAIL")


@pytest.fixture
async def menu(owner: Member, unit: uuid.UUID, admin_db: asyncpg.Connection) -> SaleMenu:
    return await sale_menu(owner, unit, admin_db)


def payment_body(method: str, amount: str, reference: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"method": method, "amount": amount}
    if reference is not None:
        body["reference"] = reference
    return body


async def pay(
    http: httpx.AsyncClient,
    order: dict[str, Any],
    method: str,
    amount: str,
    idempotency_key: str,
    reference: str | None = None,
) -> httpx.Response:
    return await http.post(
        f"{ORDERS}/{order['id']}/payments",
        json=payment_body(method, amount, reference),
        headers=key(idempotency_key),
    )


async def paid(
    http: httpx.AsyncClient,
    order: dict[str, Any],
    method: str,
    amount: str,
    idempotency_key: str,
    reference: str | None = None,
) -> dict[str, Any]:
    response = await pay(http, order, method, amount, idempotency_key, reference)
    assert response.status_code == 201, response.text
    return dict(response.json())


async def reverse(http: httpx.AsyncClient, payment_id: str, reason: str = "Salah catat") -> httpx.Response:
    return await http.post(f"{PAYMENTS}/{payment_id}/reverse", json={"reason": reason})


async def direct_order(kasir: Member, menu: SaleMenu, confirm_key: str) -> dict[str, Any]:
    """2 x Kopi Susu (Besar, Es, Oat) + Kopi Botol 1L at the counter: 151000, confirmed."""
    draft = await create_order(kasir.client, order_body(menu.unit, menu.langsung, susu(menu), botol(menu)))
    return await confirmed(kasir.client, draft, "151000", confirm_key)


async def payment_rows(admin_db: asyncpg.Connection, order_id: str) -> list[Any]:
    return list(
        await admin_db.fetch(
            "SELECT method, amount, reference, status FROM app.kopi_payments WHERE order_id = $1 "
            "ORDER BY recorded_at, id",
            uuid.UUID(order_id),
        )
    )


async def test_a_split_payment_settles_the_order(
    kasir: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    order = await direct_order(kasir, menu, "konfirmasi-bayar-01")
    assert (order["money"], order["payments"]) == (UNPAID, [])
    today = await business_day(kasir.client, menu.unit)

    first = await paid(kasir.client, order, "TUNAI", "100000", "bayar-tunai-01")
    assert first["money"] == {
        "received": "100000",
        "refunded": "0",
        "remaining": "51000",
        "refundable": "100000",
        "status": "BELUM_BAYAR",
    }
    settled = await paid(kasir.client, order, "QRIS", "51000", "bayar-qris-01", reference="QR-2026-0001")
    assert settled["money"] == {
        "received": "151000",
        "refunded": "0",
        "remaining": "0",
        "refundable": "151000",
        "status": "LUNAS",
    }
    assert [
        (p["method"], p["amount"], p["reference"], p["status"], p["business_date"], p["recorded_by"])
        for p in settled["payments"]
    ] == [
        ("TUNAI", "100000", None, "TERCATAT", today, str(kasir.user.id)),
        ("QRIS", "51000", "QR-2026-0001", "TERCATAT", today, str(kasir.user.id)),
    ]
    assert (await get_order(kasir.client, order))["money"]["status"] == "LUNAS"
    listed = await kasir.client.get(f"{ORDERS}/{order['id']}/payments")
    assert listed.status_code == 200, listed.text
    assert [p["id"] for p in listed.json()["payments"]] == [p["id"] for p in settled["payments"]]

    over = await pay(kasir.client, order, "TUNAI", "1", "bayar-lebih-01")
    assert error_of(over) == (409, "OVERPAYMENT")
    assert over.json()["details"] == {"remaining": ["0"]}
    assert field_errors(await pay(kasir.client, order, "QRIS", "1", "bayar-qris-02")) == [
        ("reference", "required")
    ]
    assert field_errors(await pay(kasir.client, order, "TRANSFER", "1", "bayar-transfer-01")) == [
        ("reference", "required")
    ]
    assert len(await payment_rows(admin_db, order["id"])) == 2

    payment_id = settled["payments"][0]["id"]
    [(_, actor, metadata)] = await client_events(
        admin_db, "kopi_payment", payment_id, "kopi.payment.recorded"
    )
    assert (actor, metadata) == (
        kasir.user.id,
        {"order_id": order["id"], "method": "TUNAI", "amount": "100000"},
    )


async def test_an_overpayment_names_what_is_left(kasir: Member, menu: SaleMenu) -> None:
    order = await direct_order(kasir, menu, "konfirmasi-bayar-02")
    await paid(kasir.client, order, "TUNAI", "100000", "bayar-sisa-01")
    over = await pay(kasir.client, order, "TUNAI", "60000", "bayar-sisa-02")
    assert error_of(over) == (409, "OVERPAYMENT")
    assert over.json()["details"] == {"remaining": ["51000"]}


async def test_marketplace_money_comes_only_through_a_marketplace_channel(
    kasir: Member, menu: SaleMenu
) -> None:
    counter = await direct_order(kasir, menu, "konfirmasi-bayar-03")
    assert error_of(await pay(kasir.client, counter, "MARKETPLACE", "151000", "bayar-mp-01")) == (
        409,
        "METHOD_NOT_FOR_CHANNEL",
    )
    online = await create_order(kasir.client, order_body(menu.unit, menu.pesan_antar, botol(menu)))
    online = await confirmed(kasir.client, online, "85000", "konfirmasi-bayar-04")
    for method, reference in (("TUNAI", None), ("QRIS", "QR-1"), ("TRANSFER", "TRF-1")):
        assert error_of(
            await pay(kasir.client, online, method, "85000", f"bayar-mp-{method}", reference)
        ) == (
            409,
            "METHOD_NOT_FOR_CHANNEL",
        )
    settled = await paid(kasir.client, online, "MARKETPLACE", "85000", "bayar-mp-02")
    assert settled["money"]["status"] == "LUNAS"


async def test_only_a_confirmed_or_finished_order_takes_money(kasir: Member, menu: SaleMenu) -> None:
    draft = await create_order(kasir.client, order_body(menu.unit, menu.langsung, botol(menu)))
    assert error_of(await pay(kasir.client, draft, "TUNAI", "85000", "bayar-draf-01")) == (
        409,
        "ORDER_NOT_PAYABLE",
    )
    order = await confirmed(kasir.client, draft, "85000", "konfirmasi-bayar-05")
    cancelled = await kasir.client.post(
        f"{ORDERS}/{order['id']}/cancel", json={"reason": "Batal", "stock": "BELUM_DIBUAT"}
    )
    assert cancelled.status_code == 200, cancelled.text
    assert error_of(await pay(kasir.client, order, "TUNAI", "85000", "bayar-batal-01")) == (
        409,
        "ORDER_NOT_PAYABLE",
    )

    # An office order finished on "pay later" is paid the next time someone comes by.
    later = await confirmed(
        kasir.client,
        await create_order(kasir.client, order_body(menu.unit, menu.langsung, botol(menu))),
        "85000",
        "konfirmasi-bayar-06",
    )
    customer = await create_customer(kasir.client, menu.unit, "Kantor Pak Dedi")
    finished = await kasir.client.post(
        f"{ORDERS}/{later['id']}/fulfil", json={"pay_later": True, "customer_id": customer["id"]}
    )
    assert finished.status_code == 200, finished.text
    assert finished.json()["money"]["status"] == "BELUM_BAYAR"
    settled = await paid(kasir.client, later, "TRANSFER", "85000", "bayar-nanti-01", reference="TRF-0099")
    assert (settled["status"], settled["money"]["status"]) == ("SELESAI", "LUNAS")


async def test_a_paid_direct_order_finishes(kasir: Member, menu: SaleMenu) -> None:
    order = await direct_order(kasir, menu, "konfirmasi-bayar-07")
    await paid(kasir.client, order, "TUNAI", "100000", "bayar-selesai-01")
    assert error_of(await kasir.client.post(f"{ORDERS}/{order['id']}/fulfil", json={})) == (
        409,
        "UNPAID_ORDER",
    )
    await paid(kasir.client, order, "QRIS", "51000", "bayar-selesai-02", reference="QR-0002")
    finished = await kasir.client.post(f"{ORDERS}/{order['id']}/fulfil", json={})
    assert finished.status_code == 200, finished.text
    assert (finished.json()["status"], finished.json()["pay_later"], finished.json()["money"]["status"]) == (
        "SELESAI",
        False,
        "LUNAS",
    )
    # Money is still recorded against a finished order that is fully paid: nothing more fits.
    assert error_of(await pay(kasir.client, order, "TUNAI", "1", "bayar-selesai-03")) == (409, "OVERPAYMENT")


async def test_one_key_records_one_payment(
    kasir: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    order = await direct_order(kasir, menu, "konfirmasi-bayar-08")
    results = await asyncio.gather(
        pay(kasir.client, order, "TUNAI", "151000", "bayar-ganda-01"),
        pay(kasir.client, order, "TUNAI", "151000", "bayar-ganda-01"),
    )
    assert [result.status_code for result in results] == [201, 201], [r.text for r in results]
    assert {p["id"] for r in results for p in r.json()["payments"]} == {
        results[0].json()["payments"][0]["id"]
    }
    again = await pay(kasir.client, order, "TUNAI", "151000", "bayar-ganda-01")
    assert again.status_code == 201, again.text
    assert again.json()["money"]["received"] == "151000"
    assert error_of(await pay(kasir.client, order, "TUNAI", "100000", "bayar-ganda-01")) == (
        409,
        "IDEMPOTENCY_KEY_REUSED",
    )
    assert [(row["method"], row["amount"]) for row in await payment_rows(admin_db, order["id"])] == [
        ("TUNAI", 151000)
    ]


async def test_two_payments_racing_past_the_total_record_one(
    kasir: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    order = await direct_order(kasir, menu, "konfirmasi-bayar-09")
    results = await asyncio.gather(
        pay(kasir.client, order, "TUNAI", "100000", "bayar-balapan-a"),
        pay(kasir.client, order, "TUNAI", "100000", "bayar-balapan-b"),
    )
    assert sorted(error_of(r) if r.status_code != 201 else (201, "") for r in results) == [
        (201, ""),
        (409, "OVERPAYMENT"),
    ]
    assert len(await payment_rows(admin_db, order["id"])) == 1
    assert (await get_order(kasir.client, order))["money"]["received"] == "100000"


async def test_a_reversed_payment_no_longer_counts(
    kasir: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    order = await direct_order(kasir, menu, "konfirmasi-bayar-10")
    settled = await paid(kasir.client, order, "TUNAI", "151000", "bayar-balik-01")
    payment_id = settled["payments"][0]["id"]
    assert field_errors(
        await kasir.client.post(f"{PAYMENTS}/{payment_id}/reverse", json={"reason": " "})
    ) == [("reason", "too_short")]
    reversed_ = await reverse(kasir.client, payment_id, "Uang palsu ditolak")
    assert reversed_.status_code == 200, reversed_.text
    assert reversed_.json()["money"] == UNPAID
    [payment] = reversed_.json()["payments"]
    assert (payment["status"], payment["reversed_by"], payment["reverse_reason"]) == (
        "DIBALIK",
        str(kasir.user.id),
        "Uang palsu ditolak",
    )
    assert payment["reversed_at"] is not None
    assert error_of(await reverse(kasir.client, payment_id)) == (409, "PAYMENT_NOT_REVERSIBLE")
    [(_, actor, metadata)] = await client_events(
        admin_db, "kopi_payment", payment_id, "kopi.payment.reversed"
    )
    assert (actor, metadata) == (
        kasir.user.id,
        {"order_id": order["id"], "method": "TUNAI", "amount": "151000"},
    )
    # The amount comes back to be paid again, correctly this time.
    again = await paid(kasir.client, order, "TUNAI", "151000", "bayar-balik-02")
    assert again["money"]["status"] == "LUNAS"
    assert [(row["status"], row["amount"]) for row in await payment_rows(admin_db, order["id"])] == [
        ("DIBALIK", 151000),
        ("TERCATAT", 151000),
    ]


async def test_an_order_with_payments_is_not_cancelled(kasir: Member, menu: SaleMenu) -> None:
    order = await direct_order(kasir, menu, "konfirmasi-bayar-11")
    settled = await paid(kasir.client, order, "TUNAI", "100000", "bayar-batal-02")
    cancel = {"reason": "Pelanggan pergi", "stock": "BELUM_DIBUAT"}
    assert error_of(await kasir.client.post(f"{ORDERS}/{order['id']}/cancel", json=cancel)) == (
        409,
        "ORDER_HAS_PAYMENTS",
    )
    assert (await reverse(kasir.client, settled["payments"][0]["id"], "Uang dikembalikan")).status_code == 200
    cancelled = await kasir.client.post(f"{ORDERS}/{order['id']}/cancel", json=cancel)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "DIBATALKAN"


async def test_who_records_and_reverses_payments(
    kasir: Member,
    finance: Member,
    outsider: Member,
    creative: Member,
    menu: SaleMenu,
    admin_db: asyncpg.Connection,
) -> None:
    order = await direct_order(kasir, menu, "konfirmasi-bayar-12")
    settled = await paid(kasir.client, order, "TUNAI", "151000", "bayar-izin-01")
    payment_id = settled["payments"][0]["id"]

    # Finance reads the money but does not take it at the counter.
    listed = await finance.client.get(f"{ORDERS}/{order['id']}/payments")
    assert listed.status_code == 200, listed.text
    assert error_of(await pay(finance.client, order, "TUNAI", "1", "bayar-izin-02")) == (
        403,
        "PERMISSION_DENIED",
    )
    assert await last_denial(admin_db, finance.user.id) == (
        "permission_denied",
        "kopi.payment.record",
        "kopi.orders.manage",
    )
    assert error_of(await reverse(finance.client, payment_id)) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, finance.user.id) == (
        "permission_denied",
        "kopi.payment.reverse",
        "kopi.orders.manage",
    )
    # Another unit's people do not see the order or the payment; without any Kopi permission it is a 403.
    for response in (
        await pay(outsider.client, order, "TUNAI", "1", "bayar-izin-03"),
        await reverse(outsider.client, payment_id),
        await outsider.client.get(f"{ORDERS}/{order['id']}/payments"),
    ):
        assert error_of(response) == (404, "NOT_FOUND")
    assert error_of(await pay(creative.client, order, "TUNAI", "1", "bayar-izin-04")) == (
        403,
        "PERMISSION_DENIED",
    )
    assert [row["status"] for row in await payment_rows(admin_db, order["id"])] == ["TERCATAT"]


async def test_a_payment_command_needs_a_valid_idempotency_key(kasir: Member, menu: SaleMenu) -> None:
    order = await direct_order(kasir, menu, "konfirmasi-bayar-13")
    missing = await kasir.client.post(f"{ORDERS}/{order['id']}/payments", json=payment_body("TUNAI", "1"))
    assert error_of(missing) == (400, "VALIDATION_FAILED")
    for amount in ("0", "-5", "1.5"):
        assert error_of(await pay(kasir.client, order, "TUNAI", amount, f"bayar-jumlah-{amount}")) == (
            400,
            "VALIDATION_FAILED",
        )
    too_long = await pay(kasir.client, order, "QRIS", "1", "bayar-ref-01", reference="Q" * 65)
    assert error_of(too_long) == (400, "VALIDATION_FAILED")
