"""Kopi reports (docs/phase-5/DESIGN.md section 5.8; IMPLEMENTATION_PLAN.md Task 13): the daily report
(provisional until the day is closed, final after) and the period report with its CSV, for
``kopi.reports.read`` (Finance, the Owner). Every figure comes from SQL over the snapshots taken at
confirmation, so a later price or cost never changes an old report."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import date, timedelta
from typing import Any

import asyncpg
import httpx
import pytest
from app.domains.kopi.report_csv import CAVEAT

from tests.conftest import Harness, SeedUser, login
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import client_events
from tests.support.creative import Member, member
from tests.support.kopi import (
    CHANNELS,
    ITEMS,
    KOPI,
    KOPI_SUSU_ADD_ONS,
    ORDERS,
    RECEIPTS,
    STOCK_COUNTS,
    WASTE,
    SaleMenu,
    botol,
    business_day,
    confirmed,
    create_customer,
    create_order,
    create_product,
    fulfil,
    key,
    order_body,
    order_line,
    pay,
    publish_price,
    receipt_body,
    receipt_line,
    sale_menu,
    seed_balance,
    susu,
)

REPORTS = f"{KOPI}/reports"
CASH = f"{KOPI}/cash-movements"
CLOSES = f"{KOPI}/day-closes"
REFUNDS = f"{KOPI}/refunds"
PAYOUTS = f"{KOPI}/payouts"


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


# ---------------------------------------------------------------------- helpers
async def daily(http: httpx.AsyncClient, unit: uuid.UUID, day: str) -> httpx.Response:
    return await http.get(f"{REPORTS}/daily/{day}", params={"business_unit_id": str(unit)})


async def daily_report(http: httpx.AsyncClient, unit: uuid.UUID, day: str) -> dict[str, Any]:
    response = await daily(http, unit, day)
    assert response.status_code == 200, response.text
    return dict(response.json())


async def period(
    http: httpx.AsyncClient, unit: uuid.UUID, start: str, end: str, csv_file: bool = False
) -> Any:
    path = f"{REPORTS}/period.csv" if csv_file else f"{REPORTS}/period"
    return await http.get(path, params={"business_unit_id": str(unit), "from": start, "to": end})


async def promo(owner: Member, menu: SaleMenu, day: date, percent: int = 30) -> None:
    response = await owner.client.post(
        f"{CHANNELS}/{menu.pesan_antar['id']}/promos",
        json={"promo_percent": percent, "starts_on": str(day), "ends_on": str(day + timedelta(days=7))},
    )
    assert response.status_code == 201, response.text


async def items_by_code(admin_db: asyncpg.Connection) -> dict[str, tuple[str, str]]:
    rows = await admin_db.fetch("SELECT code, name, base_unit FROM app.kopi_items")
    return {row["code"]: (row["name"], row["base_unit"]) for row in rows}


def figures(
    gross: str, promo: str, discount: str, net: str, fee: str, hpp: str, profit: str
) -> dict[str, str]:
    return {
        "gross": gross,
        "promo": promo,
        "discount": discount,
        "net": net,
        "platform_fee": fee,
        "hpp": hpp,
        "gross_profit": profit,
    }


async def relogin(harness: Harness, *people: Member) -> list[Member]:
    """Sign in again with new clients after the clock moved forward past the sessions."""
    fresh = []
    for person in people:
        client = harness.client()
        await login(harness, client, person.user)
        fresh.append(Member(person.user, client, person.unit))
    return fresh


async def the_day(owner: Member, kasir: Member, finance: Member, menu: SaleMenu) -> dict[str, Any]:
    """The worked day of plan Task 13, all on the current business date:

    * a counter order: 2 x Kopi Susu Besar/Es/Oat (33000) + Kopi Botol 1L (85000) = 151000, 10 % discount
      (15100) → 135900, HPP 2 x 13800 + 30000 = 57600; paid 100000 cash + 35900 QRIS, finished;
    * a PESAN_ANTAR order: 2 x Kopi Susu Reguler/Panas/Sapi (25000) = 50000, 30 % promo (15000) → 35000,
      20 % fee 7000, HPP 2 x 8600 = 17200; paid by the marketplace, finished;
    * a counter Kopi Botol 1L confirmed and cancelled already made (HPP 30000 becomes waste);
    * 500 ml of milk wasted (500 x 20 = 10000); a count finds 95 of 98 12 oz cups (-3 x 800 = -2400)."""
    day = await business_day(kasir.client, menu.unit)
    await promo(owner, menu, date.fromisoformat(day))
    counter = await create_order(
        kasir.client,
        order_body(menu.unit, menu.langsung, susu(menu), botol(menu), discount=("PERSEN", "10")),
    )
    counter = await confirmed(kasir.client, counter, "135900", "hari-konfirmasi-01")
    await pay(kasir.client, counter, "TUNAI", "100000", "hari-01-tunai")
    await pay(kasir.client, counter, "QRIS", "35900", "hari-01-qris")
    await fulfil(kasir.client, counter)
    online = await create_order(
        kasir.client, order_body(menu.unit, menu.pesan_antar, susu(menu, 2, "REGULER", "PANAS", "SAPI"))
    )
    online = await confirmed(kasir.client, online, "35000", "hari-konfirmasi-02")
    assert (online["totals"]["promo"], online["totals"]["platform_fee"]) == ("15000", "7000")
    await pay(kasir.client, online, "MARKETPLACE", "35000", "hari-02-mp")
    await fulfil(kasir.client, online)
    made = await create_order(kasir.client, order_body(menu.unit, menu.langsung, botol(menu)))
    made = await confirmed(kasir.client, made, "85000", "hari-konfirmasi-03")
    cancelled = await kasir.client.post(
        f"{ORDERS}/{made['id']}/cancel", json={"reason": "Pelanggan pergi", "stock": "SUDAH_DIBUAT"}
    )
    assert cancelled.status_code == 200, cancelled.text
    spilled = await kasir.client.post(
        WASTE,
        json={"item_id": menu.items["SUSU_SAPI"], "quantity": "500", "reason": "Susu basi"},
        headers=key("hari-waste-01"),
    )
    assert spilled.status_code == 201, spilled.text
    count = await kasir.client.post(
        STOCK_COUNTS,
        json={
            "business_unit_id": str(menu.unit),
            "lines": [{"item_id": menu.items["GELAS_12OZ"], "counted_quantity": "95"}],
            "note": None,
        },
        headers=key("hari-opname-01"),
    )
    assert count.status_code == 201, count.text
    approved = await finance.client.post(f"{STOCK_COUNTS}/{count.json()['id']}/approve", json={})
    assert approved.status_code == 200, approved.text
    return {"day": day, "counter": counter, "online": online, "made": made}


# ---------------------------------------------------------------------- the daily report
async def test_the_daily_report_adds_up_the_day_by_hand(
    owner: Member, kasir: Member, finance: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    menu = await sale_menu(owner, unit, admin_db)
    worked = await the_day(owner, kasir, finance, menu)
    day = worked["day"]
    report = await daily_report(finance.client, unit, day)
    names = await items_by_code(admin_db)

    assert (report["business_unit_id"], report["business_date"], report["status"]) == (
        str(unit),
        day,
        "provisional",
    )
    assert report["summary"] == {
        "order_count": 2,
        **figures("201000", "15000", "15100", "170900", "7000", "74800.0000", "89100"),
    }
    assert report["by_product"] == [
        {
            "product_code": "KOPI_BOTOL_1L",
            "product_name": "Kopi Botol 1L",
            "quantity": 1,
            **figures("85000", "0", "8500", "76500", "0", "30000.0000", "46500"),
        },
        {
            "product_code": "KOPI_SUSU",
            "product_name": "Kopi Susu Gula Aren",
            "quantity": 4,
            **figures("116000", "15000", "6600", "94400", "7000", "44800.0000", "42600"),
        },
    ]
    assert report["by_channel"] == [
        {
            "channel_code": "LANGSUNG",
            "channel_name": "Langsung",
            "order_count": 1,
            **figures("151000", "0", "15100", "135900", "0", "57600.0000", "78300"),
        },
        {
            "channel_code": "PESAN_ANTAR",
            "channel_name": "Pesan Antar",
            "order_count": 1,
            **figures("50000", "15000", "0", "35000", "7000", "17200.0000", "10800"),
        },
    ]
    unchecked = {"counted": None, "difference": None, "verified_by_payout": None}
    assert report["payments_by_method"] == [
        {"method": "TUNAI", "expected": "100000", **unchecked},
        {"method": "QRIS", "expected": "35900", **unchecked},
        {"method": "TRANSFER", "expected": "0", **unchecked},
        {"method": "MARKETPLACE", "expected": "35000", **unchecked, "verified_by_payout": False},
    ]
    assert (report["cash_movements"], report["unpaid_orders"], report["refunds_completed"]) == ([], [], [])
    assert report["waste"] == [
        {
            "source": "WASTE",
            "item_code": "SUSU_SAPI",
            "item_name": names["SUSU_SAPI"][0],
            "base_unit": "ML",
            "quantity": "500.000",
            "value": "10000.0000",
        },
        {
            "source": "ORDER_CANCEL",
            "item_code": "PJ_KOPI_BOTOL_1L",
            "item_name": names["PJ_KOPI_BOTOL_1L"][0],
            "base_unit": names["PJ_KOPI_BOTOL_1L"][1],
            "quantity": "1.000",
            "value": "30000.0000",
        },
    ]
    assert report["adjustments"] == [
        {
            "item_code": "GELAS_12OZ",
            "item_name": names["GELAS_12OZ"][0],
            "base_unit": "PCS",
            "quantity": "-3.000",
            "value": "-2400.0000",
        }
    ]
    assert (report["current_stock"]["low_stock"], report["current_stock"]["negative_stock"]) == ([], [])
    assert report["caveat"] == CAVEAT

    # Closed with 1000 missing from the drawer: the report is final and shows what was counted.
    closed = await finance.client.post(
        CLOSES,
        json={
            "business_unit_id": str(unit),
            "business_date": day,
            "counted": {"cash": "99000", "qris": "35900", "transfer": "0"},
            "note": "Kurang 1000",
        },
        headers=key("hari-tutup-01"),
    )
    assert closed.status_code == 201, closed.text
    final = await daily_report(owner.client, unit, day)
    assert final["status"] == "final"
    assert [
        (row["method"], row["expected"], row["counted"], row["difference"])
        for row in final["payments_by_method"]
    ] == [
        ("TUNAI", "100000", "99000", "-1000"),
        ("QRIS", "35900", "35900", "0"),
        ("TRANSFER", "0", "0", "0"),
        ("MARKETPLACE", "35000", None, None),
    ]
    assert final["summary"] == report["summary"]

    # The marketplace paid out the day: its money counts as verified.
    payout = await finance.client.post(
        PAYOUTS,
        json={
            "business_unit_id": str(unit),
            "channel_id": menu.pesan_antar["id"],
            "period_start": day,
            "period_end": day,
            "amount": "28000",
            "bank_reference": "MUTASI-HARI-01",
        },
        headers=key("hari-cair-01"),
    )
    assert payout.status_code == 201, payout.text
    verified = await daily_report(finance.client, unit, day)
    assert verified["payments_by_method"][3] == {
        "method": "MARKETPLACE",
        "expected": "35000",
        "counted": None,
        "difference": None,
        "verified_by_payout": True,
    }


async def test_the_daily_report_lists_the_drawer_unpaid_orders_refunds_and_stock(
    owner: Member, kasir: Member, finance: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    menu = await sale_menu(owner, unit, admin_db, stock={"PJ_KOPI_BOTOL_1L": None})
    day = await business_day(kasir.client, unit)
    for kind, amount, reason, tag in (
        ("MODAL_AWAL", "200000", "Uang kembalian", "01"),
        ("KAS_KELUAR", "15000", "Beli es batu", "02"),
        ("KAS_KELUAR", "5000", "Salah catat", "03"),
    ):
        entry = await kasir.client.post(
            CASH,
            json={"business_unit_id": str(unit), "kind": kind, "amount": amount, "reason": reason},
            headers=key(f"laci-{tag}-entry"),
        )
        assert entry.status_code == 201, entry.text
    reversed_entry = await kasir.client.post(f"{CASH}/{entry.json()['id']}/reverse", json={"reason": "Dobel"})
    assert reversed_entry.status_code == 200, reversed_entry.text

    paid = await create_order(kasir.client, order_body(unit, menu.langsung, susu(menu), botol(menu)))
    paid = await confirmed(kasir.client, paid, "151000", "laci-konfirmasi-01")
    await pay(kasir.client, paid, "TUNAI", "151000", "laci-01")
    await fulfil(kasir.client, paid)
    asked = await kasir.client.post(
        f"{ORDERS}/{paid['id']}/refunds",
        json={"amount": "33000", "method": "TUNAI", "reason": "Kopi tumpah"},
        headers=key("laci-refund-01"),
    )
    assert asked.status_code == 201, asked.text
    for who, action in ((owner, "approve"), (kasir, "complete")):
        moved = await who.client.post(f"{REFUNDS}/{asked.json()['id']}/{action}", json={})
        assert moved.status_code == 200, moved.text
    customer = await create_customer(kasir.client, unit, "Bu Sari")
    later = await create_order(kasir.client, order_body(unit, menu.langsung, botol(menu)))
    later = await confirmed(kasir.client, later, "85000", "laci-konfirmasi-02")
    await fulfil(kasir.client, later, pay_later=True, customer_id=customer["id"])

    cup = await admin_db.fetchrow(
        "SELECT version FROM app.kopi_items WHERE id = $1", uuid.UUID(menu.items["KOPI"])
    )
    low = await owner.client.patch(
        f"{ITEMS}/{menu.items['KOPI']}", json={"expected_version": cup["version"], "min_stock": "2000"}
    )
    assert low.status_code == 200, low.text

    report = await daily_report(finance.client, unit, day)
    assert [
        (row["kind"], row["amount"], row["reason"], row["status"]) for row in report["cash_movements"]
    ] == [
        ("MODAL_AWAL", "200000", "Uang kembalian", "TERCATAT"),
        ("KAS_KELUAR", "15000", "Beli es batu", "TERCATAT"),
        ("KAS_KELUAR", "5000", "Salah catat", "DIBALIK"),
    ]
    # 200000 float + 151000 paid - 33000 refunded - 15000 paid out
    assert report["payments_by_method"][0] == {
        "method": "TUNAI",
        "expected": "303000",
        "counted": None,
        "difference": None,
        "verified_by_payout": None,
    }
    assert report["payments_by_method"][3]["verified_by_payout"] is None  # no marketplace money today
    assert report["unpaid_orders"] == [
        {
            "order_id": later["id"],
            "number": later["number"],
            "channel_code": "LANGSUNG",
            "total": "85000",
            "received": "0",
            "pay_later": True,
        }
    ]
    assert report["refunds_completed"] == [
        {
            "order_id": paid["id"],
            "order_number": paid["number"],
            "method": "TUNAI",
            "amount": "33000",
            "reason": "Kopi tumpah",
        }
    ]
    # KOPI: 1000 g seeded, 52 g used, below its new 2000 g minimum; the bottles were sold from nothing.
    assert report["current_stock"]["low_stock"] == [
        {
            "item_code": "KOPI",
            "item_name": "Kopi",
            "base_unit": "GRAM",
            "on_hand": "948.000",
            "min_stock": "2000.000",
        }
    ]
    assert [(row["item_code"], row["on_hand"]) for row in report["current_stock"]["negative_stock"]] == [
        ("PJ_KOPI_BOTOL_1L", "-2.000")
    ]
    assert report["current_stock"]["as_of"] is not None


async def test_the_day_in_words_compares_with_the_sales_days_of_the_week_before(
    harness: Harness, owner: Member, finance: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    """``summary_text`` is written by code from the same report (docs/phase-6/DESIGN.md section 5.3)."""
    menu = await sale_menu(owner, unit, admin_db, stock={"PJ_KOPI_BOTOL_1L": ("99", "30000")})
    # 8 days ago is outside the week; the shop was shut 1, 4, 5 and 7 days ago.
    for ago, bottles in ((8, 9), (6, 1), (3, 2), (2, 3), (0, 1)):
        harness.clock.offset = -timedelta(days=ago)
        (owner,) = await relogin(harness, owner)
        order = await create_order(owner.client, order_body(unit, menu.langsung, botol(menu, bottles)))
        order = await confirmed(owner.client, order, str(85000 * bottles), f"kalimat-{ago}")
        await pay(owner.client, order, "TUNAI", str(85000 * bottles), f"kalimat-{ago}")
        await fulfil(owner.client, order)
        if ago == 2:  # cancelled: no part of that day
            lost = await create_order(owner.client, order_body(unit, menu.langsung, botol(menu, 5)))
            await confirmed(owner.client, lost, "425000", "kalimat-batal")
            gone = await owner.client.post(
                f"{ORDERS}/{lost['id']}/cancel", json={"reason": "Salah catat", "stock": "BELUM_DIBUAT"}
            )
            assert gone.status_code == 200, gone.text
    today = await business_day(owner.client, unit)
    report = await daily_report(finance.client, unit, today)
    assert report["summary_text"] == (
        "Sementara, hari belum ditutup. Penjualan bersih Rp 85.000 dari 1 pesanan."
    )

    await admin_db.execute("UPDATE app.kopi_items SET min_stock = 99999 WHERE code = 'SUSU_SAPI'")
    name = (await items_by_code(admin_db))["SUSU_SAPI"][0]
    closed = await finance.client.post(
        CLOSES,
        json={
            "business_unit_id": str(unit),
            "business_date": today,
            "counted": {"cash": "80000", "qris": "0", "transfer": "0"},
            "note": "Kurang 5000",
        },
        headers=key("kalimat-tutup"),
    )
    assert closed.status_code == 201, closed.text
    # (85,000 + 170,000 + 255,000) / 3 days with sales = 170,000 a day
    report = await daily_report(finance.client, unit, today)
    assert report["summary_text"] == (
        "Penjualan bersih Rp 85.000 dari 1 pesanan, 50% di bawah rata-rata 7 hari. Kas kurang Rp 5.000. "
        f"{name} di bawah minimum."
    )

    two_ago = (date.fromisoformat(today) - timedelta(days=2)).isoformat()
    past = await daily_report(finance.client, unit, two_ago)
    assert past["summary_text"].endswith(f"Stok saat ini: {name} di bawah minimum.")

    yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    shut = await daily_report(finance.client, unit, yesterday)
    assert shut["summary_text"].startswith("Sementara, hari belum ditutup. Tidak ada pesanan.")


async def test_two_days_with_orders_are_too_few_to_compare_with(
    harness: Harness, owner: Member, unit: uuid.UUID, admin_db: asyncpg.Connection
) -> None:
    menu = await sale_menu(owner, unit, admin_db)
    for ago in (3, 2, 0):
        harness.clock.offset = -timedelta(days=ago)
        (owner,) = await relogin(harness, owner)
        order = await create_order(owner.client, order_body(unit, menu.langsung, botol(menu)))
        order = await confirmed(owner.client, order, "85000", f"hari-sepi-{ago}")
        await pay(owner.client, order, "QRIS", "85000", f"hari-sepi-{ago}")
        await fulfil(owner.client, order)
    today = await business_day(owner.client, unit)
    closed = await owner.client.post(
        CLOSES,
        json={
            "business_unit_id": str(unit),
            "business_date": today,
            "counted": {"cash": "0", "qris": "85000", "transfer": "0"},
            "note": None,
        },
        headers=key("sepi-tutup-hari"),
    )
    assert closed.status_code == 201, closed.text
    report = await daily_report(owner.client, unit, today)
    assert report["summary_text"] == "Penjualan bersih Rp 85.000 dari 1 pesanan."


async def test_a_list_cut_at_the_row_limit_says_so(
    kasir: Member, finance: Member, unit: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Totals come from their own sums, but a list that stops at the row limit is named in ``truncated``, so a
    final report is never read as complete when it is not (M3 review I-4)."""
    monkeypatch.setattr("app.domains.kopi.reports.ROWS_LIMIT", 2)
    today = await business_day(kasir.client, unit)
    for index, (kind, amount) in enumerate((("MODAL_AWAL", "200000"), ("KAS_KELUAR", "10000"))):
        body = {"business_unit_id": str(unit), "kind": kind, "amount": amount, "reason": "Laci pagi"}
        recorded = await kasir.client.post(CASH, json=body, headers=key(f"laporan-batas-{index}"))
        assert recorded.status_code == 201, recorded.text
    whole = await daily_report(finance.client, unit, today)
    assert (len(whole["cash_movements"]), whole["truncated"]) == (2, [])

    body = {"business_unit_id": str(unit), "kind": "KAS_KELUAR", "amount": "5000", "reason": "Es batu"}
    recorded = await kasir.client.post(CASH, json=body, headers=key("laporan-batas-2"))
    assert recorded.status_code == 201, recorded.text
    cut = await daily_report(finance.client, unit, today)
    assert (len(cut["cash_movements"]), cut["truncated"]) == (2, ["cash_movements"])


