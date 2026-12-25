"""``/api/v1/client-reports`` (docs/phase-4/DESIGN.md section 5.14; IMPLEMENTATION_PLAN.md Task 14): the
receivables by age from the due date (Jakarta dates), money in and out per month, the quote pipeline, and
their CSV exports. Every total comes from SQL; only ``clients.reports.read`` holders of the Client Services
unit read them."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from app.domains.clients.numbering import jakarta_today

from tests.conftest import Harness, SeedUser
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import (
    accepted_project,
    client_events,
    create_client,
    create_quote,
    ready_unit,
    seed_invoice,
    seed_payment,
    seed_refund,
)
from tests.support.creative import Member, member

REPORTS = "/api/v1/client-reports"


@pytest.fixture
async def owner(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "pemilik", "owner", "CLIENT_SERVICES")


@pytest.fixture
async def sales(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "sales", "sales_cs", "CLIENT_SERVICES")


@pytest.fixture
async def finance(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "keuangan", "finance", "CLIENT_SERVICES")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "luar", "finance", "STOCK_VIDEO")


@pytest.fixture
async def client(owner: Member, sales: Member) -> dict[str, Any]:
    await ready_unit(owner)
    return await create_client(sales.client, sales.unit)


# ---------------------------------------------------------------------- helpers
async def report(who: Member, name: str, **params: Any) -> Any:
    params.setdefault("business_unit_id", str(who.unit))
    return await who.client.get(f"{REPORTS}/{name}", params=params)


async def read(who: Member, name: str, **params: Any) -> Any:
    response = await report(who, name, **params)
    assert response.status_code == 200, response.text
    return response.json()


async def invoices(
    admin_db: asyncpg.Connection,
    quote: dict[str, Any],
    issuer: uuid.UUID,
    amount: str = "1000000",
    *,
    due: tuple[date | None, date | None] = (None, None),
    states: tuple[str, str] = ("ISSUED", "ISSUED"),
) -> tuple[uuid.UUID, uuid.UUID]:
    """A DP and a FINAL invoice of ``quote`` of ``amount`` each, due on ``due`` (default today)."""
    return (
        await seed_invoice(
            admin_db, quote["id"], kind="DP", amount=amount, issued_by=issuer, due_on=due[0], state=states[0]
        ),
        await seed_invoice(
            admin_db,
            quote["id"],
            kind="FINAL",
            amount=amount,
            issued_by=issuer,
            due_on=due[1],
            state=states[1],
        ),
    )


def _cells(content: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(content.decode("utf-8-sig"), newline="")))


# ---------------------------------------------------------------------- receivables
async def test_receivables_are_aged_from_the_due_date_on_jakarta_days(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    as_of = jakarta_today(harness.clock)
    ages = [0, 1, 30, 31, 60, 61, 90, 91, 40, 40]  # days past due; the last two are paid and void
    dues = [as_of - timedelta(days=age) for age in ages]
    made: list[uuid.UUID] = []
    for pair in range(len(ages) // 2):
        quote, _ = await accepted_project(harness, sales, owner, client)
        states = ("ISSUED", "VOID") if pair == len(ages) // 2 - 1 else ("ISSUED", "ISSUED")
        made.extend(
            await invoices(
                admin_db, quote, finance.user.id, due=(dues[2 * pair], dues[2 * pair + 1]), states=states
            )
        )
    partly, paid, void = made[0], made[8], made[9]
    await seed_payment(
        admin_db,
        partly,
        cash="300000",
        withholding="100000",
        recorded_by=sales.user.id,
        verified_by=finance.user.id,
    )
    await seed_payment(
        admin_db, made[1], cash="500000", status="PENDING_VERIFICATION", recorded_by=sales.user.id
    )
    await seed_payment(admin_db, paid, cash="1000000", recorded_by=sales.user.id, verified_by=finance.user.id)
    quote, _ = await accepted_project(harness, sales, owner, client)
    closed = await seed_invoice(
        admin_db,
        quote["id"],
        kind="DP",
        amount="700000",
        issued_by=finance.user.id,
        state="CLOSED",
        due_on=as_of - timedelta(days=10),
    )

    body = await read(finance, "receivables", as_of=as_of.isoformat())

    assert (body["business_unit_id"], body["as_of"]) == (str(finance.unit), as_of.isoformat())
    rows = body["rows"]
    by_invoice = {row["invoice_id"]: row for row in rows}
    assert {str(paid), str(void), str(closed)}.isdisjoint(by_invoice)
    expected = {
        made[0]: ("NOT_DUE", "600000"),  # due today; 1,000,000 less 300,000 cash and 100,000 withheld
        made[1]: ("D1_30", "1000000"),  # due yesterday; the pending payment does not count yet
        made[2]: ("D1_30", "1000000"),
        made[3]: ("D31_60", "1000000"),
        made[4]: ("D31_60", "1000000"),
        made[5]: ("D61_90", "1000000"),
        made[6]: ("D61_90", "1000000"),
        made[7]: ("D90_PLUS", "1000000"),
    }
    assert {
        uuid.UUID(key): (row["bucket"], row["outstanding"]) for key, row in by_invoice.items()
    } == expected
    first = by_invoice[str(made[0])]
    assert first["client"] == {"id": client["id"], "display_name": client["display_name"]}
    assert (first["due_on"], first["days_overdue"]) == (as_of.isoformat(), 0)
    assert by_invoice[str(made[7])]["days_overdue"] == 91
    assert [row["due_on"] for row in rows] == sorted(row["due_on"] for row in rows)  # one client: by due date
    assert body["totals"] == {
        "NOT_DUE": "600000",
        "D1_30": "2000000",
        "D31_60": "2000000",
        "D61_90": "2000000",
        "D90_PLUS": "1000000",
        "ALL": "7600000",
    }
    assert body["clients"] == [
        {"id": client["id"], "display_name": client["display_name"], "outstanding": "7600000"}
    ]

    later = await read(finance, "receivables", as_of=(as_of + timedelta(days=1)).isoformat())
    assert {row["invoice_id"]: row["bucket"] for row in later["rows"]}[str(made[0])] == "D1_30"
    assert (await read(finance, "receivables"))["as_of"] == as_of.isoformat()  # today in Jakarta by default
    # Balances are today's: a past date would age them as if they were that day's, so it is refused.
    past = await report(finance, "receivables", as_of=(as_of - timedelta(days=1)).isoformat())
    assert field_errors(past) == [("as_of", "BEFORE_TODAY")]


# ---------------------------------------------------------------------- cash flow
async def test_cash_flow_counts_verified_money_and_completed_refunds_by_month(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    dp, final = await invoices(admin_db, quote, finance.user.id, amount="5000000")
    paid = {"recorded_by": sales.user.id, "verified_by": finance.user.id}
    await seed_payment(
        admin_db,
        dp,
        cash="4900000",
        withholding="100000",
        received_on=date(2026, 11, 5),
        withholding_ref="BP-0001",
        **paid,
    )
    await seed_payment(
        admin_db, final, cash="4900000", withholding="100000", received_on=date(2026, 11, 30), **paid
    )
    await seed_payment(
        admin_db,
        final,
        cash="1",
        status="PENDING_VERIFICATION",
        recorded_by=sales.user.id,
        received_on=date(2026, 11, 6),
    )
    await seed_payment(admin_db, dp, cash="2", status="REVERSED", received_on=date(2026, 11, 7), **paid)
    await seed_payment(admin_db, dp, cash="3", status="REJECTED", received_on=date(2026, 11, 8), **paid)
    await seed_payment(admin_db, final, cash="4", received_on=date(2026, 9, 30), **paid)  # before the range
    await seed_refund(
        admin_db,
        project["id"],
        amount="200000",
        status="COMPLETED",
        requested_by=finance.user.id,
        decided_by=owner.user.id,
        paid_on=date(2026, 12, 1),
    )
    for status in ("REQUESTED", "APPROVED", "REJECTED", "CANCELLED"):
        await seed_refund(
            admin_db,
            project["id"],
            amount="300000",
            status=status,
            requested_by=finance.user.id,
            decided_by=owner.user.id,
        )

    body = await read(finance, "cash-flow", **{"from": "2026-10", "to": "2026-12"})

    assert (body["from_month"], body["to_month"]) == ("2026-10", "2026-12")
    assert body["rows"] == [
        {
            "month": "2026-10",
            "cash_in": "0",
            "withholding": "0",
            "withholding_without_ref": "0",
            "refunds": "0",
            "net": "0",
        },
        {
            "month": "2026-11",
            "cash_in": "9800000",
            "withholding": "200000",
            "withholding_without_ref": "100000",
            "refunds": "0",
            "net": "9800000",
        },
        {
            "month": "2026-12",
            "cash_in": "0",
            "withholding": "0",
            "withholding_without_ref": "0",
            "refunds": "200000",
            "net": "-200000",
        },
    ]
    assert body["totals"] == {
        "cash_in": "9800000",
        "withholding": "200000",
        "withholding_without_ref": "100000",
        "refunds": "200000",
        "net": "9600000",
    }

    narrow = await read(finance, "cash-flow", **{"from": "2026-12", "to": "2026-12"})
    assert [row["month"] for row in narrow["rows"]] == ["2026-12"]
    assert field_errors(await report(finance, "cash-flow", **{"from": "2026-12", "to": "2026-11"})) == [
        ("to", "BEFORE_FROM")
    ]
    assert field_errors(await report(finance, "cash-flow", **{"from": "2024-01", "to": "2027-01"})) == [
        ("to", "RANGE_TOO_LONG")
    ]
    assert error_of(await report(finance, "cash-flow", **{"from": "2026-13", "to": "2026-12"}))[0] == 400


# ---------------------------------------------------------------------- pipeline
async def test_the_pipeline_counts_and_sums_quotes_per_status_and_month(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    accepted, _ = await accepted_project(harness, sales, owner, client)
    draft = await create_quote(sales.client, client_id=client["id"])
    old = await create_quote(sales.client, client_id=client["id"])
    await admin_db.execute(
        # 1 October in Jakarta
        "UPDATE app.client_quotes SET created_at = '2026-09-30 17:30:00+00' WHERE id = $1",
        uuid.UUID(old["id"]),
    )
    totals = {
        row["id"]: row["total"]
        for row in await admin_db.fetch(
            "SELECT q.id::text AS id, v.total FROM app.client_quotes q "
            "JOIN app.client_quote_versions v ON v.id = q.current_version_id"
        )
    }
    month = f"{jakarta_today(harness.clock):%Y-%m}"

    body = await read(finance, "quote-pipeline", **{"from": "2026-10", "to": month})

    rows = [(row["month"], row["status"], row["count"], row["total"]) for row in body["rows"]]
    assert ("2026-10", "DRAFT", 1, str(int(totals[old["id"]]))) in rows
    this_month = [row for row in rows if row[0] == month]
    assert this_month == [
        (month, "DRAFT", 1, str(int(totals[draft["id"]]))),
        (month, "ACCEPTED", 1, str(int(totals[accepted["id"]]))),
    ]
    assert all(row[2] > 0 for row in rows)


# ---------------------------------------------------------------------- who reads, CSV
async def test_only_reports_readers_of_the_client_unit_read_the_reports(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    outsider: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    business_units: dict[str, uuid.UUID],
) -> None:
    for name, action, params in (
        ("receivables", "receivables", {}),
        ("cash-flow", "cash_flow", {"from": "2026-11", "to": "2026-12"}),
        ("quote-pipeline", "quote_pipeline", {"from": "2026-11", "to": "2026-12"}),
    ):
        assert error_of(await report(sales, name, **params)) == (403, "PERMISSION_DENIED")
        assert await last_denial(admin_db, sales.user.id) == (
            "permission_denied",
            f"client.report.{action}",
            "clients.reports.read",
        )
        foreign = await report(outsider, name, business_unit_id=str(finance.unit), **params)
        assert error_of(foreign) == (403, "SCOPE_DENIED")
        stock = await report(owner, name, business_unit_id=str(business_units["STOCK_VIDEO"]), **params)
        assert error_of(stock) == (409, "NOT_A_CLIENT_UNIT")
        assert (await report(owner, name, **params)).status_code == 200
        assert (await report(finance, name, **params)).status_code == 200


async def test_the_csv_export_neutralises_formulas_and_is_audited_without_content(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, _ = await accepted_project(harness, sales, owner, client)
    as_of = jakarta_today(harness.clock)
    invoice = await seed_invoice(
        admin_db,
        quote["id"],
        kind="DP",
        amount="1500000",
        issued_by=finance.user.id,
        due_on=as_of - timedelta(days=3),
    )
    await admin_db.execute(
        "UPDATE app.clients SET display_name = '=HYPERLINK(\"x\")' WHERE id = $1", uuid.UUID(client["id"])
    )

    exported = await report(finance, "receivables", as_of=as_of.isoformat(), format="csv")

    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"] == "text/csv; charset=utf-8"
    assert (
        exported.headers["content-disposition"] == f'attachment; filename="piutang-{as_of.isoformat()}.csv"'
    )
    assert (exported.headers["cache-control"], exported.headers["x-content-type-options"]) == (
        "no-store",
        "nosniff",
    )
    cells = _cells(exported.content)
    assert cells[0] == ["Klien", "Invoice", "Jatuh tempo", "Hari lewat", "Umur", "Sisa tagihan"]
    number = await admin_db.fetchval("SELECT number FROM app.client_invoices WHERE id = $1", invoice)
    assert cells[1:] == [
        ['\'=HYPERLINK("x")', number, (as_of - timedelta(days=3)).isoformat(), "3", "D1_30", "1500000"]
    ]
    flow = await report(finance, "cash-flow", format="csv", **{"from": "2026-11", "to": "2026-12"})
    assert flow.headers["content-disposition"] == 'attachment; filename="arus-kas-2026-11-2026-12.csv"'
    assert _cells(flow.content)[0] == [
        "Bulan",
        "Uang masuk",
        "PPh 23 dipotong",
        "PPh 23 tanpa bukti potong",
        "Refund",
        "Neto",
    ]
    pipeline = await report(finance, "quote-pipeline", format="csv", **{"from": "2026-11", "to": "2026-12"})
    assert pipeline.headers["content-disposition"] == 'attachment; filename="pipeline-2026-11-2026-12.csv"'
    assert _cells(pipeline.content)[0] == ["Bulan", "Status", "Jumlah", "Nilai"]

    events = await client_events(admin_db, "client_report", str(finance.unit), "client.report.exported")
    assert [(actor, meta) for _, actor, meta in events] == [
        (finance.user.id, {"report": "receivables", "as_of": as_of.isoformat(), "rows": 1}),
        (finance.user.id, {"report": "cash_flow", "from": "2026-11", "to": "2026-12", "rows": 2}),
        (
            finance.user.id,
            {
                "report": "quote_pipeline",
                "from": "2026-11",
                "to": "2026-12",
                "rows": len(_cells(pipeline.content)) - 1,
            },
        ),
    ]
    assert "HYPERLINK" not in str(events)
    plain = await report(finance, "receivables", as_of=as_of.isoformat())
    assert plain.json()["rows"][0]["client"]["display_name"] == '=HYPERLINK("x")'  # JSON is never rewritten
    assert Decimal(plain.json()["totals"]["ALL"]) == Decimal("1500000")
