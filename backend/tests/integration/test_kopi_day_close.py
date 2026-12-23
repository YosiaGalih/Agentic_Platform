"""Day close (docs/phase-5/DESIGN.md section 5.6; IMPLEMENTATION_PLAN.md Task 12): Finance or the Owner closes
one business date of the unit with step-up, after every confirmed order of the date is finished or cancelled
and every finished counter order is paid or marked pay-later. The backend computes what each method should
hold; a difference needs a note. A closed date takes no new or changed order, payment, refund, cash entry or
stock movement: every writer refuses it with 409 ``DAY_CLOSED``, audited on its own."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser, TestDatabase, login
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import client_events, stale
from tests.support.creative import Member, member
from tests.support.kopi import (
    KOPI,
    ORDERS,
    RECEIPTS,
    WASTE,
    SaleMenu,
    botol,
    business_day,
    confirmed,
    create_customer,
    create_order,
    key,
    order_body,
    receipt_body,
    receipt_line,
    sale_menu,
    susu,
    update_body,
)

JAKARTA = ZoneInfo("Asia/Jakarta")
CASH = f"{KOPI}/cash-movements"
CLOSES = f"{KOPI}/day-closes"
PAYMENTS = f"{KOPI}/payments"
REFUNDS = f"{KOPI}/refunds"
ZERO = {"cash": "0", "qris": "0", "transfer": "0"}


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
async def menu(owner: Member, unit: uuid.UUID, admin_db: asyncpg.Connection) -> SaleMenu:
    return await sale_menu(owner, unit, admin_db)


# ---------------------------------------------------------------------- helpers
def at_jakarta(harness: Harness, hour: int, minute: int) -> datetime:
    """Set the clock to the latest past ``hour:minute`` in Jakarta (never ahead of real time, so the sessions
    signed in already stay valid) and return that local time."""
    now = datetime.now(UTC)
    local = now.astimezone(JAKARTA)
    target = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target > local:
        target -= timedelta(days=1)
    harness.clock.offset = target.astimezone(UTC) - now
    return target


async def preview(http: httpx.AsyncClient, unit: uuid.UUID, day: str, **counted: str) -> httpx.Response:
    params = {"business_unit_id": str(unit)} | {
        f"counted_{method}": value for method, value in counted.items()
    }
    return await http.get(f"{CLOSES}/{day}/preview", params=params)


async def previewed(http: httpx.AsyncClient, unit: uuid.UUID, day: str, **counted: str) -> dict[str, Any]:
    response = await preview(http, unit, day, **counted)
    assert response.status_code == 200, response.text
    return dict(response.json())


async def close(
    http: httpx.AsyncClient,
    unit: uuid.UUID,
    day: str,
    counted: dict[str, str],
    idempotency_key: str,
    note: str | None = None,
) -> httpx.Response:
    body: dict[str, Any] = {"business_unit_id": str(unit), "business_date": day, "counted": counted}
    if note is not None:
        body["note"] = note
    return await http.post(CLOSES, json=body, headers=key(idempotency_key))


async def closed(
    http: httpx.AsyncClient,
    unit: uuid.UUID,
    day: str,
    counted: dict[str, str],
    idempotency_key: str,
    note: str | None = None,
) -> dict[str, Any]:
    response = await close(http, unit, day, counted, idempotency_key, note)
    assert response.status_code == 201, response.text
    return dict(response.json())


async def cash(
    http: httpx.AsyncClient, unit: uuid.UUID, kind: str, amount: str, reason: str, idempotency_key: str
) -> httpx.Response:
    return await http.post(
        CASH,
        json={"business_unit_id": str(unit), "kind": kind, "amount": amount, "reason": reason},
        headers=key(idempotency_key),
    )


async def cashed(
    http: httpx.AsyncClient, unit: uuid.UUID, kind: str, amount: str, reason: str, idempotency_key: str
) -> dict[str, Any]:
    response = await cash(http, unit, kind, amount, reason, idempotency_key)
    assert response.status_code == 201, response.text
    return dict(response.json())


async def pay(
    http: httpx.AsyncClient,
    order: dict[str, Any],
    method: str,
    amount: str,
    idempotency_key: str,
    reference: str | None = None,
) -> httpx.Response:
    body: dict[str, Any] = {"method": method, "amount": amount}
    if reference is not None:
        body["reference"] = reference
    return await http.post(f"{ORDERS}/{order['id']}/payments", json=body, headers=key(idempotency_key))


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


async def counter_order(http: httpx.AsyncClient, menu: SaleMenu, tag: str) -> dict[str, Any]:
    """2 x Kopi Susu (Besar, Es, Oat) + Kopi Botol 1L at the counter: 151000, confirmed, unpaid."""
    draft = await create_order(http, order_body(menu.unit, menu.langsung, susu(menu), botol(menu)))
    return await confirmed(http, draft, "151000", f"konfirmasi-{tag}")


async def fulfil(
    http: httpx.AsyncClient, order: dict[str, Any], *, pay_later: bool = False, customer_id: str | None = None
) -> httpx.Response:
    body: dict[str, Any] = {"pay_later": pay_later}
    if customer_id is not None:
        body["customer_id"] = customer_id
    return await http.post(f"{ORDERS}/{order['id']}/fulfil", json=body)


async def fulfilled(
    http: httpx.AsyncClient, order: dict[str, Any], *, pay_later: bool = False, customer_id: str | None = None
) -> dict[str, Any]:
    response = await fulfil(http, order, pay_later=pay_later, customer_id=customer_id)
    assert response.status_code == 200, response.text
    return dict(response.json())


async def sold(http: httpx.AsyncClient, menu: SaleMenu, tag: str, method: str = "TUNAI") -> dict[str, Any]:
    """A counter order paid in full and finished."""
    order = await counter_order(http, menu, tag)
    reference = None if method == "TUNAI" else f"REF-{tag}"
    await paid(http, order, method, "151000", f"bayar-{tag}", reference)
    return await fulfilled(http, order)


def payment_ids(order: dict[str, Any]) -> list[str]:
    return [payment["id"] for payment in order["payments"]]


async def day_denials(admin_db: asyncpg.Connection, user_id: uuid.UUID) -> list[tuple[str, str, str]]:
    """The user's refused writes to a closed day, oldest first: (reason, attempted action, business date)."""
    rows = await admin_db.fetch(
        "SELECT reason_code, safe_metadata->>'attempted_action' AS attempted, resource_id "
        "FROM app.audit_logs "
        "WHERE action = 'kopi.day.denied' AND outcome = 'DENIED' AND actor_user_id = $1 ORDER BY seq",
        user_id,
    )
    return [(row["reason_code"], row["attempted"], row["resource_id"]) for row in rows]