async def test_a_later_price_or_cost_never_changes_an_old_daily_report(
    harness: Harness,
    owner: Member,
    kasir: Member,
    finance: Member,
    unit: uuid.UUID,
    admin_db: asyncpg.Connection,
) -> None:
    menu = await sale_menu(owner, unit, admin_db)
    harness.clock.offset = -timedelta(days=1)  # the worked day is yesterday's business date
    worked = await the_day(owner, kasir, finance, menu)
    customer = await create_customer(kasir.client, unit, "Pak Budi")
    later = await create_order(kasir.client, order_body(unit, menu.langsung, botol(menu)))
    later = await confirmed(kasir.client, later, "85000", "hari-konfirmasi-04")
    await fulfil(kasir.client, later, pay_later=True, customer_id=customer["id"])
    before = await daily_report(finance.client, unit, worked["day"])
    assert [row["number"] for row in before["unpaid_orders"]] == [later["number"]]

    harness.clock.offset = timedelta(0)
    owner, kasir, finance = await relogin(harness, owner, kasir, finance)
    today = await business_day(kasir.client, unit)
    assert today != worked["day"]
    await publish_price(owner.client, menu.botol["id"], "90000")
    await publish_price(owner.client, menu.kopi_susu["id"], "27000", option_add_ons=KOPI_SUSU_ADD_ONS)
    receipt = await kasir.client.post(
        RECEIPTS,
        json=receipt_body(
            unit,
            [receipt_line(menu.items["SUSU_SAPI"], "10", "PURCHASE", "300000")],  # 30 per ml, was 20
            received_on=today,
        ),
        headers=key("hari-baru-terima-01"),
    )
    assert receipt.status_code == 201, receipt.text
    await pay(kasir.client, later, "TUNAI", "85000", "hari-baru-lunas-01")  # paid today, not on the day

    after = await daily_report(finance.client, unit, worked["day"])

    def frozen(report: dict[str, Any]) -> dict[str, Any]:
        return {name: value for name, value in report.items() if name != "current_stock"}

    assert frozen(after) == frozen(before)
    assert after["summary"]["hpp"] == "104800.0000"


