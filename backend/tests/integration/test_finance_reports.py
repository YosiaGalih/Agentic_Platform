"""The figures of the company (docs/phase-9/DESIGN.md sections 3 and 5): one month over the three units, every
sum worked out by hand below, and who sees what of it. Every figure is added up from the rows a click on it
lists, so the two are compared as well."""

from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import Harness, SeedUser
from tests.integration.test_campaigns import wib
from tests.integration.test_client_reports import invoices
from tests.integration.test_finance_expenses import bill, move, record, recorded
from tests.integration.test_insights_overview import (
    LAST_MONTH,
    THIS_MONTH,
    fresh,
    in_month,
    label,
    set_day,
)
from tests.integration.test_kopi_reports import CASH, PAYOUTS, REFUNDS, the_day
from tests.support.agents import signed_in
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import accepted_project, create_client, ready_unit, seed_payment, seed_refund
from tests.support.creative import Member
from tests.support.kopi import (
    KOPI,
    ORDERS,
    RECEIPTS,
    STOCK_COUNTS,
    WASTE,
    botol,
    confirmed,
    create_customer,
    create_order,
    fulfil,
    key,
    order_body,
    pay,
    receipt_body,
    receipt_line,
    sale_menu,
    seed_balance,
)
from tests.support.royalties import csv_file, line, posted

FINANCE = "/api/v1/finance"
TODAY = in_month(THIS_MONTH, 5)


