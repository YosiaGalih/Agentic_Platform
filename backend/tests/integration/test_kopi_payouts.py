"""Marketplace payouts (docs/phase-5/DESIGN.md section 5.7; IMPLEMENTATION_PLAN.md Task 13): Finance or the
Owner records what a marketplace channel paid for a period of business dates (at most 62 days, never past
today). The backend shows what the channel should have paid: the totals of its confirmed and finished orders
of the period less their platform fee snapshot, less the completed ``MARKETPLACE`` refunds of those orders;
the difference is what was received less that. Periods of one channel never overlap."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, timedelta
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
    create_channel,
    create_order,
    key,
    order_body,
    sale_menu,
)

PAYOUTS = f"{KOPI}/payouts"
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
async def menu(owner: Member, unit: uuid.UUID, admin_db: asyncpg.Connection) -> SaleMenu:
    return await sale_menu(owner, unit, admin_db)


# ---------------------------------------------------------------------- helpers
def payout_body(
    unit: uuid.UUID,
    channel: dict[str, Any],
    start: date,
    end: date,
    amount: str = "120000",
    reference: str = "MUTASI-0001",
    note: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "business_unit_id": str(unit),
        "channel_id": channel["id"],
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "amount": amount,
        "bank_reference": reference,
    }
    if note is not None:
        body["note"] = note
    return body


async def record(http: httpx.AsyncClient, body: dict[str, Any], idempotency_key: str) -> httpx.Response:
    return await http.post(PAYOUTS, json=body, headers=key(idempotency_key))


async def recorded(http: httpx.AsyncClient, body: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
    response = await record(http, body, idempotency_key)
    assert response.status_code == 201, response.text
    return dict(response.json())


async def listed(http: httpx.AsyncClient, unit: uuid.UUID, **params: str) -> list[dict[str, Any]]:
    response = await http.get(PAYOUTS, params={"business_unit_id": str(unit), **params})
    assert response.status_code == 200, response.text
    return list(response.json()["items"])


async def today(http: httpx.AsyncClient, unit: uuid.UUID) -> date:
    return date.fromisoformat(await business_day(http, unit))


async def marketplace_sale(kasir: Member, menu: SaleMenu, tag: str, *, pay: bool = True) -> dict[str, Any]:
    """Kopi Botol 1L on PESAN_ANTAR (85000, 20 % fee: 17000), confirmed and paid by MARKETPLACE."""
    draft = await create_order(kasir.client, order_body(menu.unit, menu.pesan_antar, botol(menu)))
    order = await confirmed(kasir.client, draft, "85000", f"konfirmasi-{tag}")
    assert (order["totals"]["total"], order["totals"]["platform_fee"]) == ("85000", "17000")
    if pay:
        response = await kasir.client.post(
            f"{ORDERS}/{order['id']}/payments",
            json={"method": "MARKETPLACE", "amount": "85000"},
            headers=key(f"bayar-{tag}"),
        )
        assert response.status_code == 201, response.text
        order = dict(response.json())
    return order


async def refunded(kasir: Member, owner: Member, order: dict[str, Any], amount: str, tag: str) -> None:
    asked = await kasir.client.post(
        f"{ORDERS}/{order['id']}/refunds",
        json={"amount": amount, "method": "MARKETPLACE", "reason": "Pesanan tumpah di jalan"},
        headers=key(f"refund-{tag}"),
    )
    assert asked.status_code == 201, asked.text
    refund = asked.json()
    approved = await owner.client.post(f"{REFUNDS}/{refund['id']}/approve", json={})
    assert approved.status_code == 200, approved.text
    completed = await kasir.client.post(f"{REFUNDS}/{refund['id']}/complete", json={})
    assert completed.status_code == 200, completed.text


# ---------------------------------------------------------------------- expected and received
async def test_a_payout_shows_what_the_marketplace_should_have_paid(
    kasir: Member, owner: Member, finance: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    day = await today(kasir.client, menu.unit)
    first = await marketplace_sale(kasir, menu, "pencairan-01")
    await marketplace_sale(kasir, menu, "pencairan-02", pay=False)  # confirmed, paid later: still expected
    await refunded(kasir, owner, first, "10000", "pencairan-01")
    cancelled = await marketplace_sale(kasir, menu, "pencairan-03", pay=False)
    gone = await kasir.client.post(
        f"{ORDERS}/{cancelled['id']}/cancel", json={"reason": "Driver batal", "stock": "BELUM_DIBUAT"}
    )
    assert gone.status_code == 200, gone.text
    counter = await create_order(kasir.client, order_body(menu.unit, menu.langsung, botol(menu)))
    await confirmed(kasir.client, counter, "85000", "konfirmasi-pencairan-04")  # another channel

    body = payout_body(menu.unit, menu.pesan_antar, day - timedelta(days=6), day, note="Potongan iklan")
    payout = await recorded(finance.client, body, "pencairan-catat-01")
    # (85000 - 17000) x 2 - 10000 refunded = 126000 expected; 120000 received.
    assert {name: payout[name] for name in ("amount", "expected", "difference", "currency_code")} == {
        "amount": "120000",
        "expected": "126000",
        "difference": "-6000",
        "currency_code": "IDR",
    }
    assert (payout["channel_id"], payout["channel_code"], payout["business_unit_id"]) == (
        menu.pesan_antar["id"],
        "PESAN_ANTAR",
        str(menu.unit),
    )
    assert (payout["period_start"], payout["period_end"]) == (
        (day - timedelta(days=6)).isoformat(),
        day.isoformat(),
    )
    assert (payout["bank_reference"], payout["note"], payout["recorded_by"]) == (
        "MUTASI-0001",
        "Potongan iklan",
        str(finance.user.id),
    )
    assert await client_events(admin_db, "kopi_marketplace_payout", payout["id"], "kopi.payout.recorded") == [
        (
            "kopi.payout.recorded",
            finance.user.id,
            {
                "channel_id": menu.pesan_antar["id"],
                "period_start": (day - timedelta(days=6)).isoformat(),
                "period_end": day.isoformat(),
                "amount": "120000",
                "expected": "126000",
                "difference": "-6000",
            },
        )
    ]

    # The same key and body return the first payout; another body under that key is refused.
    assert (await recorded(finance.client, body, "pencairan-catat-01"))["id"] == payout["id"]
    other = payout_body(menu.unit, menu.pesan_antar, day - timedelta(days=6), day, amount="1")
    assert error_of(await record(finance.client, other, "pencairan-catat-01")) == (
        409,
        "IDEMPOTENCY_KEY_REUSED",
    )
    assert await admin_db.fetchval("SELECT count(*) FROM app.kopi_marketplace_payouts") == 1

    items = await listed(owner.client, menu.unit)
    assert [(item["id"], item["expected"], item["difference"]) for item in items] == [
        (payout["id"], "126000", "-6000")
    ]
    assert await listed(owner.client, menu.unit, channel_id=menu.langsung["id"]) == []


async def test_payout_periods_of_a_channel_never_overlap(
    owner: Member, finance: Member, menu: SaleMenu
) -> None:
    day = await today(finance.client, menu.unit)
    week = payout_body(menu.unit, menu.pesan_antar, day - timedelta(days=6), day, amount="0")
    await recorded(finance.client, week, "pencairan-minggu-01")
    inside = payout_body(menu.unit, menu.pesan_antar, day - timedelta(days=3), day - timedelta(days=1))
    assert error_of(await record(finance.client, inside, "pencairan-minggu-02")) == (
        409,
        "PAYOUT_PERIOD_OVERLAP",
    )
    edge = payout_body(menu.unit, menu.pesan_antar, day - timedelta(days=13), day - timedelta(days=6))
    assert error_of(await record(owner.client, edge, "pencairan-minggu-03")) == (409, "PAYOUT_PERIOD_OVERLAP")
    before = payout_body(menu.unit, menu.pesan_antar, day - timedelta(days=13), day - timedelta(days=7))
    await recorded(owner.client, before, "pencairan-minggu-04")
    other = await create_channel(owner.client, menu.unit, "GOFOOD", kind="MARKETPLACE", fee_percent="20")
    await recorded(
        finance.client, payout_body(menu.unit, other, day - timedelta(days=6), day), "pencairan-go-01"
    )
    periods = [
        (item["channel_code"], item["period_start"]) for item in await listed(finance.client, menu.unit)
    ]
    assert periods == [
        ("GOFOOD", (day - timedelta(days=6)).isoformat()),
        ("PESAN_ANTAR", (day - timedelta(days=6)).isoformat()),
        ("PESAN_ANTAR", (day - timedelta(days=13)).isoformat()),
    ]


async def test_concurrent_overlapping_payouts_keep_one(
    owner: Member, finance: Member, menu: SaleMenu
) -> None:
    day = await today(finance.client, menu.unit)
    first = payout_body(menu.unit, menu.pesan_antar, day - timedelta(days=6), day)
    second = payout_body(menu.unit, menu.pesan_antar, day - timedelta(days=2), day, amount="5000")
    responses = await asyncio.gather(
        record(finance.client, first, "pencairan-balap-01"),
        record(owner.client, second, "pencairan-balap-02"),
    )
    assert sorted(response.status_code for response in responses) == [201, 409]
    assert len(await listed(owner.client, menu.unit)) == 1


# ---------------------------------------------------------------------- what a payout is
async def test_a_payout_is_for_a_marketplace_channel_over_at_most_62_days_up_to_today(
    finance: Member, owner: Member, menu: SaleMenu
) -> None:
    day = await today(finance.client, menu.unit)
    counter = payout_body(menu.unit, menu.langsung, day - timedelta(days=6), day)
    assert error_of(await record(finance.client, counter, "pencairan-salah-01")) == (
        409,
        "NOT_A_MARKETPLACE_CHANNEL",
    )
    for tag, start, end in (
        ("02", day - timedelta(days=5), day + timedelta(days=1)),  # ends after today
        ("03", day - timedelta(days=62), day),  # 63 days
        ("04", day, day - timedelta(days=1)),  # backwards
    ):
        response = await record(
            finance.client, payout_body(menu.unit, menu.pesan_antar, start, end), f"pencairan-periode-{tag}"
        )
        assert error_of(response) == (400, "PAYOUT_PERIOD_INVALID"), tag
    unknown = payout_body(menu.unit, {"id": str(uuid.uuid4())}, day - timedelta(days=6), day)
    assert field_errors(await record(finance.client, unknown, "pencairan-salah-05")) == [
        ("channel_id", "unknown")
    ]
    for tag, changes, expected in (
        ("06", {"amount": "-1"}, [("amount", "string_pattern_mismatch")]),
        ("07", {"amount": "1000.50"}, [("amount", "string_pattern_mismatch")]),
        ("08", {"bank_reference": "  "}, [("bank_reference", "too_short")]),
        ("09", {"bank_reference": "R" * 65}, [("bank_reference", "too_long")]),
    ):
        body = payout_body(menu.unit, menu.pesan_antar, day - timedelta(days=6), day) | changes
        assert field_errors(await record(finance.client, body, f"pencairan-salah-{tag}")) == expected, tag
    assert error_of(
        await finance.client.post(
            PAYOUTS, json=payout_body(menu.unit, menu.pesan_antar, day - timedelta(days=6), day)
        )
    ) == (400, "VALIDATION_FAILED")

    sixty_two = payout_body(menu.unit, menu.pesan_antar, day - timedelta(days=61), day, amount="0")
    payout = await recorded(owner.client, sixty_two, "pencairan-salah-10")
    assert (payout["amount"], payout["expected"], payout["difference"], payout["note"]) == (
        "0",
        "0",
        "0",
        None,
    )


async def test_only_finance_and_the_owner_record_and_read_payouts(
    kasir: Member, finance: Member, outsider: Member, menu: SaleMenu, admin_db: asyncpg.Connection
) -> None:
    day = await today(finance.client, menu.unit)
    body = payout_body(menu.unit, menu.pesan_antar, day - timedelta(days=6), day)
    assert error_of(await record(kasir.client, body, "pencairan-kasir-01")) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, kasir.user.id) == (
        "permission_denied",
        "kopi.payout.record",
        "kopi.payouts.record",
    )
    assert error_of(await kasir.client.get(PAYOUTS, params={"business_unit_id": str(menu.unit)})) == (
        403,
        "PERMISSION_DENIED",
    )
    assert error_of(await record(outsider.client, body, "pencairan-luar-01")) == (403, "SCOPE_DENIED")
    assert error_of(await outsider.client.get(PAYOUTS, params={"business_unit_id": str(menu.unit)})) == (
        403,
        "SCOPE_DENIED",
    )
    assert await admin_db.fetchval("SELECT count(*) FROM app.kopi_marketplace_payouts") == 0
    await recorded(finance.client, body, "pencairan-keuangan-01")