async def test_reports_are_for_finance_and_the_owner_within_366_days(
    kasir: Member,
    finance: Member,
    owner: Member,
    outsider: Member,
    unit: uuid.UUID,
    admin_db: asyncpg.Connection,
) -> None:
    day = date.fromisoformat(await business_day(finance.client, unit))
    assert error_of(await daily(kasir.client, unit, str(day))) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, kasir.user.id) == (
        "permission_denied",
        "kopi.report.daily",
        "kopi.reports.read",
    )
    week = (str(day - timedelta(days=6)), str(day))
    assert error_of(await period(kasir.client, unit, *week)) == (403, "PERMISSION_DENIED")
    assert error_of(await period(kasir.client, unit, *week, csv_file=True)) == (403, "PERMISSION_DENIED")
    assert error_of(await daily(outsider.client, unit, str(day))) == (403, "SCOPE_DENIED")
    assert field_errors(await daily(finance.client, unit, str(day + timedelta(days=1)))) == [
        ("business_date", "in_future")
    ]
    long = (str(day - timedelta(days=366)), str(day))
    assert error_of(await period(finance.client, unit, *long)) == (400, "PERIOD_TOO_LONG")
    assert error_of(await period(finance.client, unit, *long, csv_file=True)) == (400, "PERIOD_TOO_LONG")
    empty = await daily_report(owner.client, unit, str(day))
    assert empty["summary"] == {"order_count": 0, **figures("0", "0", "0", "0", "0", "0.0000", "0")}
    assert (empty["by_product"], empty["by_channel"], empty["waste"]) == ([], [], [])
    assert (
        await admin_db.fetchval("SELECT count(*) FROM app.audit_logs WHERE action = 'kopi.report.exported'")
        == 0
    )