async def ok(response: httpx.Response, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


async def read(who: Member, page: str, **query: Any) -> dict[str, Any]:
    return await ok(await who.client.get(f"{FINANCE}/{page}", params=query))


def unit_of(page: dict[str, Any], code: str) -> dict[str, Any]:
    [found] = [unit for unit in page["units"] if unit["code"] == code]
    return dict(found)


def amounts(unit: dict[str, Any]) -> dict[str, str]:
    return {row["key"]: row["amount"] for row in unit["lines"]}


def before(unit: dict[str, Any]) -> dict[str, str]:
    return {row["key"]: row["previous"] for row in unit["lines"] if row["previous"] != "0"}


@dataclass
class Company:
    owner: Member  # of the shop; ``of`` turns the same person to another unit
    finance: Member
    units: dict[str, uuid.UUID]

    def of(self, who: Member, code: str) -> Member:
        return Member(who.user, who.client, self.units[code])


@pytest.fixture
async def company(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> Company:
    """The month of the example. What must not be counted stands beside what must."""
    kopi = business_units["KOPI_RETAIL"]
    set_day(harness, in_month(LAST_MONTH, 20))
    owner_user, client = await signed_in(harness, seed_user, "pemilik", ("owner", None))
    owner = Member(owner_user, client, kopi)
    finance_user, client = await signed_in(harness, seed_user, "keuangan", ("finance", None))
    finance = Member(finance_user, client, kopi)
    kasir_user, client = await signed_in(harness, seed_user, "kasir", ("sales_cs", "KOPI_RETAIL"))
    kasir = Member(kasir_user, client, kopi)
    here = Company(owner, finance, business_units)

    # ---- the month before: one bottle (85000, HPP 30000), a cost of 250000 that was paid this month.
    menu = await sale_menu(owner, kopi, admin_db)
    sold = await create_order(kasir.client, order_body(kopi, menu.langsung, botol(menu)))
    sold = await confirmed(kasir.client, sold, "85000", "bulan-lalu-01")
    await pay(kasir.client, sold, "TUNAI", "85000", "bulan-lalu-01")
    earlier = in_month(LAST_MONTH, 20)
    water = await bill(owner, earlier, TODAY, kind="UTILITAS", amount="250000", payee="PDAM")

    # ---- the shop on the 5th: see ``the_day`` (net 170900, fee 7000, HPP 74800, waste 40000, count -2400).
    set_day(harness, TODAY)
    owner = here.owner = await fresh(harness, owner)
    finance = here.finance = await fresh(harness, finance)
    kasir = await fresh(harness, kasir)
    worked = await the_day(owner, kasir, finance, menu)
    # An order that was paid, called off before it was made and given back: no sale, no waste, money in and
    # out.
    gone = await create_order(kasir.client, order_body(kopi, menu.langsung, botol(menu)))
    gone = await confirmed(kasir.client, gone, "85000", "batal-01")
    wrong = await kasir.client.post(
        f"{ORDERS}/{gone['id']}/payments",
        json={"method": "QRIS", "amount": "85000", "reference": "REF-SALAH"},
        headers=key("bayar-salah-01"),
    )
    assert wrong.status_code == 201, wrong.text
    await ok(
        await owner.client.post(
            f"{KOPI}/payments/{wrong.json()['payments'][-1]['id']}/reverse", json={"reason": "Salah catat"}
        )
    )
    await ok(
        await kasir.client.post(
            f"{ORDERS}/{gone['id']}/cancel", json={"reason": "Batal", "stock": "BELUM_DIBUAT"}
        )
    )
    for order, amount, method in (
        (worked["counter"], "20000", "TUNAI"),
        (worked["online"], "5000", "MARKETPLACE"),
    ):
        asked = await owner.client.post(
            f"{ORDERS}/{order['id']}/refunds",
            json={"amount": amount, "method": method, "reason": "Pesanan tumpah"},
            headers=key(f"kembali-{amount}-01"),
        )
        for step in ("approve", "complete"):
            await ok(await owner.client.post(f"{REFUNDS}/{(await ok(asked, 201))['id']}/{step}", json={}))
    entries = {}
    for kind, amount, reason in (
        ("MODAL_AWAL", "200000", "Uang kembalian"),
        ("KAS_KELUAR", "50000", "Es batu"),
        ("KAS_KELUAR", "9999", "Salah tulis"),
        ("PENGAMBILAN_OWNER", "100000", "Diambil Owner"),
    ):
        made = await owner.client.post(
            CASH,
            json={"business_unit_id": str(kopi), "kind": kind, "amount": amount, "reason": reason},
            headers=key(f"laci-{amount}-01"),
        )
        entries[reason] = (await ok(made, 201))["id"]
    await ok(
        await owner.client.post(f"{CASH}/{entries['Salah tulis']}/reverse", json={"reason": "Salah tulis"})
    )
    for source, total in (("KAS_LACI", "40000"), ("TRANSFER", "300000")):
        await ok(
            await kasir.client.post(
                RECEIPTS,
                json=receipt_body(
                    kopi,
                    [receipt_line(menu.items["GELAS_12OZ"], "50", "BASE", total)],
                    received_on=str(TODAY),
                    payment_source=source,
                ),
                headers=key(f"barang-{source}-01"),
            ),
            201,
        )
    await ok(
        await finance.client.post(
            PAYOUTS,
            json={
                "business_unit_id": str(kopi),
                "channel_id": menu.pesan_antar["id"],
                "period_start": str(TODAY),
                "period_end": str(TODAY),
                "amount": "23000",
                "bank_reference": "MUTASI-01",
            },
            headers=key("cair-01-01"),
        ),
        201,
    )
    # Costs of the shop: rent paid, a bill still open, one that waits, one that was taken back.
    await ok(await move(owner, water["id"], "pay", paid_on=str(TODAY), payment_method="TUNAI"))
    await recorded(finance, TODAY, kind="SEWA", amount="1500000")
    await bill(finance, TODAY, TODAY + timedelta(days=9), kind="UTILITAS", amount="400000", payee="PLN")
    await recorded(finance, TODAY, kind="GAJI", amount="3000000", payee="Barista")
    mistake = await recorded(finance, TODAY, kind="TRANSPORT", amount="75000", payee="Ojek")
    await ok(await move(finance, mistake["id"], "reverse", reason="Salah unit"))

    # ---- clients: 4900000 received (100000 more was withheld), 200000 given back, 750000 spent.
    boss = here.of(owner, "CLIENT_SERVICES")
    await ready_unit(boss)
    quote, project = await accepted_project(harness, boss, boss, await create_client(boss.client, boss.unit))
    dp, final = await invoices(admin_db, quote, boss.user.id, amount="5000000")
    by = {"recorded_by": boss.user.id, "verified_by": boss.user.id}
    await seed_payment(admin_db, dp, cash="4000000", received_on=in_month(LAST_MONTH, 28), **by)
    await seed_payment(
        admin_db, final, cash="4900000", withholding="100000", received_on=in_month(THIS_MONTH, 3), **by
    )
    await seed_payment(
        admin_db, dp, cash="1", status="PENDING_VERIFICATION", recorded_by=boss.user.id, received_on=TODAY
    )
    refund = {"requested_by": boss.user.id, "decided_by": boss.user.id}
    await seed_refund(admin_db, project["id"], amount="200000", status="COMPLETED", paid_on=TODAY, **refund)
    await seed_refund(admin_db, project["id"], amount="7", status="APPROVED", **refund)
    await recorded(boss, TODAY, kind="JASA", amount="750000", payee="Pengisi suara")

    # ---- stock: rupiah and dollars of posted statements only; a subscription.
    seller, checker = here.of(owner, "STOCK_VIDEO"), here.of(finance, "STOCK_VIDEO")
    await posted(
        seller,
        checker,
        csv_file(
            line(date=str(in_month(LAST_MONTH, 9)), gross="9.00", tax="2.00", net="7.00"),
            line(date=str(in_month(THIS_MONTH, 2)), gross="5.00", tax="1.00", net="4.00", ref="a"),
            line(date=str(in_month(THIS_MONTH, 3)), gross="", tax="", net="50000", currency="IDR", ref="b"),
        ),
    )
    await recorded(seller, TODAY, kind="LANGGANAN", amount="120000", payment_method="KARTU")

    # ---- the whole company: the office, and a permit that is not paid yet.
    await recorded(owner, TODAY, business_unit_id=None, amount="600000", payee="Kantor")
    due = TODAY + timedelta(days=20)
    await bill(owner, TODAY, due, business_unit_id=None, kind="PAJAK_IZIN", amount="90000", payee="Dinas")
    return here


# ---------------------------------------------------------------------- the example month
async def test_the_result_of_each_unit_is_the_sum_worked_out_by_hand(company: Company) -> None:
    page = await read(company.owner, "statement", month=label(THIS_MONTH))

    assert (page["month"], page["running"], page["locked"]) == (label(THIS_MONTH), True, False)
    kopi = unit_of(page, "KOPI_RETAIL")
    assert amounts(kopi) == {
        "KOPI_SALES": "170900",
        "KOPI_PLATFORM_FEE": "-7000",
        "KOPI_HPP": "-74800",
        "KOPI_WASTE": "-40000",  # milk 10000, a bottle made for nobody 30000
        "KOPI_STOCK_DIFFERENCE": "-2400",
        "KOPI_REFUNDS": "-25000",  # 20000 from the drawer, 5000 through the marketplace
        "KOPI_DRAWER": "-50000",  # not what goods took out of the drawer
        "COSTS": "-1900000",  # rent and electricity; not what waits, nor what was taken back
    }
    # 170900 - 7000 - 74800 - 40000 - 2400 - 25000 - 50000 - 1900000
    assert (kopi["result"], kopi["costs_recorded"]) == ("-1928300", True)
    assert kopi["waiting"] == {"amount": "3000000", "count": 1}
    assert before(kopi) == {"KOPI_SALES": "85000", "KOPI_HPP": "-30000", "COSTS": "-250000"}
    assert (kopi["previous_result"], kopi["previous_costs_recorded"]) == ("-195000", True)
    assert kopi["costs"] == [{"kind": "SEWA", "amount": "1500000"}, {"kind": "UTILITAS", "amount": "400000"}]

    clients = unit_of(page, "CLIENT_SERVICES")
    assert amounts(clients) == {
        "CLIENT_RECEIVED": "4900000",
        "CLIENT_REFUNDS": "-200000",
        "COSTS": "-750000",
    }
    assert (clients["result"], clients["previous_result"]) == ("3950000", "4000000")
    assert (clients["costs_recorded"], clients["previous_costs_recorded"]) == (True, False)

    stock = unit_of(page, "STOCK_VIDEO")
    assert amounts(stock) == {"STOCK_ROYALTIES": "50000", "COSTS": "-120000"}
    assert (stock["result"], stock["previous_result"]) == ("-70000", "0")
    assert stock["other_currencies"] == [{"currency": "USD", "amount": "4.0000", "previous": "7.0000"}]

    assert page["company"] == {
        "amount": "-690000",
        "previous": "0",
        "waiting": {"amount": "0", "count": 0},
        "costs": [{"kind": "PAJAK_IZIN", "amount": "90000"}, {"kind": "SEWA", "amount": "600000"}],
        "sources": True,
    }
    assert "total" not in page  # the units count a sale at different moments


async def test_the_cash_flow_counts_rupiah_that_moved(company: Company) -> None:
    page = await read(company.owner, "cash-flow", month=label(THIS_MONTH))

    kopi = unit_of(page, "KOPI_RETAIL")
    assert amounts(kopi) == {
        "KOPI_PAYMENTS": "135900",  # not the 35000 of the marketplace, nor what was reversed
        "KOPI_PAYOUTS": "23000",
        "KOPI_GOODS": "-340000",  # those from the drawer once
        "KOPI_DRAWER": "-50000",
        "KOPI_MONEY_BACK": "-20000",  # not the 5000 the marketplace gives back itself
        "COSTS_PAID": "-1750000",  # rent, and the water of the month before
    }
    assert (kopi["money_in"], kopi["money_out"], kopi["net"]) == ("158900", "-2160000", "-2001100")
    assert (kopi["previous_in"], kopi["previous_out"], kopi["previous_net"]) == ("85000", "0", "85000")
    clients = unit_of(page, "CLIENT_SERVICES")
    assert amounts(clients) == {
        "CLIENT_RECEIVED": "4900000",
        "CLIENT_REFUNDS": "-200000",
        "COSTS_PAID": "-750000",
    }
    assert amounts(unit_of(page, "STOCK_VIDEO")) == {"COSTS_PAID": "-120000"}
    assert (page["company"]["amount"], page["company"]["previous"]) == ("-600000", "0")
    # 158900 + 4900000 in; 2160000 + 950000 + 120000 + 600000 out
    assert page["total"] == {
        "money_in": "5058900",
        "money_out": "-3830000",
        "net": "1228900",
        "previous_in": "4085000",
        "previous_out": "0",
        "previous_net": "4085000",
    }
    assert page["every_unit"] is True
    assert page["royalties_left_out"] == [
        {"currency": "IDR", "amount": "50000.0000", "previous": None},
        {"currency": "USD", "amount": "4.0000", "previous": "7.0000"},
    ]
    assert page["royalties_without_net"] == []
    # Barista's wages left the account and wait for the Owner: named, not counted.
    nothing = {"amount": "0", "count": 0}
    assert (kopi["waiting"], kopi["declined"]) == ({"amount": "3000000", "count": 1}, nothing)
    assert (page["company"]["waiting"], page["company"]["declined"]) == (nothing, nothing)


async def test_a_figure_opens_the_rows_it_was_added_up_from(company: Company) -> None:
    for page in ("statement", "cash-flow"):
        shown = await read(company.owner, page, month=label(THIS_MONTH))
        for unit in shown["units"]:
            for row in unit["lines"]:
                assert row["sources"] is True
                found = await read(
                    company.owner,
                    "sources",
                    business_unit_id=unit["business_unit_id"],
                    line=row["key"],
                    month=label(THIS_MONTH),
                )
                assert sum(Decimal(item["amount"]) for item in found["items"]) == Decimal(row["amount"])
                assert (found["amount"], found["truncated"]) == (row["amount"], False)
                assert {item["day"][:7] for item in found["items"]} <= {label(THIS_MONTH)}
    kopi = str(company.units["KOPI_RETAIL"])
    sales = await read(
        company.owner, "sources", business_unit_id=kopi, line="KOPI_SALES", month=label(THIS_MONTH)
    )
    assert sorted((row["type"], row["amount"]) for row in sales["items"]) == [
        ("KOPI_ORDER", "135900"),
        ("KOPI_ORDER", "35000"),
    ]
    assert all(row["label"] and uuid.UUID(row["id"]) for row in sales["items"])
    last = await read(
        company.owner, "sources", business_unit_id=kopi, line="KOPI_SALES", month=label(LAST_MONTH)
    )
    assert [row["amount"] for row in last["items"]] == ["85000"]
    shared = await read(company.owner, "sources", company=True, line="COSTS", month=label(THIS_MONTH))
    assert shared["amount"] == "-690000"


async def test_the_pages_are_exported_with_safe_cells(company: Company, admin_db: asyncpg.Connection) -> None:
    def cells(response: httpx.Response) -> list[list[str]]:
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/csv")
        return list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))

    month = {"month": label(THIS_MONTH)}
    statement = cells(await company.owner.client.get(f"{FINANCE}/statement.csv", params=month))
    assert statement[0] == ["Bulan", "Unit", "Baris", "Dasar", "Mata uang", "Jumlah", "Bulan sebelumnya"]
    results = [row for row in statement if row[2] == "Hasil operasional"]
    assert [(row[5], row[6]) for row in results] == [
        ("3950000", "4000000"),
        ("-1928300", "-195000"),
        ("-70000", "0"),
    ]
    assert [row[5] for row in statement if row[1] == "Bersama"] == ["-690000"]
    assert [row[4:] for row in statement if row[2] == "Royalti"] == [["USD", "4.0000", "7.0000"]]
    flow = cells(await company.owner.client.get(f"{FINANCE}/cash-flow.csv", params=month))
    assert [row[5] for row in flow if row[1] == "Semua"] == ["5058900", "-3830000", "1228900"]
    assert [row[2:6] for row in flow if row[3] == "Belum dihitung"] == [
        ["Sudah dibayar, menunggu persetujuan (1 biaya)", "Belum dihitung", "IDR", "3000000"]
    ]
    exported = await admin_db.fetch(
        "SELECT resource_id, safe_metadata::text AS said FROM app.audit_logs "
        "WHERE action = 'finance.report.exported' AND actor_user_id = $1 ORDER BY occurred_at",
        company.owner.user.id,
    )
    assert [row["resource_id"] for row in exported] == ["statement", "cash_flow"]
    assert all("1928300" not in row["said"] for row in exported)