# ---------------------------------------------------------------------- the cash formula
async def test_the_close_counts_what_each_method_should_hold_and_a_short_needs_a_note(
    kasir: Member,
    owner: Member,
    finance: Member,
    menu: SaleMenu,
    unit: uuid.UUID,
    admin_db: asyncpg.Connection,
) -> None:
    today = await business_day(kasir.client, unit)
    await cashed(kasir.client, unit, "MODAL_AWAL", "200000", "Kembalian pagi", "tutup-modal-01")

    split = await counter_order(kasir.client, menu, "tutup-a")
    await paid(kasir.client, split, "TUNAI", "100000", "tutup-a-1")
    await paid(kasir.client, split, "QRIS", "51000", "tutup-a-2", "QR-2026-1223-01")
    await fulfilled(kasir.client, split)
    refunded = await sold(kasir.client, menu, "tutup-b")
    corrected = await counter_order(kasir.client, menu, "tutup-c")
    mistake = await paid(kasir.client, corrected, "TUNAI", "35000", "tutup-c-1")
    reversed_ = await kasir.client.post(
        f"{PAYMENTS}/{payment_ids(mistake)[0]}/reverse", json={"reason": "Salah ketik"}
    )
    assert reversed_.status_code == 200, reversed_.text
    await paid(kasir.client, corrected, "TUNAI", "151000", "tutup-c-2")
    await fulfilled(kasir.client, corrected)
    customer = await create_customer(kasir.client, unit, "Bu Rina")
    later = await counter_order(kasir.client, menu, "tutup-d")
    await paid(kasir.client, later, "TUNAI", "63000", "tutup-d-1")
    await fulfilled(kasir.client, later, pay_later=True, customer_id=customer["id"])

    refund = await kasir.client.post(
        f"{ORDERS}/{refunded['id']}/refunds",
        json={"amount": "22000", "method": "TUNAI", "reason": "Kopi tumpah"},
        headers=key("tutup-refund-01"),
    )
    assert refund.status_code == 201, refund.text
    assert (await owner.client.post(f"{REFUNDS}/{refund.json()['id']}/approve", json={})).status_code == 200
    assert (await kasir.client.post(f"{REFUNDS}/{refund.json()['id']}/complete", json={})).status_code == 200

    receipt = await kasir.client.post(
        RECEIPTS,
        json=receipt_body(
            unit,
            [receipt_line(menu.items["GELAS_12OZ"], "100", "BASE", "50000")],
            received_on=today,
            payment_source="KAS_LACI",
        ),
        headers=key("tutup-terima-01"),
    )
    assert receipt.status_code == 201, receipt.text
    await cashed(kasir.client, unit, "KAS_KELUAR", "10000", "Parkir", "tutup-parkir-01")
    await cashed(owner.client, unit, "PENGAMBILAN_OWNER", "300000", "Diambil Owner", "tutup-ambil-01")

    view = await previewed(finance.client, unit, today, cash="280000", qris="51000", transfer="0")
    assert (view["business_date"], view["closed"], view["close"]) == (today, False, None)
    assert view["expected"] == {"cash": "283000", "qris": "51000", "transfer": "0"}
    assert view["parts"] == {
        "modal_awal": "200000",
        "cash_payments": "465000",
        "cash_refunds": "22000",
        "cash_out": "60000",
        "owner_in": "0",
        "owner_out": "300000",
        "qris_payments": "51000",
        "qris_refunds": "0",
        "transfer_payments": "0",
        "transfer_refunds": "0",
    }
    assert view["counted"] == {"cash": "280000", "qris": "51000", "transfer": "0"}
    assert view["differences"] == {"cash": "-3000", "qris": "0", "transfer": "0"}
    assert (view["note_required"], view["open_orders"], view["unpaid_direct_orders"]) == (True, [], [])
    assert (view["closer_recorded"], view["unclosed_earlier_dates"]) == (False, [])
    bare = await previewed(finance.client, unit, today)
    assert (bare["counted"], bare["differences"], bare["note_required"]) == (None, None, False)

    counted = {"cash": "280000", "qris": "51000", "transfer": "0"}
    unexplained = await close(finance.client, unit, today, counted, "tutup-hari-01")
    assert error_of(unexplained) == (400, "NOTE_REQUIRED")
    assert await admin_db.fetchval("SELECT count(*) FROM app.kopi_day_closes") == 0
    done = await closed(finance.client, unit, today, counted, "tutup-hari-02", note="  Kurang 3000, receh  ")
    assert (done["business_date"], done["closed_by"], done["closed_by_recorder"]) == (
        today,
        str(finance.user.id),
        False,
    )
    assert (done["expected"], done["counted"], done["difference"], done["note"]) == (
        {"cash": "283000", "qris": "51000", "transfer": "0"},
        counted,
        {"cash": "-3000", "qris": "0", "transfer": "0"},
        "Kurang 3000, receh",
    )
    assert await client_events(admin_db, "kopi_day_close", done["id"], "kopi.day.closed") == [
        (
            "kopi.day.closed",
            finance.user.id,
            {
                "business_date": today,
                "expected": {"cash": "283000", "qris": "51000", "transfer": "0"},
                "counted": counted,
                "difference": {"cash": "-3000", "qris": "0", "transfer": "0"},
                "closed_by_recorder": False,
            },
        )
    ]
    after = await previewed(finance.client, unit, today)
    assert (after["closed"], after["close"]) == (True, done)
    listed = await finance.client.get(
        CLOSES, params={"business_unit_id": str(unit), "from": today, "to": today}
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["closes"] == [done]


async def test_a_pay_later_order_paid_today_counts_in_todays_drawer(
    harness: Harness, kasir: Member, finance: Member, menu: SaleMenu, unit: uuid.UUID
) -> None:
    harness.clock.offset = -timedelta(days=1)  # back, never ahead: the sessions stay valid
    yesterday = await business_day(kasir.client, unit)
    customer = await create_customer(kasir.client, unit, "Pak Budi")
    order = await counter_order(kasir.client, menu, "nanti-01")
    await fulfilled(kasir.client, order, pay_later=True, customer_id=customer["id"])
    await closed(finance.client, unit, yesterday, ZERO, "tutup-kemarin-01")

    harness.clock.offset = timedelta(0)
    today = await business_day(kasir.client, unit)
    settled = await paid(kasir.client, order, "TUNAI", "151000", "nanti-bayar-01")
    assert settled["money"]["status"] == "LUNAS"
    assert settled["payments"][0]["business_date"] == today
    assert (await previewed(finance.client, unit, today))["expected"] == {
        "cash": "151000",
        "qris": "0",
        "transfer": "0",
    }
    assert (await previewed(finance.client, unit, yesterday))["expected"] == ZERO


# ---------------------------------------------------------------------- who closes
async def test_only_finance_or_the_owner_close_and_with_step_up(
    harness: Harness,
    kasir: Member,
    finance: Member,
    outsider: Member,
    unit: uuid.UUID,
    admin_db: asyncpg.Connection,
) -> None:
    today = await business_day(kasir.client, unit)
    deposit = await cash(kasir.client, unit, "SETORAN_OWNER", "100000", "Setor", "izin-setor-01")
    assert error_of(deposit) == (403, "PERMISSION_DENIED")
    assert error_of(await preview(kasir.client, unit, today)) == (403, "PERMISSION_DENIED")
    assert error_of(await close(kasir.client, unit, today, ZERO, "izin-tutup-01")) == (
        403,
        "PERMISSION_DENIED",
    )
    assert await last_denial(admin_db, kasir.user.id) == (
        "permission_denied",
        "kopi.day.close",
        "kopi.dayclose.manage",
    )
    assert error_of(await close(outsider.client, unit, today, ZERO, "izin-tutup-02")) == (403, "SCOPE_DENIED")
    assert error_of(await close(await stale(harness, finance), unit, today, ZERO, "izin-tutup-03")) == (
        401,
        "STEP_UP_REQUIRED",
    )
    assert await admin_db.fetchval("SELECT count(*) FROM app.kopi_day_closes") == 0
    assert (await closed(finance.client, unit, today, ZERO, "izin-tutup-04"))["closed_by"] == str(
        finance.user.id
    )


@pytest.mark.parametrize(
    ("counted", "expected"),
    [
        ({"cash": "-1", "qris": "0", "transfer": "0"}, [("counted.cash", "string_pattern_mismatch")]),
        ({"cash": "0", "qris": "1.5", "transfer": "0"}, [("counted.qris", "string_pattern_mismatch")]),
        ({"cash": "0", "qris": "0"}, [("counted.transfer", "missing")]),
    ],
)
async def test_counted_money_is_whole_rupiah_for_every_method(
    finance: Member, unit: uuid.UUID, counted: dict[str, str], expected: list[tuple[str, str]]
) -> None:
    today = await business_day(finance.client, unit)
    assert (
        field_errors(await close(finance.client, unit, today, counted, f"bentuk-{uuid.uuid4()}")) == expected
    )


# ---------------------------------------------------------------------- what a close waits for
async def test_a_day_waits_for_open_and_unpaid_counter_orders_but_not_pay_later(
    kasir: Member, finance: Member, menu: SaleMenu, unit: uuid.UUID
) -> None:
    today = await business_day(kasir.client, unit)
    open_ = await counter_order(kasir.client, menu, "syarat-buka")
    unpaid = await sold(kasir.client, menu, "syarat-belum")
    reversed_ = await kasir.client.post(
        f"{PAYMENTS}/{payment_ids(unpaid)[0]}/reverse", json={"reason": "Uang palsu"}
    )
    assert reversed_.status_code == 200, reversed_.text
    customer = await create_customer(kasir.client, unit, "Mas Dodi")
    later = await counter_order(kasir.client, menu, "syarat-nanti")
    await fulfilled(kasir.client, later, pay_later=True, customer_id=customer["id"])

    view = await previewed(finance.client, unit, today)
    assert view["open_orders"] == [{"id": open_["id"], "number": open_["number"]}]
    assert view["unpaid_direct_orders"] == [
        {"id": unpaid["id"], "number": unpaid["number"], "remaining": "151000"}
    ]
    waiting = await close(finance.client, unit, today, ZERO, "syarat-tutup-01")
    assert error_of(waiting) == (409, "OPEN_ORDERS")
    assert waiting.json()["details"] == {"orders": [open_["number"]]}

    cancelled = await kasir.client.post(
        f"{ORDERS}/{open_['id']}/cancel", json={"reason": "Pelanggan pergi", "stock": "BELUM_DIBUAT"}
    )
    assert cancelled.status_code == 200, cancelled.text
    owed = await close(finance.client, unit, today, ZERO, "syarat-tutup-02")
    assert error_of(owed) == (409, "UNPAID_DIRECT_ORDERS")
    assert owed.json()["details"] == {"orders": [unpaid["number"]]}

    await paid(kasir.client, unpaid, "TUNAI", "151000", "syarat-bayar-ulang")
    done = await closed(
        finance.client, unit, today, {"cash": "151000", "qris": "0", "transfer": "0"}, "syarat-tutup-03"
    )
    assert done["difference"] == ZERO


# ---------------------------------------------------------------------- a closed day stays closed
async def test_every_writer_refuses_a_closed_day_and_says_so(
    kasir: Member,
    owner: Member,
    finance: Member,
    menu: SaleMenu,
    unit: uuid.UUID,
    admin_db: asyncpg.Connection,
) -> None:
    today = await business_day(kasir.client, unit)
    finished = await sold(kasir.client, menu, "beku-selesai")
    draft = await create_order(kasir.client, order_body(unit, menu.langsung, susu(menu)))
    refund = await kasir.client.post(
        f"{ORDERS}/{finished['id']}/refunds",
        json={"amount": "10000", "method": "TUNAI", "reason": "Kurang manis"},
        headers=key("beku-refund-01"),
    )
    assert refund.status_code == 201, refund.text
    assert (await owner.client.post(f"{REFUNDS}/{refund.json()['id']}/approve", json={})).status_code == 200
    float_ = await cashed(kasir.client, unit, "MODAL_AWAL", "100000", "Kembalian", "beku-modal-01")
    await closed(
        finance.client, unit, today, {"cash": "251000", "qris": "0", "transfer": "0"}, "beku-tutup-01"
    )

    attempts = {
        "kopi.order.create": await kasir.client.post(
            ORDERS, json=order_body(unit, menu.langsung, susu(menu))
        ),
        "kopi.order.update": await kasir.client.put(
            f"{ORDERS}/{draft['id']}", json=update_body(draft, lines=[susu(menu, 1)])
        ),
        "kopi.order.confirm": await kasir.client.post(
            f"{ORDERS}/{draft['id']}/confirm", json={"expected_total": "66000"}, headers=key("beku-konf-01")
        ),
        "kopi.order.cancel": await kasir.client.post(
            f"{ORDERS}/{draft['id']}/cancel", json={"reason": "Tidak jadi"}
        ),
        "kopi.payment.reverse": await kasir.client.post(
            f"{PAYMENTS}/{payment_ids(finished)[0]}/reverse", json={"reason": "Salah"}
        ),
        "kopi.refund.complete": await kasir.client.post(f"{REFUNDS}/{refund.json()['id']}/complete", json={}),
        "kopi.cash.record": await cash(kasir.client, unit, "KAS_KELUAR", "5000", "Es batu", "beku-kas-01"),
        "kopi.cash.reverse": await kasir.client.post(
            f"{CASH}/{float_['id']}/reverse", json={"reason": "Salah"}
        ),
        "kopi.receipt.record": await kasir.client.post(
            RECEIPTS,
            json=receipt_body(
                unit, [receipt_line(menu.items["GELAS_12OZ"], "10", "BASE", "8000")], received_on=today
            ),
            headers=key("beku-terima-01"),
        ),
        "kopi.waste.record": await kasir.client.post(
            WASTE,
            json={"item_id": menu.items["SUSU_OAT"], "quantity": "100", "reason": "Basi"},
            headers=key("beku-waste-01"),
        ),
    }
    for action, response in attempts.items():
        assert error_of(response) == (409, "DAY_CLOSED"), (action, response.text)
        assert response.json()["details"] == {"business_date": [today]}, action
    assert await day_denials(admin_db, kasir.user.id) == [
        ("DAY_CLOSED", action, today) for action in attempts
    ]
    again = await close(
        finance.client, unit, today, {"cash": "251000", "qris": "0", "transfer": "0"}, "beku-tutup-02"
    )
    assert error_of(again) == (409, "DAY_ALREADY_CLOSED")
    statuses = await admin_db.fetch(
        "SELECT status FROM app.kopi_orders WHERE business_unit_id = $1 ORDER BY created_at", unit
    )
    assert [row["status"] for row in statuses] == ["SELESAI", "DRAFT"]


async def test_a_day_is_closed_once_never_ahead_and_says_who_recorded(
    harness: Harness,
    kasir: Member,
    owner: Member,
    finance: Member,
    menu: SaleMenu,
    unit: uuid.UUID,
) -> None:
    harness.clock.offset = -timedelta(days=3)
    three_ago = await business_day(kasir.client, unit)
    await cashed(kasir.client, unit, "MODAL_AWAL", "100000", "Kembalian", "sekali-modal-01")
    harness.clock.offset = -timedelta(days=2)
    two_ago = await business_day(kasir.client, unit)
    await cashed(kasir.client, unit, "MODAL_AWAL", "100000", "Kembalian", "sekali-modal-02")
    harness.clock.offset = -timedelta(days=1)
    yesterday = await business_day(kasir.client, unit)
    await closed(finance.client, unit, yesterday, ZERO, "sekali-tutup-01")
    harness.clock.offset = timedelta(0)
    today = await business_day(kasir.client, unit)
    tomorrow = (date.fromisoformat(today) + timedelta(days=1)).isoformat()

    order = await counter_order(owner.client, menu, "sekali-01")
    await paid(owner.client, order, "TUNAI", "151000", "sekali-bayar-01")
    await fulfilled(owner.client, order)
    view = await previewed(owner.client, unit, today)
    assert (view["closer_recorded"], view["unclosed_earlier_dates"]) == (True, [two_ago, three_ago])
    assert error_of(await preview(owner.client, unit, tomorrow)) == (409, "DAY_NOT_STARTED")
    assert error_of(await close(owner.client, unit, tomorrow, ZERO, "sekali-depan-01")) == (
        409,
        "DAY_NOT_STARTED",
    )

    counted = {"cash": "151000", "qris": "0", "transfer": "0"}
    first, second = await asyncio.gather(
        close(owner.client, unit, today, counted, "sekali-tutup-02"),
        close(owner.client, unit, today, counted, "sekali-tutup-02"),
    )
    assert (first.status_code, second.status_code) == (201, 201), (first.text, second.text)
    assert first.json() == second.json()
    assert first.json()["closed_by_recorder"] is True
    elsewhere = await close(finance.client, unit, today, counted, "sekali-tutup-03")
    assert error_of(elsewhere) == (409, "DAY_ALREADY_CLOSED")
    reused = await close(owner.client, unit, today, ZERO, "sekali-tutup-02", note="Beda")
    assert error_of(reused) == (409, "IDEMPOTENCY_KEY_REUSED")


async def test_two_people_closing_at_once_close_the_day_once(
    finance: Member, owner: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    today = await business_day(finance.client, unit)
    responses = await asyncio.gather(
        close(finance.client, unit, today, ZERO, "balapan-tutup-01"),
        close(owner.client, unit, today, ZERO, "balapan-tutup-02"),
    )
    assert sorted(response.status_code for response in responses) == [201, 409], [r.text for r in responses]
    assert {error_of(r) for r in responses if r.status_code == 409} == {(409, "DAY_ALREADY_CLOSED")}
    assert await admin_db.fetchval("SELECT count(*) FROM app.kopi_day_closes") == 1


# ------------------------------------------------- M3 review I-5: a writer racing the close
async def _lock_waiters(admin_db: asyncpg.Connection) -> int:
    return int(
        await admin_db.fetchval("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted")
    )


async def test_a_writer_still_open_when_the_close_starts_is_counted_by_it(
    finance: Member,
    kasir: Member,
    unit: uuid.UUID,
    admin_db: asyncpg.Connection,
    test_database: TestDatabase,
) -> None:
    """A write that only the trigger guards (here a superuser's INSERT) holds the day open until it commits;
    the close waits for it and then counts it, so nothing lands in a closed day unseen."""
    today = await business_day(finance.client, unit)
    writer = await asyncpg.connect(test_database.admin_url)
    try:
        transaction = writer.transaction()
        await transaction.start()
        await writer.execute(
            "INSERT INTO app.kopi_cash_movements (id, business_unit_id, business_date, kind, amount,"
            " currency_code, reason, status, recorded_by, recorded_at, idempotency_key,"
            " request_fingerprint, updated_at, version)"
            " VALUES ($1, $2, $3, 'MODAL_AWAL', 70000, 'IDR', 'Modal awal', 'TERCATAT', $4, now(),"
            " 'balap-tulis-modal', repeat('a', 64), now(), 1)",
            uuid.uuid4(),
            unit,
            date.fromisoformat(today),
            kasir.user.id,
        )
        closing = asyncio.create_task(
            close(
                finance.client, unit, today, {"cash": "70000", "qris": "0", "transfer": "0"}, "balap-tulis-01"
            )
        )
        for _ in range(100):
            if await _lock_waiters(admin_db) or closing.done():
                break
            await asyncio.sleep(0.05)
        assert not closing.done(), closing.result().text
        assert await _lock_waiters(admin_db) == 1
        await transaction.commit()
        response = await closing
    finally:
        await writer.close()
    assert response.status_code == 201, response.text
    assert (response.json()["expected"]["cash"], response.json()["difference"]["cash"]) == ("70000", "0")


async def test_cash_recorded_while_the_day_closes_is_either_counted_or_refused(
    finance: Member, kasir: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    today = await business_day(finance.client, unit)
    await cashed(kasir.client, unit, "MODAL_AWAL", "100000", "Modal awal", "balap-kas-01")
    for attempt in range(5):
        cash_out, day = await asyncio.gather(
            cash(kasir.client, unit, "KAS_KELUAR", "5000", "Es batu", f"balap-kas-keluar-{attempt}"),
            close(finance.client, unit, today, ZERO, f"balap-kas-tutup-{attempt}", note="Uji balapan"),
        )
        if day.status_code == 201:
            break
        assert error_of(day) == (409, "DAY_ALREADY_CLOSED") or day.status_code == 201, day.text
    assert day.status_code == 201, day.text
    recorded = await admin_db.fetchval(
        "SELECT coalesce(sum(amount), 0) FROM app.kopi_cash_movements"
        " WHERE business_unit_id = $1 AND business_date = $2 AND kind = 'KAS_KELUAR'",
        unit,
        date.fromisoformat(today),
    )
    expected = 100000 - int(recorded)
    assert day.json()["expected"]["cash"] == str(expected)
    if cash_out.status_code == 201:
        assert int(recorded) == 5000
    else:
        assert (error_of(cash_out), int(recorded)) == ((409, "DAY_CLOSED"), 0)


# ------------------------------------------------- Review Focus 3: closing before the cut-off
async def test_a_day_closed_at_eleven_takes_no_sale_until_the_next_business_day(
    harness: Harness,
    kasir: Member,
    finance: Member,
    menu: SaleMenu,
    unit: uuid.UUID,
    admin_db: asyncpg.Connection,
) -> None:
    local = at_jakarta(harness, 23, 0)
    day = local.date().isoformat()
    assert await business_day(kasir.client, unit) == day
    await closed(finance.client, unit, day, ZERO, "malam-tutup-01")

    harness.clock.advance(timedelta(minutes=10))  # 23.10: the same business day
    late = await kasir.client.post(ORDERS, json=order_body(unit, menu.langsung, susu(menu)))
    assert error_of(late) == (409, "DAY_CLOSED")
    assert late.json()["details"] == {"business_date": [day]}

    harness.clock.advance(timedelta(hours=4, minutes=51))  # 04.01: a new business day
    morning = harness.client()
    await login(harness, morning, kasir.user)
    order = await create_order(morning, order_body(unit, menu.langsung, susu(menu)))
    assert order["business_date"] == (local.date() + timedelta(days=1)).isoformat()
    assert (
        await admin_db.fetchval("SELECT count(*) FROM app.kopi_orders WHERE business_unit_id = $1", unit) == 1
    )