# ---------------------------------------------------------------------- the period report and its CSV
async def test_the_period_report_adds_up_each_day_and_exports_a_safe_csv(
    harness: Harness,
    owner: Member,
    kasir: Member,
    finance: Member,
    unit: uuid.UUID,
    admin_db: asyncpg.Connection,
) -> None:
    menu = await sale_menu(owner, unit, admin_db)
    trick = await create_product(owner.client, unit, "KOPI_JAHIL", kind="STOK", name='=HYPERLINK("x")')
    await publish_price(owner.client, trick["id"], "10000")
    await seed_balance(admin_db, trick["stock_item_id"], "5", "15000")  # sold at a loss of 5000

    harness.clock.offset = -timedelta(days=1)
    yesterday = await business_day(kasir.client, unit)
    first = await create_order(kasir.client, order_body(unit, menu.langsung, botol(menu)))
    first = await confirmed(kasir.client, first, "85000", "periode-konfirmasi-01")
    await pay(kasir.client, first, "TUNAI", "85000", "periode-01")
    await fulfil(kasir.client, first)

    harness.clock.offset = timedelta(0)
    owner, kasir, finance = await relogin(harness, owner, kasir, finance)
    today = await business_day(kasir.client, unit)
    loss = await create_order(kasir.client, order_body(unit, menu.langsung, order_line(trick["id"])))
    await confirmed(kasir.client, loss, "10000", "periode-konfirmasi-02")
    online = await create_order(kasir.client, order_body(unit, menu.pesan_antar, botol(menu)))
    await confirmed(kasir.client, online, "85000", "periode-konfirmasi-03")
    payout = await finance.client.post(
        PAYOUTS,
        json={
            "business_unit_id": str(unit),
            "channel_id": menu.pesan_antar["id"],
            "period_start": yesterday,
            "period_end": today,
            "amount": "68500",
            "bank_reference": "MUTASI-PERIODE-01",
        },
        headers=key("periode-cair-01"),
    )
    assert payout.status_code == 201, payout.text

    response = await period(finance.client, unit, yesterday, today)
    assert response.status_code == 200, response.text
    report = response.json()
    assert (report["start"], report["end"], report["caveat"]) == (yesterday, today, CAVEAT)
    assert report["summary"] == {
        "order_count": 3,
        **figures("180000", "0", "0", "180000", "17000", "75000.0000", "88000"),
    }
    assert [
        (row["business_date"], row["status"], row["order_count"], row["net"], row["gross_profit"])
        for row in report["by_day"]
    ] == [(yesterday, "provisional", 1, "85000", "55000"), (today, "provisional", 2, "95000", "33000")]
    assert [
        (row["product_code"], row["quantity"], row["net"], row["gross_profit"])
        for row in report["by_product"]
    ] == [
        ("KOPI_BOTOL_1L", 2, "170000", "93000"),
        ("KOPI_JAHIL", 1, "10000", "-5000"),
    ]
    assert report["payouts"] == [
        {
            "channel_code": "PESAN_ANTAR",
            "channel_name": "Pesan Antar",
            "period_start": yesterday,
            "period_end": today,
            "expected": "68000",
            "amount": "68500",
            "difference": "500",
        }
    ]

    exported = await period(finance.client, unit, yesterday, today, csv_file=True)
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"] == "text/csv; charset=utf-8"
    assert exported.headers["content-disposition"] == (
        f'attachment; filename="kopi-laporan-periode-{yesterday}-{today}.csv"'
    )
    body = exported.content.decode("utf-8-sig")
    assert '"\'=HYPERLINK(""x"")"' in body
    rows = list(csv.reader(io.StringIO(body, newline="")))
    assert rows[0][0] == "tanggal"
    assert rows[1:-1] == [
        [
            yesterday,
            "KOPI_BOTOL_1L",
            "Kopi Botol 1L",
            "Langsung",
            "1",
            "85000",
            "0",
            "0",
            "85000",
            "0",
            "30000",
            "55000",
        ],
        [
            today,
            "KOPI_BOTOL_1L",
            "Kopi Botol 1L",
            "Pesan Antar",
            "1",
            "85000",
            "0",
            "0",
            "85000",
            "17000",
            "30000",
            "38000",
        ],
        [
            today,
            "KOPI_JAHIL",
            '\'=HYPERLINK("x")',
            "Langsung",
            "1",
            "10000",
            "0",
            "0",
            "10000",
            "0",
            "15000",
            "-5000",
        ],
    ]
    assert rows[-1] == ["Catatan", CAVEAT]
    assert all(line.startswith('"') for line in body.split("\r\n") if line)
    assert await client_events(admin_db, "kopi_report", str(unit), "kopi.report.exported") == [
        (
            "kopi.report.exported",
            finance.user.id,
            {"report": "period", "start": yesterday, "end": today, "rows": 3},
        )
    ]
