"""Refunds of kopi orders (docs/phase-5/DESIGN.md section 5.5; IMPLEMENTATION_PLAN.md Task 10): asked for by
Sales/CS or Finance up to the money received, approved by the Owner with step-up before the money leaves, then
recorded as paid out (a transfer names its bank reference) or cancelled. Stock never changes."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import client_events, stale
from tests.support.creative import Member, member
from tests.support.kopi import (
    KOPI,
    ORDERS,
    SaleMenu,
    botol,
    business_day,
    confirmed,
    create_order,
    get_order,
    key,
    order_body,
    sale_menu,
    susu,
)

PAYMENTS = f"{KOPI}/payments"
REFUNDS = f"{KOPI}/refunds"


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


async def paid_order(
    kasir: Member, menu: SaleMenu, tag: str, *payments: tuple[str, str, str | None]
) -> dict[str, Any]:
    """2 x Kopi Susu (Besar, Es, Oat) + Kopi Botol 1L at the counter (151000), confirmed and paid; by default
    100000 in cash and 51000 by QRIS."""
    draft = await create_order(kasir.client, order_body(menu.unit, menu.langsung, susu(menu), botol(menu)))
    order = await confirmed(kasir.client, draft, "151000", f"konfirmasi-{tag}")
    for index, (method, amount, reference) in enumerate(
        payments or (("TUNAI", "100000", None), ("QRIS", "51000", "QR-2026-0101"))
    ):
        body: dict[str, Any] = {"method": method, "amount": amount}
        if reference is not None:
            body["reference"] = reference
        response = await kasir.client.post(
            f"{ORDERS}/{order['id']}/payments", json=body, headers=key(f"bayar-{tag}-{index}")
        )
        assert response.status_code == 201, response.text
        order = response.json()
    return order


def refund_body(amount: str, method: str = "TUNAI", reason: str = "Kopi tumpah") -> dict[str, str]:
    return {"amount": amount, "method": method, "reason": reason}


async def ask(
    http: httpx.AsyncClient, order: dict[str, Any], body: dict[str, str], idempotency_key: str
) -> httpx.Response:
    return await http.post(f"{ORDERS}/{order['id']}/refunds", json=body, headers=key(idempotency_key))


async def asked(
    http: httpx.AsyncClient, order: dict[str, Any], body: dict[str, str], idempotency_key: str
) -> dict[str, Any]:
    response = await ask(http, order, body, idempotency_key)
    assert response.status_code == 201, response.text
    return dict(response.json())


async def act(http: httpx.AsyncClient, refund: dict[str, Any], action: str, **body: str) -> httpx.Response:
    return await http.post(f"{REFUNDS}/{refund['id']}/{action}", json=body)


async def done(http: httpx.AsyncClient, refund: dict[str, Any], action: str, **body: str) -> dict[str, Any]:
    response = await act(http, refund, action, **body)
    assert response.status_code == 200, response.text
    return dict(response.json())


async def stock_movement_count(admin_db: asyncpg.Connection) -> int:
    return int(await admin_db.fetchval("SELECT count(*) FROM app.kopi_stock_movements"))


async def test_a_partial_refund_is_approved_before_the_money_leaves(
    harness: Harness, kasir: Member, owner: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    order = await paid_order(kasir, menu, "refund-01")
    movements = await stock_movement_count(admin_db)
    refund = await asked(kasir.client, order, refund_body("33000"), "refund-minta-01")
    assert (refund["status"], refund["amount"], refund["method"], refund["reason"]) == (
        "REQUESTED",
        "33000",
        "TUNAI",
        "Kopi tumpah",
    )
    assert (refund["order_id"], refund["order_number"], refund["requested_by"], refund["own_request"]) == (
        order["id"],
        order["number"],
        str(kasir.user.id),
        False,
    )
    assert (await get_order(kasir.client, order))["money"] == {
        "received": "151000",
        "refunded": "0",
        "remaining": "0",
        "refundable": "118000",
        "status": "LUNAS",
    }

    assert error_of(await act(kasir.client, refund, "approve")) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, kasir.user.id) == (
        "permission_denied",
        "kopi.refund.approve",
        "kopi.refunds.approve",
    )
    assert error_of(await act(kasir.client, refund, "complete")) == (409, "INVALID_REFUND_TRANSITION")
    assert error_of(await act(await stale(harness, owner), refund, "approve")) == (401, "STEP_UP_REQUIRED")

    approved = await done(owner.client, refund, "approve")
    assert (approved["status"], approved["decided_by"], approved["own_request"]) == (
        "APPROVED",
        str(owner.user.id),
        False,
    )
    assert approved["decided_at"] is not None
    assert error_of(await act(owner.client, refund, "approve")) == (409, "INVALID_REFUND_TRANSITION")

    completed = await done(kasir.client, refund, "complete")
    assert (completed["status"], completed["completed_by"], completed["completed_business_date"]) == (
        "COMPLETED",
        str(kasir.user.id),
        await business_day(kasir.client, menu.unit),
    )
    assert (await get_order(kasir.client, order))["money"] == {
        "received": "151000",
        "refunded": "33000",
        "remaining": "0",
        "refundable": "118000",
        "status": "REFUND_SEBAGIAN",
    }
    assert await stock_movement_count(admin_db) == movements
    assert error_of(await act(kasir.client, refund, "cancel", reason="Batal")) == (
        409,
        "INVALID_REFUND_TRANSITION",
    )

    transitions = await admin_db.fetch(
        "SELECT from_status, to_status FROM app.kopi_refund_transitions WHERE refund_id = $1 "
        "ORDER BY created_at",
        uuid.UUID(refund["id"]),
    )
    assert [(row["from_status"], row["to_status"]) for row in transitions] == [
        (None, "REQUESTED"),
        ("REQUESTED", "APPROVED"),
        ("APPROVED", "COMPLETED"),
    ]
    events = await client_events(
        admin_db,
        "kopi_refund",
        refund["id"],
        "kopi.refund.requested",
        "kopi.refund.approved",
        "kopi.refund.completed",
    )
    base = {"order_id": order["id"], "amount": "33000", "method": "TUNAI"}
    assert events == [
        ("kopi.refund.requested", kasir.user.id, base),
        ("kopi.refund.approved", owner.user.id, base | {"step_up": True, "own_request": False}),
        (
            "kopi.refund.completed",
            kasir.user.id,
            base | {"business_date": completed["completed_business_date"]},
        ),
    ]


async def test_a_refund_never_exceeds_what_is_left(kasir: Member, owner: Member, menu: SaleMenu) -> None:
    order = await paid_order(kasir, menu, "refund-02")
    first = await asked(kasir.client, order, refund_body("33000"), "refund-sisa-01")
    over = await ask(kasir.client, order, refund_body("118001"), "refund-sisa-02")
    assert error_of(over) == (409, "REFUND_EXCEEDS_RECEIVED")
    assert over.json()["details"] == {"refundable": ["118000"]}
    rest = await asked(kasir.client, order, refund_body("118000"), "refund-sisa-03")
    assert error_of(await ask(kasir.client, order, refund_body("1"), "refund-sisa-04")) == (
        409,
        "REFUND_EXCEEDS_RECEIVED",
    )
    # A cancelled or rejected request frees its amount.
    assert field_errors(await act(kasir.client, first, "cancel", reason="  ")) == [("reason", "too_short")]
    cancelled = await done(kasir.client, first, "cancel", reason="Pelanggan tidak jadi")
    assert (cancelled["status"], cancelled["cancelled_by"], cancelled["cancel_reason"]) == (
        "CANCELLED",
        str(kasir.user.id),
        "Pelanggan tidak jadi",
    )
    again = await asked(kasir.client, order, refund_body("33000"), "refund-sisa-05")
    assert field_errors(await act(owner.client, rest, "reject")) == [("reason", "required")]
    rejected = await done(owner.client, rest, "reject", reason="Kopi sudah diganti")
    assert (rejected["status"], rejected["decision_reason"]) == ("REJECTED", "Kopi sudah diganti")
    assert error_of(await act(kasir.client, rejected, "complete")) == (409, "INVALID_REFUND_TRANSITION")
    assert (await get_order(kasir.client, order))["money"]["refundable"] == "118000"
    assert again["status"] == "REQUESTED"


async def test_an_unpaid_order_has_nothing_to_refund(kasir: Member, menu: SaleMenu) -> None:
    draft = await create_order(kasir.client, order_body(menu.unit, menu.langsung, botol(menu)))
    order = await confirmed(kasir.client, draft, "85000", "konfirmasi-refund-03")
    refused = await ask(kasir.client, order, refund_body("1"), "refund-kosong-01")
    assert error_of(refused) == (409, "REFUND_EXCEEDS_RECEIVED")
    assert refused.json()["details"] == {"refundable": ["0"]}


async def test_two_refund_requests_racing_past_the_money_received(
    kasir: Member, finance: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    order = await paid_order(kasir, menu, "refund-04")
    results = await asyncio.gather(
        ask(kasir.client, order, refund_body("100000"), "refund-balapan-a"),
        ask(finance.client, order, refund_body("100000"), "refund-balapan-b"),
    )
    assert sorted(error_of(r) if r.status_code != 201 else (201, "") for r in results) == [
        (201, ""),
        (409, "REFUND_EXCEEDS_RECEIVED"),
    ]
    assert await admin_db.fetchval("SELECT count(*) FROM app.kopi_refunds") == 1


async def test_one_key_asks_once(kasir: Member, menu: SaleMenu, admin_db: asyncpg.Connection) -> None:
    order = await paid_order(kasir, menu, "refund-05")
    results = await asyncio.gather(
        ask(kasir.client, order, refund_body("20000"), "refund-ganda-01"),
        ask(kasir.client, order, refund_body("20000"), "refund-ganda-01"),
    )
    assert [r.status_code for r in results] == [201, 201], [r.text for r in results]
    assert results[0].json()["id"] == results[1].json()["id"]
    assert error_of(await ask(kasir.client, order, refund_body("20001"), "refund-ganda-01")) == (
        409,
        "IDEMPOTENCY_KEY_REUSED",
    )
    assert await admin_db.fetchval("SELECT count(*) FROM app.kopi_refunds") == 1


async def test_the_owner_may_decide_a_refund_they_asked_for_and_it_says_so(
    owner: Member, kasir: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    order = await paid_order(kasir, menu, "refund-06")
    refund = await asked(owner.client, order, refund_body("10000"), "refund-owner-01")
    approved = await done(owner.client, refund, "approve")
    assert (approved["status"], approved["own_request"]) == ("APPROVED", True)
    [(_, actor, metadata)] = await client_events(
        admin_db, "kopi_refund", refund["id"], "kopi.refund.approved"
    )
    assert (actor, metadata["own_request"], metadata["step_up"]) == (owner.user.id, True, True)


async def test_a_transfer_refund_names_its_bank_reference(
    kasir: Member, owner: Member, menu: SaleMenu
) -> None:
    order = await paid_order(kasir, menu, "refund-07", ("TRANSFER", "151000", "TRF-2026-0001"))
    refund = await asked(
        kasir.client, order, refund_body("151000", "TRANSFER", "Pesanan dobel"), "refund-tf-01"
    )
    await done(owner.client, refund, "approve")
    assert field_errors(await act(kasir.client, refund, "complete")) == [("reference", "required")]
    completed = await done(kasir.client, refund, "complete", reference="TRF-BALIK-0001")
    assert (completed["status"], completed["reference"]) == ("COMPLETED", "TRF-BALIK-0001")
    assert (await get_order(kasir.client, order))["money"] == {
        "received": "151000",
        "refunded": "151000",
        "remaining": "0",
        "refundable": "0",
        "status": "REFUND_PENUH",
    }
    # Money that went back out is never reversed in again.
    payment_id = (await get_order(kasir.client, order))["payments"][0]["id"]
    refused = await kasir.client.post(f"{PAYMENTS}/{payment_id}/reverse", json={"reason": "Salah"})
    assert error_of(refused) == (409, "PAYMENT_NOT_REVERSIBLE")


async def test_a_payment_that_backs_a_refund_is_not_reversed(kasir: Member, menu: SaleMenu) -> None:
    order = await paid_order(kasir, menu, "refund-08")
    await asked(kasir.client, order, refund_body("60000"), "refund-cadangan-01")
    cash, qris = (payment["id"] for payment in (await get_order(kasir.client, order))["payments"])
    # 151000 - 51000 still covers the 60000 asked for; 151000 - 100000 does not.
    assert error_of(await kasir.client.post(f"{PAYMENTS}/{cash}/reverse", json={"reason": "Salah"})) == (
        409,
        "PAYMENT_NOT_REVERSIBLE",
    )
    reversed_ = await kasir.client.post(f"{PAYMENTS}/{qris}/reverse", json={"reason": "QRIS gagal"})
    assert reversed_.status_code == 200, reversed_.text
    assert reversed_.json()["money"]["refundable"] == "40000"


async def test_refund_methods_follow_the_channel(kasir: Member, menu: SaleMenu) -> None:
    order = await paid_order(kasir, menu, "refund-09")
    assert error_of(await ask(kasir.client, order, refund_body("1000", "MARKETPLACE"), "refund-mp-01")) == (
        409,
        "METHOD_NOT_FOR_CHANNEL",
    )


async def test_an_approved_refund_not_paid_out_is_cancelled(
    kasir: Member, owner: Member, menu: SaleMenu
) -> None:
    order = await paid_order(kasir, menu, "refund-10")
    refund = await asked(kasir.client, order, refund_body("151000"), "refund-batal-01")
    await done(owner.client, refund, "approve")
    cancelled = await done(kasir.client, refund, "cancel", reason="Pelanggan pilih tukar menu")
    assert cancelled["status"] == "CANCELLED"
    assert error_of(await act(kasir.client, refund, "complete")) == (409, "INVALID_REFUND_TRANSITION")
    assert (await get_order(kasir.client, order))["money"]["refundable"] == "151000"


async def test_the_refund_queue_and_who_reads_it(
    kasir: Member,
    owner: Member,
    finance: Member,
    outsider: Member,
    creative: Member,
    menu: SaleMenu,
    admin_db: asyncpg.Connection,
) -> None:
    order = await paid_order(kasir, menu, "refund-11")
    waiting = await asked(kasir.client, order, refund_body("10000"), "refund-antre-01")
    approved = await asked(finance.client, order, refund_body("20000"), "refund-antre-02")
    await done(owner.client, approved, "approve")

    queue = await owner.client.get(REFUNDS, params={"status": "REQUESTED"})
    assert queue.status_code == 200, queue.text
    assert [refund["id"] for refund in queue.json()["refunds"]] == [waiting["id"]]
    # The queues (REQUESTED, APPROVED) read oldest first; every other list newest first, so the cap of 200
    # drops the oldest rows and never the newest.
    everything = await owner.client.get(REFUNDS)
    assert [refund["id"] for refund in everything.json()["refunds"]] == [approved["id"], waiting["id"]]
    of_order = await finance.client.get(f"{ORDERS}/{order['id']}/refunds")
    assert of_order.status_code == 200, of_order.text
    assert [refund["id"] for refund in of_order.json()["refunds"]] == [waiting["id"], approved["id"]]

    assert error_of(await act(finance.client, waiting, "approve")) == (403, "PERMISSION_DENIED")
    assert (await outsider.client.get(REFUNDS)).json()["refunds"] == []
    for response in (
        await outsider.client.get(f"{ORDERS}/{order['id']}/refunds"),
        await ask(outsider.client, order, refund_body("1"), "refund-luar-01"),
        await act(outsider.client, waiting, "cancel", reason="Bukan urusan saya"),
    ):
        assert error_of(response) == (404, "NOT_FOUND")
    assert error_of(await creative.client.get(REFUNDS)) == (403, "PERMISSION_DENIED")
    assert error_of(await ask(creative.client, order, refund_body("1"), "refund-kreatif-01")) == (
        403,
        "PERMISSION_DENIED",
    )
    assert await last_denial(admin_db, creative.user.id) == (
        "permission_denied",
        "kopi.refund.request",
        "kopi.orders.read",
    )