# ---------------------------------------------------------------------- who sees what
async def test_a_role_in_one_unit_sees_that_unit_and_nothing_of_the_others(
    harness: Harness, seed_user: SeedUser, company: Company, admin_db: asyncpg.Connection
) -> None:
    user, client = await signed_in(harness, seed_user, "fin_kopi", ("finance", "KOPI_RETAIL"))
    who = Member(user, client, company.units["KOPI_RETAIL"])
    month = label(THIS_MONTH)

    page = await read(who, "statement", month=month)
    assert [unit["code"] for unit in page["units"]] == ["KOPI_RETAIL"]
    assert (page["company"], page["every_unit"]) == (None, False)
    flow = await read(who, "cash-flow", month=month)
    assert (flow["company"], flow["every_unit"]) == (None, False)
    assert flow["total"]["net"] == unit_of(flow, "KOPI_RETAIL")["net"] == "-2001100"
    assert flow["royalties_left_out"] == []
    exported = await who.client.get(f"{FINANCE}/statement.csv", params={"month": month})
    assert "Bersama" not in exported.text
    owed = await read(who, "receivables")
    assert (owed["clients"], owed["kopi"] is None) == (None, False)

    clients = str(company.units["CLIENT_SERVICES"])
    for page_name in ("statement", "cash-flow", "receivables"):
        refused = await who.client.get(f"{FINANCE}/{page_name}", params={"business_unit_id": clients})
        assert error_of(refused) == (403, "SCOPE_DENIED")
    for query in ({"business_unit_id": clients}, {"company": True}):
        refused = await who.client.get(
            f"{FINANCE}/sources", params={"line": "COSTS", "month": month, **query}
        )
        assert error_of(refused) == (403, "SCOPE_DENIED")
        assert (await last_denial(admin_db, who.user.id))[1:] == ("finance.report.sources", "finance.read")


