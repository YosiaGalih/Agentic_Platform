"""``/api/v1/client-invoices`` (docs/phase-4/DESIGN.md sections 5.7, 6, 11 and 13; IMPLEMENTATION_PLAN.md
Task 11): invoices numbered when issued from an accepted quote, their amounts taken from the accepted
version, a PDF kept in PostgreSQL, payment status computed in SQL, and void with a step-up."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
import pytest
from app.domains.clients.numbering import jakarta_today
from app.domains.clients.pricing import rupiah_text

from tests.conftest import Harness, SeedUser, login
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import (
    accepted_additional,
    accepted_project,
    client_events,
    create_client,
    quote_amounts,
    ready_unit,
    seed_payment,
    sent_quote,
    stale,
)
from tests.support.creative import Member, member

INVOICES = "/api/v1/client-invoices"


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
async def creative(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "kreatif", "creative_operator", "CLIENT_SERVICES")


@pytest.fixture
async def outsider(harness: Harness, seed_user: SeedUser, business_units: dict[str, uuid.UUID]) -> Member:
    return await member(harness, seed_user, business_units, "luar", "finance", "STOCK_VIDEO")


@pytest.fixture
async def client(owner: Member, sales: Member) -> dict[str, Any]:
    await ready_unit(owner)
    return await create_client(sales.client, sales.unit)


async def post_invoice(
    http: httpx.AsyncClient, quote: dict[str, Any], kind: str, *, key: str | None = None, **body: Any
) -> httpx.Response:
    return await http.post(
        INVOICES,
        json={"quote_id": quote["id"], "kind": kind, **body},
        headers={"Idempotency-Key": key or f"invoice-{uuid.uuid4()}"},
    )


async def issue(http: httpx.AsyncClient, quote: dict[str, Any], kind: str, **body: Any) -> dict[str, Any]:
    response = await post_invoice(http, quote, kind, **body)
    assert response.status_code == 201, response.text
    return dict(response.json())


async def void(
    http: httpx.AsyncClient, invoice: dict[str, Any], reason: str = "Salah nominal"
) -> httpx.Response:
    return await http.post(f"{INVOICES}/{invoice['id']}/void", json={"reason": reason})


async def stored_pdf(admin_db: asyncpg.Connection, invoice_id: str) -> asyncpg.Record:
    row = await admin_db.fetchrow(
        "SELECT i.profile_id, f.purpose, f.sha256, f.size_bytes, f.scan_status, f.storage_key, c.content "
        "FROM app.client_invoices i JOIN app.client_document_files f ON f.id = i.pdf_file_id "
        "JOIN app.client_document_contents c ON c.file_id = f.id WHERE i.id = $1",
        uuid.UUID(invoice_id),
    )
    assert row is not None
    return row


async def active_profile_id(admin_db: asyncpg.Connection, unit: uuid.UUID) -> uuid.UUID:
    profile_id = await admin_db.fetchval(
        "SELECT id FROM app.client_document_profiles WHERE business_unit_id = $1 AND status = 'ACTIVE'", unit
    )
    assert profile_id is not None
    return uuid.UUID(str(profile_id))


# ---------------------------------------------------------------------- issue
async def test_sales_issues_the_dp_invoice_from_the_accepted_version(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    amounts = await quote_amounts(admin_db, quote["id"])
    today = jakarta_today(harness.clock)

    invoice = await issue(sales.client, quote, "DP", due_in_days=10)  # a DP is due when issued

    assert invoice["number"] == f"INV/{today.year}/0001"
    assert (invoice["kind"], invoice["state"], invoice["payment_status"]) == ("DP", "ISSUED", "UNPAID")
    assert invoice["amount"] == rupiah_text(amounts["dp"]) == "1462500"
    assert (invoice["paid_amount"], invoice["outstanding"]) == ("0", invoice["amount"])
    assert (invoice["issued_on"], invoice["due_on"]) == (str(today), str(today))
    assert invoice["quote"] == {"id": quote["id"], "number": quote["number"], "version_no": 1}
    assert invoice["project"] == {"id": project["id"], "code": project["code"]}
    assert invoice["client"] == {"id": client["id"], "display_name": client["display_name"]}
    assert invoice["issued_by"]["id"] == str(sales.user.id)
    assert (invoice["currency_code"], invoice["voided_at"], invoice["void_reason"]) == ("IDR", None, None)

    row = await stored_pdf(admin_db, invoice["id"])
    assert row["profile_id"] == await active_profile_id(admin_db, sales.unit)
    assert (row["purpose"], row["scan_status"], row["storage_key"]) == ("INVOICE_PDF", "CLEAN", None)
    assert (row["sha256"], row["size_bytes"]) == (
        hashlib.sha256(row["content"]).hexdigest(),
        len(row["content"]),
    )
    assert row["content"].startswith(b"%PDF-")

    assert await client_events(admin_db, "client_invoice", invoice["id"], "client.invoice.issued") == [
        (
            "client.invoice.issued",
            sales.user.id,
            {
                "number": invoice["number"],
                "kind": "DP",
                "quote_id": quote["id"],
                "client_project_id": project["id"],
                "amount": "1462500",
                "due_on": str(today),
                "pdf_sha256": row["sha256"],
            },
        )
    ]


async def test_finance_issues_the_final_invoice_due_in_seven_days_by_default(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, _ = await accepted_project(harness, sales, owner, client)
    amounts = await quote_amounts(admin_db, quote["id"])
    today = jakarta_today(harness.clock)

    dp = await issue(sales.client, quote, "DP")
    final = await issue(finance.client, quote, "FINAL")

    assert final["number"] == f"INV/{today.year}/0002" != dp["number"]
    assert final["amount"] == rupiah_text(amounts["final"])
    assert Decimal(dp["amount"]) + Decimal(final["amount"]) == amounts["total"]
    assert final["due_on"] == str(today + timedelta(days=7))
    assert final["issued_by"]["id"] == str(finance.user.id)


async def test_an_additional_quote_has_one_invoice_of_its_total(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    _, project = await accepted_project(harness, sales, owner, client)
    additional = await accepted_additional(
        harness, sales, owner, project, [{"item_code": "FORMAT_9X16", "quantity": 2}]
    )
    total = (await quote_amounts(admin_db, additional["id"]))["total"]
    today = jakarta_today(harness.clock)

    assert field_errors(await post_invoice(sales.client, additional, "ADDITIONAL", due_in_days=31)) == [
        ("due_in_days", "out_of_range")
    ]
    assert field_errors(await post_invoice(sales.client, additional, "DP")) == [("kind", "invalid")]
    invoice = await issue(sales.client, additional, "ADDITIONAL", due_in_days=0)
    assert (invoice["amount"], invoice["due_on"]) == (rupiah_text(total), str(today))
    assert invoice["project"]["id"] == project["id"]


async def test_a_base_quote_is_invoiced_as_dp_and_final_only(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any]
) -> None:
    quote, _ = await accepted_project(harness, sales, owner, client)
    assert field_errors(await post_invoice(sales.client, quote, "ADDITIONAL")) == [("kind", "invalid")]
    assert field_errors(await post_invoice(sales.client, quote, "FINAL", due_in_days=-1)) == [
        ("due_in_days", "out_of_range")
    ]


async def test_an_invoice_needs_an_accepted_quote(
    sales: Member, owner: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    quote = await sent_quote(sales, owner, client)
    assert error_of(await post_invoice(sales.client, quote, "DP")) == (409, "QUOTE_NOT_ACCEPTED")
    assert await admin_db.fetchval("SELECT count(*) FROM app.document_counters WHERE kind = 'INV'") == 0


async def test_a_kind_is_invoiced_once(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any]
) -> None:
    quote, _ = await accepted_project(harness, sales, owner, client)
    await issue(sales.client, quote, "DP")
    assert error_of(await post_invoice(sales.client, quote, "DP")) == (409, "INVOICE_EXISTS")


@pytest.mark.parametrize(("dp_percent", "kind"), [(100, "FINAL"), (0, "DP")])
async def test_a_zero_amount_is_not_invoiced(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any], dp_percent: int, kind: str
) -> None:
    quote, _ = await accepted_project(harness, sales, owner, client, dp_percent=dp_percent)
    assert error_of(await post_invoice(sales.client, quote, kind)) == (409, "NOTHING_TO_INVOICE")


async def test_an_invoice_needs_an_open_project(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    await admin_db.execute(
        "UPDATE app.client_projects SET lifecycle = 'CANCELLED', cancelled_by = $2, cancelled_at = now(), "
        "cancel_reason = 'Klien mundur', cancel_step_up_at = now() WHERE id = $1",
        uuid.UUID(project["id"]),
        owner.user.id,
    )
    assert error_of(await post_invoice(sales.client, quote, "DP")) == (409, "PROJECT_NOT_OPEN")


async def test_an_invoice_needs_an_active_document_profile(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    quote, _ = await accepted_project(harness, sales, owner, client)
    await admin_db.execute(
        "UPDATE app.client_document_profiles SET status = 'RETIRED', retired_at = now(), updated_at = now() "
        "WHERE business_unit_id = $1 AND status = 'ACTIVE'",
        sales.unit,
    )
    assert error_of(await post_invoice(sales.client, quote, "DP")) == (409, "DOCUMENT_PROFILE_MISSING")


async def test_a_retry_returns_the_same_invoice(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any]
) -> None:
    quote, _ = await accepted_project(harness, sales, owner, client)
    first = await post_invoice(sales.client, quote, "FINAL", key="invoice-retry-1", due_in_days=14)
    again = await post_invoice(sales.client, quote, "FINAL", key="invoice-retry-1", due_in_days=14)
    assert (first.status_code, again.status_code) == (201, 201)
    assert again.json()["id"] == first.json()["id"]
    assert error_of(
        await post_invoice(sales.client, quote, "FINAL", key="invoice-retry-1", due_in_days=3)
    ) == (
        409,
        "IDEMPOTENCY_KEY_REUSED",
    )
    assert (await issue(sales.client, quote, "DP"))["number"].endswith("/0002")  # the retry used no number


async def test_who_issues_invoices(
    harness: Harness,
    sales: Member,
    owner: Member,
    creative: Member,
    outsider: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, _ = await accepted_project(harness, sales, owner, client)
    assert error_of(await post_invoice(creative.client, quote, "DP")) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, creative.user.id) == (
        "permission_denied",
        "client.invoice.issue",
        "clients.invoices.read",
    )
    assert error_of(await post_invoice(outsider.client, quote, "DP")) == (404, "NOT_FOUND")
    assert (await issue(owner.client, quote, "DP"))["issued_by"]["id"] == str(owner.user.id)


# ---------------------------------------------------------------------- payment status
async def test_payment_status_comes_from_verified_payments(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, _ = await accepted_project(harness, sales, owner, client)
    invoice = await issue(sales.client, quote, "DP")
    invoice_id = uuid.UUID(invoice["id"])
    path = f"{INVOICES}/{invoice['id']}"

    await seed_payment(
        admin_db, invoice_id, cash="400000", status="PENDING_VERIFICATION", recorded_by=sales.user.id
    )
    await seed_payment(admin_db, invoice_id, cash="300000", status="REJECTED", recorded_by=sales.user.id)
    await seed_payment(
        admin_db,
        invoice_id,
        cash="500000",
        withholding="20000",
        recorded_by=sales.user.id,
        verified_by=finance.user.id,
    )
    partly = (await finance.client.get(path)).json()
    assert (partly["payment_status"], partly["paid_amount"], partly["outstanding"]) == (
        "PARTIALLY_PAID",
        "520000",
        "942500",
    )

    await seed_payment(
        admin_db, invoice_id, cash="942500", recorded_by=sales.user.id, verified_by=finance.user.id
    )
    paid = (await finance.client.get(path)).json()
    assert (paid["payment_status"], paid["paid_amount"], paid["outstanding"]) == (
        "PAID",
        "1462500",
        "0",
    )

    listed = (await sales.client.get(INVOICES, params={"client_project_id": invoice["project"]["id"]})).json()
    assert [(item["id"], item["payment_status"]) for item in listed["items"]] == [(invoice["id"], "PAID")]


# ---------------------------------------------------------------------- void
async def test_finance_voids_with_a_step_up_and_a_reason(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, _ = await accepted_project(harness, sales, owner, client)
    invoice = await issue(sales.client, quote, "DP")

    assert error_of(await void(sales.client, invoice)) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, sales.user.id) == (
        "permission_denied",
        "client.invoice.void",
        "clients.invoices.void",
    )
    assert error_of(await void(await stale(harness, finance), invoice)) == (401, "STEP_UP_REQUIRED")
    assert field_errors(await void(finance.client, invoice, reason="   ")) == [("reason", "too_short")]
    assert (await finance.client.get(f"{INVOICES}/{invoice['id']}")).json()["state"] == "ISSUED"

    response = await void(finance.client, invoice)
    assert response.status_code == 200, response.text
    voided = response.json()
    assert (voided["state"], voided["void_reason"], voided["voided_by"]["id"]) == (
        "VOID",
        "Salah nominal",
        str(finance.user.id),
    )
    assert (voided["number"], voided["outstanding"]) == (invoice["number"], "0")
    assert error_of(await void(finance.client, invoice)) == (409, "INVOICE_NOT_ISSUED")
    assert await client_events(admin_db, "client_invoice", invoice["id"], "client.invoice.voided") == [
        (
            "client.invoice.voided",
            finance.user.id,
            {"number": invoice["number"], "kind": "DP", "step_up": True},
        )
    ]


@pytest.mark.parametrize(
    ("status", "voidable"), [("PENDING_VERIFICATION", False), ("VERIFIED", False), ("REJECTED", True)]
)
async def test_an_invoice_with_payments_is_not_voided(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    status: str,
    voidable: bool,
) -> None:
    quote, _ = await accepted_project(harness, sales, owner, client)
    invoice = await issue(sales.client, quote, "DP")
    await seed_payment(
        admin_db,
        uuid.UUID(invoice["id"]),
        cash="100000",
        status=status,
        recorded_by=sales.user.id,
        verified_by=owner.user.id,
    )
    response = await void(finance.client, invoice)
    if voidable:
        assert response.status_code == 200, response.text
    else:
        assert error_of(response) == (409, "INVOICE_HAS_PAYMENTS")


async def test_a_replacement_invoice_gets_a_new_number(
    harness: Harness, sales: Member, owner: Member, finance: Member, client: dict[str, Any]
) -> None:
    quote, project = await accepted_project(harness, sales, owner, client)
    first = await issue(sales.client, quote, "DP")
    assert (await void(finance.client, first)).status_code == 200

    replacement = await issue(sales.client, quote, "DP")
    assert replacement["number"].endswith("/0002")
    assert replacement["id"] != first["id"]

    listed = (await finance.client.get(INVOICES, params={"client_project_id": project["id"]})).json()["items"]
    assert [(item["number"], item["state"]) for item in listed] == [
        (replacement["number"], "ISSUED"),
        (first["number"], "VOID"),
    ]


# ---------------------------------------------------------------------- reading
async def test_who_reads_invoices(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    creative: Member,
    outsider: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, _ = await accepted_project(harness, sales, owner, client)
    invoice = await issue(sales.client, quote, "DP")
    path = f"{INVOICES}/{invoice['id']}"
    for reader in (sales, finance, owner):
        assert (await reader.client.get(path)).json()["number"] == invoice["number"]
        assert [item["id"] for item in (await reader.client.get(INVOICES)).json()["items"]] == [invoice["id"]]

    assert error_of(await creative.client.get(INVOICES)) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, creative.user.id) == (
        "permission_denied",
        "client.invoice.list",
        "clients.invoices.read",
    )
    assert error_of(await creative.client.get(path)) == (403, "PERMISSION_DENIED")
    assert (await outsider.client.get(INVOICES)).json()["items"] == []
    assert error_of(await outsider.client.get(path)) == (404, "NOT_FOUND")


async def test_the_list_pages_newest_first_and_filters(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any]
) -> None:
    quote, _ = await accepted_project(harness, sales, owner, client)
    dp = await issue(sales.client, quote, "DP")
    final = await issue(sales.client, quote, "FINAL")

    first = (await sales.client.get(INVOICES, params={"limit": 1})).json()
    assert [item["id"] for item in first["items"]] == [final["id"]]
    second = (await sales.client.get(INVOICES, params={"limit": 1, "cursor": first["next_cursor"]})).json()
    assert ([item["id"] for item in second["items"]], second["next_cursor"]) == ([dp["id"]], None)

    by_quote = (await sales.client.get(INVOICES, params={"quote_id": quote["id"], "state": "ISSUED"})).json()
    assert len(by_quote["items"]) == 2
    assert (await sales.client.get(INVOICES, params={"state": "VOID"})).json()["items"] == []


async def test_the_list_filters_by_client(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any]
) -> None:
    """The client page lists what one client was billed (DESIGN section 12: "piutang")."""
    other = await create_client(sales.client, sales.unit, display_name="CV Lain")
    quote, _ = await accepted_project(harness, sales, owner, client)
    other_quote, _ = await accepted_project(harness, sales, owner, other)
    dp = await issue(sales.client, quote, "DP")
    await issue(sales.client, other_quote, "DP")

    mine = (await sales.client.get(INVOICES, params={"client_id": client["id"], "state": "ISSUED"})).json()
    assert [item["id"] for item in mine["items"]] == [dp["id"]]
    assert mine["items"][0]["client"]["id"] == client["id"]
    nobody = (await sales.client.get(INVOICES, params={"client_id": str(uuid.uuid4())})).json()
    assert nobody["items"] == []


async def test_the_pdf_is_served_to_invoice_readers(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    creative: Member,
    outsider: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, _ = await accepted_project(harness, sales, owner, client)
    invoice = await issue(sales.client, quote, "DP")
    path = f"{INVOICES}/{invoice['id']}/pdf"

    pdf = await finance.client.get(path)
    assert pdf.status_code == 200, pdf.text
    assert pdf.content == (await stored_pdf(admin_db, invoice["id"]))["content"]
    assert pdf.headers["content-type"] == "application/pdf"
    assert (
        pdf.headers["content-disposition"]
        == f'attachment; filename="{invoice["number"].replace("/", "-")}.pdf"'
    )
    assert (pdf.headers["x-content-type-options"], pdf.headers["cache-control"]) == ("nosniff", "no-store")

    assert error_of(await creative.client.get(path)) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, creative.user.id) == (
        "permission_denied",
        "client.invoice.pdf",
        "clients.invoices.read",
    )
    assert error_of(await outsider.client.get(path)) == (404, "NOT_FOUND")


async def test_the_invoice_number_follows_the_jakarta_year(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any]
) -> None:
    """Review Focus 2: 17.30 UTC on 31 December is 00.30 WIB on 1 January: the invoice opens the 2027 series
    and its seven days run from 1 January."""
    harness.clock.reset()
    harness.clock.advance(datetime(2026, 12, 31, 17, 30, tzinfo=UTC) - harness.clock.now())
    for who in (sales, owner):
        await login(harness, who.client, who.user)
    quote, _ = await accepted_project(harness, sales, owner, client)

    invoice = await issue(sales.client, quote, "FINAL")
    assert invoice["number"] == "INV/2027/0001"
    assert (invoice["issued_on"], invoice["due_on"]) == (str(date(2027, 1, 1)), str(date(2027, 1, 8)))