async def test_the_auditor_sees_the_figures_but_opens_only_what_their_role_reads(
    harness: Harness, seed_user: SeedUser, company: Company, admin_db: asyncpg.Connection
) -> None:
    user, client = await signed_in(harness, seed_user, "auditor", ("viewer_auditor", None))
    who = Member(user, client, company.units["KOPI_RETAIL"])

    page = await read(who, "statement", month=label(THIS_MONTH))

    assert unit_of(page, "KOPI_RETAIL")["result"] == "-1928300"
    opens = {row["key"] for unit in page["units"] for row in unit["lines"] if row["sources"]}
    assert opens == {"COSTS", "STOCK_ROYALTIES"}
    refused = await who.client.get(
        f"{FINANCE}/sources",
        params={"business_unit_id": str(who.unit), "line": "KOPI_SALES", "month": label(THIS_MONTH)},
    )
    assert error_of(refused) == (403, "PERMISSION_DENIED")
    assert (await last_denial(admin_db, who.user.id))[2] == "kopi.reports.read"


@pytest.mark.parametrize("role", ["administrator", "marketing_operator", "sales_cs", "stock_operator"])
async def test_other_roles_see_no_finance(harness: Harness, seed_user: SeedUser, role: str) -> None:
    _, client = await signed_in(harness, seed_user, "lain", (role, None))
    for page in (
        "statement",
        "cash-flow",
        "receivables",
        "statement.csv",
        "cash-flow.csv",
        "receivables.csv",
    ):
        refused = await client.get(f"{FINANCE}/{page}")
        assert error_of(refused) == (403, "PERMISSION_DENIED"), page


# ---------------------------------------------------------------------- edges
async def test_a_month_without_costs_says_so(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    user, client = await signed_in(harness, seed_user, "pemilik", ("owner", None))
    owner = Member(user, client, business_units["KOPI_RETAIL"])
    today = wib(harness)
    page = await read(owner, "statement")
    assert page["month"] == f"{today:%Y-%m}"
    assert [(unit["result"], unit["costs_recorded"]) for unit in page["units"]] == [("0", False)] * 3

    mistake = await recorded(owner, today, amount="10000")
    assert unit_of(await read(owner, "statement"), "KOPI_RETAIL")["costs_recorded"] is True
    await ok(await move(owner, mistake["id"], "reverse", reason="Salah"))
    await ok(await record(owner, today, amount="2500000"), 201)  # waits: it does not count either
    kopi = unit_of(await read(owner, "statement"), "KOPI_RETAIL")
    assert (kopi["costs_recorded"], kopi["waiting"]["count"]) == (False, 1)


async def test_money_that_left_without_being_a_cost_is_named_beside_the_cash_flow(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    """Paid and still waiting, or paid and declined: not in the sums, and the page says so. A bill that is not
    paid yet moved nothing."""
    user, client = await signed_in(harness, seed_user, "pemilik", ("owner", None))
    owner = Member(user, client, business_units["KOPI_RETAIL"])
    user, client = await signed_in(harness, seed_user, "keuangan", ("finance", None))
    finance = Member(user, client, owner.unit)
    today = wib(harness)
    refused = await recorded(finance, today, kind="GAJI", amount="2500000")
    await ok(await move(owner, refused["id"], "decline", reason="Dibayar dua kali"))
    await recorded(finance, today, kind="SEWA", amount="4000000")
    await bill(finance, today, today, kind="UTILITAS", amount="5000000")
    gone = await recorded(finance, today, kind="JASA", amount="6000000")
    await ok(await move(finance, gone["id"], "withdraw", reason="Salah catat"))
    await recorded(finance, today, business_unit_id=None, amount="7000000")

    page = await read(owner, "cash-flow")

    kopi = unit_of(page, "KOPI_RETAIL")
    assert (kopi["money_out"], page["total"]["money_out"]) == ("0", "0")
    assert kopi["waiting"] == {"amount": "4000000", "count": 1}
    assert kopi["declined"] == {"amount": "2500000", "count": 1}
    assert page["company"]["waiting"] == {"amount": "7000000", "count": 1}
    exported = await owner.client.get(f"{FINANCE}/cash-flow.csv")
    assert "Sudah dibayar, ditolak (1 biaya)" in exported.text


@pytest.mark.usefixtures("midday")
async def test_goods_nobody_paid_for_and_receipts_called_off_cost_nothing(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    """A receipt typed with a zero too many, called off and written again: only what was paid went out, and
    the result knows no loss. Opening stock was paid before anybody wrote anything down."""
    user, client = await signed_in(harness, seed_user, "pemilik", ("owner", None))
    owner = Member(user, client, business_units["KOPI_RETAIL"])
    menu = await sale_menu(owner, owner.unit, admin_db, stock={"SUSU_SAPI": None})
    today = wib(harness)

    async def goods(total: str, source: str) -> dict[str, Any]:
        return await ok(
            await owner.client.post(
                RECEIPTS,
                json=receipt_body(
                    owner.unit,
                    [receipt_line(menu.items["SUSU_SAPI"], "1000", "BASE", total)],
                    received_on=str(today),
                    payment_source=source,
                ),
                headers=key(f"susu-{total}-{source}"),
            ),
            201,
        )

    await goods("90000", "LAINNYA")
    wrong = await goods("400000", "TRANSFER")
    await ok(await owner.client.post(f"{RECEIPTS}/{wrong['id']}/void", json={"reason": "Kelebihan nol"}))
    await goods("40000", "TRANSFER")

    flow = unit_of(await read(owner, "cash-flow"), "KOPI_RETAIL")
    assert (amounts(flow)["KOPI_GOODS"], flow["money_out"]) == ("-40000", "-40000")
    rows = await read(owner, "sources", business_unit_id=str(owner.unit), line="KOPI_GOODS")
    assert sorted((row["amount"], row["detail"]) for row in rows["items"]) == [
        ("-40000", "TRANSFER"),
        ("-400000", "TRANSFER"),
        ("400000", "DIBATALKAN"),
    ]
    result = unit_of(await read(owner, "statement"), "KOPI_RETAIL")
    assert (amounts(result)["KOPI_STOCK_DIFFERENCE"], result["result"]) == ("0", "0")


async def test_royalties_without_a_net_amount_are_named_and_never_zero(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    user, client = await signed_in(harness, seed_user, "pemilik", ("owner", None))
    seller = Member(user, client, business_units["STOCK_VIDEO"])
    user, client = await signed_in(harness, seed_user, "keuangan", ("finance", None))
    checker = Member(user, client, seller.unit)
    today = str(wib(harness))
    await posted(
        seller,
        checker,
        csv_file(
            line(date=today, gross="250000", tax="", net="", currency="IDR", ref="a"),
            line(date=today, gross="12.50", tax="", net="", ref="b"),
            line(date=today, gross="7.50", tax="", net="", ref="c"),
            line(date=today, gross="3.00", tax="1.00", net="2.00", currency="EUR", ref="d"),
        ),
    )
    unknown = [
        {"currency": "IDR", "lines": 1, "gross": "250000.0000"},
        {"currency": "USD", "lines": 2, "gross": "20.0000"},
    ]
    known = [{"currency": "EUR", "amount": "2.0000", "previous": None}]

    stock = unit_of(await read(seller, "statement"), "STOCK_VIDEO")
    assert (stock["other_currencies"], stock["royalties_without_net"]) == (known, unknown)
    flow = await read(seller, "cash-flow")
    assert (flow["royalties_left_out"], flow["royalties_without_net"]) == (known, unknown)
    exported = list(csv.reader(io.StringIO((await seller.client.get(f"{FINANCE}/statement.csv")).text)))
    assert [
        row[2:] for row in exported if row[2].startswith("Royalti") and row[3] != stock["lines"][0]["basis"]
    ] == [
        ["Royalti", "Tidak dijumlahkan", "EUR", "2.0000", ""],
        ["Royalti tanpa nilai bersih (1 baris)", "Nilai kotor, belum dihitung", "IDR", "250000.0000", ""],
        ["Royalti tanpa nilai bersih (2 baris)", "Nilai kotor, belum dihitung", "USD", "20.0000", ""],
    ]


async def test_a_cost_taken_back_after_its_month_was_locked_was_still_recorded(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]
) -> None:
    set_day(harness, in_month(LAST_MONTH, 20))
    user, client = await signed_in(harness, seed_user, "pemilik", ("owner", None))
    owner = Member(user, client, business_units["KOPI_RETAIL"])
    cost = await recorded(owner, in_month(LAST_MONTH, 20), amount="100000")
    set_day(harness, TODAY)
    owner = await fresh(harness, owner)
    await ok(await owner.client.post(f"{FINANCE}/months/{label(LAST_MONTH)}/lock"))
    await ok(await move(owner, cost["id"], "reverse", reason="Salah unit"))

    earlier = unit_of(await read(owner, "statement", month=label(LAST_MONTH)), "KOPI_RETAIL")
    assert (amounts(earlier)["COSTS"], earlier["costs_recorded"]) == ("-100000", True)
    now = unit_of(await read(owner, "statement", month=label(THIS_MONTH)), "KOPI_RETAIL")
    assert (amounts(now)["COSTS"], now["costs_recorded"], now["previous_costs_recorded"]) == (
        "100000",
        False,
        True,
    )


@pytest.mark.parametrize(
    ("month", "code"),
    [
        ("2026-13", "invalid_month"),
        ("kemarin", "invalid_month"),
        ("2019-12", "too_early"),
        ("next", "future"),
    ],
)
async def test_months_that_are_no_months_are_refused(
    harness: Harness, seed_user: SeedUser, month: str, code: str
) -> None:
    _, client = await signed_in(harness, seed_user, "pemilik", ("owner", None))
    if month == "next":
        month = f"{wib(harness).replace(day=1) + timedelta(days=32):%Y-%m}"
    for page in ("statement", "cash-flow", "statement.csv"):
        refused = await client.get(f"{FINANCE}/{page}", params={"month": month})
        assert refused.status_code == 400, refused.text
        assert field_errors(refused) == [("month", code)]


@pytest.mark.usefixtures("midday")
async def test_every_line_is_rounded_and_the_result_is_added_up_from_the_lines(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    """0.6 rupiah of milk poured away and 0.6 missing: 1 and 1 on the page, so 2 below them and not 1."""
    user, client = await signed_in(harness, seed_user, "pemilik", ("owner", None))
    owner = Member(user, client, business_units["KOPI_RETAIL"])
    menu = await sale_menu(owner, owner.unit, admin_db, stock={"SUSU_SAPI": None})
    milk = menu.items["SUSU_SAPI"]
    await seed_balance(admin_db, milk, "100", "0.600000", at=harness.clock.now())
    await ok(
        await owner.client.post(
            WASTE, json={"item_id": milk, "quantity": "1", "reason": "Tumpah"}, headers=key("susu-tumpah-1")
        ),
        201,
    )
    count = await owner.client.post(
        STOCK_COUNTS,
        json={
            "business_unit_id": str(owner.unit),
            "lines": [{"item_id": milk, "counted_quantity": "98"}],
            "note": None,
        },
        headers=key("susu-hitung-1"),
    )
    await ok(await owner.client.post(f"{STOCK_COUNTS}/{(await ok(count, 201))['id']}/approve", json={}))

    kopi = unit_of(await read(owner, "statement"), "KOPI_RETAIL")

    assert (amounts(kopi)["KOPI_WASTE"], amounts(kopi)["KOPI_STOCK_DIFFERENCE"]) == ("-1", "-1")
    assert kopi["result"] == "-2"


# ---------------------------------------------------------------------- receivables
async def test_receivables_are_what_clients_and_guests_owe_today(
    harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID], admin_db: asyncpg.Connection
) -> None:
    user, client = await signed_in(harness, seed_user, "pemilik", ("owner", None))
    owner = Member(user, client, business_units["KOPI_RETAIL"])
    today = wib(harness)
    menu = await sale_menu(owner, owner.unit, admin_db)
    guest = await create_customer(owner.client, owner.unit, "Bu Rini")
    owed = await create_order(
        owner.client, order_body(owner.unit, menu.langsung, botol(menu), customer_id=guest["id"])
    )
    owed = await confirmed(owner.client, owed, "85000", "bon-0001")
    await pay(owner.client, owed, "TUNAI", "25000", "bon-0001")
    await fulfil(owner.client, owed, pay_later=True)
    making = await create_order(owner.client, order_body(owner.unit, menu.langsung, botol(menu)))
    await confirmed(owner.client, making, "85000", "bon-0002")  # not handed over yet
    online = await create_order(owner.client, order_body(owner.unit, menu.pesan_antar, botol(menu)))
    await confirmed(owner.client, online, "85000", "bon-0003")  # the marketplace owes this one, not a guest

    boss = Member(user, client, business_units["CLIENT_SERVICES"])
    await ready_unit(boss)
    someone = await create_client(boss.client, boss.unit)
    quote, _ = await accepted_project(harness, boss, boss, someone)
    late, soon = await invoices(
        admin_db, quote, user.id, amount="1000000", due=(today - timedelta(days=3), today)
    )
    await seed_payment(admin_db, soon, cash="400000", recorded_by=user.id, verified_by=user.id)

    page = await read(owner, "receivables")

    assert page["as_of"] == str(today)
    assert page["clients"]["totals"] == {
        "NOT_DUE": "600000",
        "D1_30": "1000000",
        "D31_60": "0",
        "D61_90": "0",
        "D90_PLUS": "0",
        "ALL": "1600000",
    }
    assert [(row["invoice_id"], row["client_name"]) for row in page["clients"]["rows"]] == [
        (str(late), someone["display_name"]),
        (str(soon), someone["display_name"]),
    ]
    kopi = page["kopi"]
    assert (kopi["amount"], kopi["orders"]) == ("60000", 1)
    assert [(row["order_id"], row["customer_name"], row["outstanding"]) for row in kopi["rows"]] == [
        (owed["id"], "Bu Rini", "60000")
    ]
    assert page["amount"] == "1660000"

    # The auditor holds finance.read and neither module: the sums, and nobody's name.
    _, auditor = await signed_in(harness, seed_user, "auditor", ("viewer_auditor", None))
    seen = await ok(await auditor.get(f"{FINANCE}/receivables"))
    assert (seen["amount"], seen["clients"]["rows"], seen["kopi"]["rows"]) == ("1660000", None, None)
    exported = await auditor.get(f"{FINANCE}/receivables.csv")
    assert exported.status_code == 200, exported.text
    assert "Bu Rini" not in exported.text
    assert someone["display_name"] not in exported.text
    exported = await owner.client.get(f"{FINANCE}/receivables.csv")
    assert "Bu Rini" in exported.text


async def test_the_figures_of_one_unit_can_be_asked_for_alone(company: Company) -> None:
    kopi = company.units["KOPI_RETAIL"]
    page = await read(company.owner, "statement", month=label(THIS_MONTH), business_unit_id=str(kopi))
    assert [unit["code"] for unit in page["units"]] == ["KOPI_RETAIL"]
    assert (page["company"], page["every_unit"]) == (None, False)
    # A line of another unit does not exist here.
    odd = await company.owner.client.get(
        f"{FINANCE}/sources",
        params={"business_unit_id": str(kopi), "line": "CLIENT_RECEIVED", "month": label(THIS_MONTH)},
    )
    assert odd.status_code == 400, odd.text
    assert field_errors(odd) == [("line", "not_in_this_unit")]
