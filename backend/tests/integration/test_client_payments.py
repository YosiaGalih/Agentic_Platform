"""``/api/v1/client-payments`` and ``/api/v1/client-receipts`` (docs/phase-4/DESIGN.md sections 5.8 and 5.12;
IMPLEMENTATION_PLAN.md Task 12): payments recorded by one person and verified by another with a step-up, PPh
23 withheld by the client kept apart from the cash, receipts numbered and printed when cash is verified, and
reversal by someone other than the verifier."""

from __future__ import annotations

import asyncio
import io
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
import pytest
from app.domains.clients.numbering import jakarta_today
from pypdf import PdfReader

from tests.conftest import Harness, SeedUser, TestDatabase
from tests.support.assets import error_of, field_errors, last_denial
from tests.support.clients import (
    CLIENT_PROJECTS,
    accepted_project,
    client_events,
    create_client,
    ready_unit,
    seed_invoice,
    seed_payment,
    stale,
)
from tests.support.creative import Member, member, released_together

PAYMENTS = "/api/v1/client-payments"
RECEIPTS = "/api/v1/client-receipts"
INVOICES = "/api/v1/client-invoices"
FILES = "/api/v1/client-document-files"
RECEIVED_ON = "2026-12-01"  # a day that has passed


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


# ---------------------------------------------------------------------- helpers
async def issue(http: httpx.AsyncClient, quote: dict[str, Any], kind: str) -> dict[str, Any]:
    response = await http.post(
        INVOICES,
        json={"quote_id": quote["id"], "kind": kind},
        headers={"Idempotency-Key": f"invoice-{uuid.uuid4()}"},
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


async def dp_invoice(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The DP invoice (1,462,500) of a project accepted today: (invoice, project)."""
    quote, project = await accepted_project(harness, sales, owner, client)
    return await issue(sales.client, quote, "DP"), project


async def big_invoice(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> uuid.UUID:
    """An issued invoice of 10,000,000 (the PPh 23 example of the plan), inserted directly."""
    quote, _ = await accepted_project(harness, sales, owner, client)
    return await seed_invoice(admin_db, quote["id"], kind="FINAL", amount="10000000", issued_by=owner.user.id)


async def record(
    who: Member,
    invoice_id: str | uuid.UUID,
    cash: str,
    withholding: str = "0",
    *,
    key: str | None = None,
    **body: Any,
) -> httpx.Response:
    payload = {
        "invoice_id": str(invoice_id),
        "cash_amount": cash,
        "withholding_amount": withholding,
        "received_on": RECEIVED_ON,
        "method": "BANK_TRANSFER",
        **body,
    }
    return await who.client.post(
        PAYMENTS, json=payload, headers={"Idempotency-Key": key or f"payment-{uuid.uuid4()}"}
    )


async def recorded(
    who: Member, invoice_id: str | uuid.UUID, cash: str, withholding: str = "0", **body: Any
) -> Any:
    response = await record(who, invoice_id, cash, withholding, **body)
    assert response.status_code == 201, response.text
    return response.json()


async def verify(
    http: httpx.AsyncClient,
    payment: dict[str, Any],
    reference: str = "TRF-0001",
    *,
    acknowledge: bool = False,
) -> httpx.Response:
    body: dict[str, Any] = {"bank_reference": reference}
    if acknowledge:
        body["acknowledge_duplicate_reference"] = True
    return await http.post(f"{PAYMENTS}/{payment['id']}/verify", json=body)


async def verified(http: httpx.AsyncClient, payment: dict[str, Any], reference: str = "TRF-0001") -> Any:
    response = await verify(http, payment, reference)
    assert response.status_code == 200, response.text
    return response.json()


async def act(http: httpx.AsyncClient, payment: dict[str, Any], action: str, **body: Any) -> httpx.Response:
    return await http.post(f"{PAYMENTS}/{payment['id']}/{action}", json=body)


async def invoice_of(http: httpx.AsyncClient, invoice_id: str | uuid.UUID) -> Any:
    return (await http.get(f"{INVOICES}/{invoice_id}")).json()


def text_of(pdf: bytes) -> str:
    reader = PdfReader(io.BytesIO(pdf))
    return " ".join(" ".join(page.extract_text() or "" for page in reader.pages).split())


def proof_pdf() -> bytes:
    head = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n"
    return head + b"%" * (2048 - len(head))


async def upload_proof(who: Member, purpose: str = "PAYMENT_PROOF") -> Any:
    response = await who.client.post(
        FILES,
        params={"business_unit_id": str(who.unit), "purpose": purpose},
        content=proof_pdf(),
        headers={"Content-Type": "application/octet-stream", "Idempotency-Key": f"proof-{uuid.uuid4()}"},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def receipt_row(admin_db: asyncpg.Connection, payment_id: str) -> asyncpg.Record | None:
    return await admin_db.fetchrow(
        "SELECT r.*, f.purpose, f.sha256, c.content FROM app.client_receipts r "
        "JOIN app.client_document_files f ON f.id = r.pdf_file_id "
        "JOIN app.client_document_contents c ON c.file_id = f.id WHERE r.payment_id = $1",
        uuid.UUID(payment_id),
    )


# ---------------------------------------------------------------------- record
async def test_sales_records_a_payment_that_waits_for_verification(
    harness: Harness, sales: Member, owner: Member, client: dict[str, Any], admin_db: asyncpg.Connection
) -> None:
    invoice, project = await dp_invoice(harness, sales, owner, client)
    key = f"payment-{uuid.uuid4()}"

    response = await record(sales, invoice["id"], "500000", key=key, note="Transfer BCA\nsebagian DP")
    assert response.status_code == 201, response.text
    payment = response.json()
    assert (payment["status"], payment["cash_amount"], payment["withholding_amount"]) == (
        "PENDING_VERIFICATION",
        "500000",
        "0",
    )
    assert (payment["applied_amount"], payment["currency_code"], payment["method"]) == (
        "500000",
        "IDR",
        "BANK_TRANSFER",
    )
    assert payment["invoice"] == {"id": invoice["id"], "number": invoice["number"], "kind": "DP"}
    assert payment["project"] == {"id": project["id"], "code": project["code"]}
    assert payment["client"] == {"id": client["id"], "display_name": client["display_name"]}
    assert payment["recorded_by"]["id"] == str(sales.user.id)
    assert payment["note"] == "Transfer BCA\nsebagian DP"
    assert payment["withholding_reference"] == {
        "two_percent": "10000",
        "four_percent": "20000",
        "matches": None,  # nothing withheld: nothing to compare
    }
    assert (payment["verified_by"], payment["bank_reference"], payment["receipt"]) == (None, None, None)
    assert (payment["payment_proof"], payment["withholding_proof"]) == (None, None)
    assert (await invoice_of(sales.client, invoice["id"]))["payment_status"] == "UNPAID"

    again = await record(sales, invoice["id"], "500000", key=key, note="Transfer BCA\nsebagian DP")
    assert (again.status_code, again.json()["id"]) == (201, payment["id"])
    assert error_of(await record(sales, invoice["id"], "500001", key=key)) == (409, "IDEMPOTENCY_KEY_REUSED")

    transitions = await admin_db.fetch(
        "SELECT from_status, to_status, actor_id FROM app.client_payment_transitions WHERE payment_id = $1",
        uuid.UUID(payment["id"]),
    )
    assert [tuple(row) for row in transitions] == [(None, "PENDING_VERIFICATION", sales.user.id)]
    assert await client_events(admin_db, "client_payment", payment["id"], "client.payment.recorded") == [
        (
            "client.payment.recorded",
            sales.user.id,
            {
                "invoice_number": invoice["number"],
                "cash_amount": "500000",
                "withholding_amount": "0",
                "method": "BANK_TRANSFER",
            },
        )
    ]


async def test_a_payment_pays_something_and_no_more_than_is_owed(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    invoice, _ = await dp_invoice(harness, sales, owner, client)  # 1,462,500

    assert field_errors(await record(sales, invoice["id"], "0")) == [("cash_amount", "nothing_paid")]
    assert field_errors(await record(sales, invoice["id"], "1000", withholding_ref="BP-1")) == [
        ("withholding_ref", "no_withholding")
    ]
    tomorrow = str(jakarta_today(harness.clock) + timedelta(days=1))
    assert field_errors(await record(sales, invoice["id"], "1000", received_on=tomorrow)) == [
        ("received_on", "in_future")
    ]
    assert error_of(await record(sales, invoice["id"], "1462501")) == (409, "OVERPAYMENT")

    # Only verified payments count: one waiting for verification may still be rejected.
    await seed_payment(
        admin_db,
        uuid.UUID(invoice["id"]),
        cash="1000000",
        status="PENDING_VERIFICATION",
        recorded_by=sales.user.id,
    )
    await seed_payment(
        admin_db,
        uuid.UUID(invoice["id"]),
        cash="462500",
        recorded_by=sales.user.id,
        verified_by=finance.user.id,
    )
    assert error_of(await record(sales, invoice["id"], "1000000", "500")) == (409, "OVERPAYMENT")
    assert (await record(sales, invoice["id"], "1000000")).status_code == 201


async def test_a_void_invoice_takes_no_payment(
    harness: Harness,
    sales: Member,
    owner: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    quote, _ = await accepted_project(harness, sales, owner, client)
    invoice = await seed_invoice(
        admin_db, quote["id"], kind="DP", amount="1000000", issued_by=owner.user.id, state="VOID"
    )
    assert error_of(await record(sales, invoice, "1000")) == (409, "INVOICE_NOT_OPEN")


async def test_a_closed_invoice_still_takes_money_up_to_its_amount(
    harness: Harness,
    sales: Member,
    owner: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    # A CLOSED invoice (cancelled project) is no longer billed, but money that does arrive is recorded.
    quote, _ = await accepted_project(harness, sales, owner, client)
    invoice = await seed_invoice(
        admin_db, quote["id"], kind="DP", amount="1000000", issued_by=owner.user.id, state="CLOSED"
    )
    assert error_of(await record(sales, invoice, "1000001")) == (409, "OVERPAYMENT")
    assert (await record(sales, invoice, "1000")).status_code == 201


# ---------------------------------------------------------------------- PPh 23 and receipts
async def test_pph23_withheld_by_the_client_pays_the_invoice_and_prints_on_the_receipt(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    invoice_id = await big_invoice(harness, sales, owner, client, admin_db)
    invoice = await invoice_of(sales.client, invoice_id)
    payment = await recorded(sales, invoice_id, "9800000", "200000", withholding_ref="BP-0042")
    assert payment["applied_amount"] == "10000000"
    assert payment["withholding_ref"] == "BP-0042"
    assert payment["withholding_reference"] == {
        "two_percent": "200000",
        "four_percent": "400000",
        "matches": True,
    }
    assert (await finance.client.get(f"{PAYMENTS}/{payment['id']}")).json()["withholding_reference"][
        "matches"
    ]

    done = await verified(finance.client, payment, "TRF 2026-12-21 BCA")
    assert (done["status"], done["verified_by"]["id"], done["bank_reference"]) == (
        "VERIFIED",
        str(finance.user.id),
        "TRF 2026-12-21 BCA",
    )
    year = jakarta_today(harness.clock).year
    assert (done["receipt"]["number"], done["receipt"]["status"]) == (f"KWT/{year}/0001", "ISSUED")
    paid = await invoice_of(sales.client, invoice_id)
    assert (paid["payment_status"], paid["paid_amount"], paid["outstanding"]) == ("PAID", "10000000", "0")

    row = await receipt_row(admin_db, payment["id"])
    assert row is not None
    assert (row["amount"], row["purpose"], row["status"]) == (Decimal("9800000.00"), "RECEIPT_PDF", "ISSUED")
    text = text_of(row["content"])
    for expected in (
        f"KWT/{year}/0001",
        "Rp 9.800.000",
        "PPh 23 dipotong klien",
        "Rp 200.000",
        "BP-0042",
        invoice["number"],
        client["display_name"],
        "e-meterai",  # more than Rp 5,000,000 in cash
    ):
        assert expected in text, expected

    receipt = (await finance.client.get(f"{RECEIPTS}/{done['receipt']['id']}")).json()
    assert (receipt["number"], receipt["amount"], receipt["payment_id"]) == (
        f"KWT/{year}/0001",
        "9800000",
        payment["id"],
    )
    assert receipt["invoice"] == {"id": str(invoice_id), "number": invoice["number"], "kind": "FINAL"}

    assert await client_events(admin_db, "client_payment", payment["id"], "client.payment.verified") == [
        (
            "client.payment.verified",
            finance.user.id,
            {
                "invoice_number": invoice["number"],
                "cash_amount": "9800000",
                "withholding_amount": "200000",
                "receipt_number": f"KWT/{year}/0001",
                "step_up": True,
                "own_request": False,
                "duplicate_reference": False,
            },
        )
    ]
    assert await client_events(admin_db, "client_receipt", receipt["id"], "client.receipt.issued") == [
        (
            "client.receipt.issued",
            finance.user.id,
            {
                "number": f"KWT/{year}/0001",
                "payment_id": payment["id"],
                "amount": "9800000",
                "pdf_sha256": row["sha256"],
            },
        )
    ]


async def test_a_withholding_that_matches_neither_rate_is_flagged_not_refused(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    invoice_id = await big_invoice(harness, sales, owner, client, admin_db)
    payment = await recorded(sales, invoice_id, "9850000", "150000")
    assert payment["withholding_reference"] == {
        "two_percent": "200000",
        "four_percent": "400000",
        "matches": False,  # the client's slip decides; the dialog only warns
    }
    assert (await verified(finance.client, payment))["status"] == "VERIFIED"

    within_a_rupiah = await recorded(
        sales, await big_invoice(harness, sales, owner, client, admin_db), "9800001", "199999"
    )
    assert within_a_rupiah["withholding_reference"]["matches"] is True


async def test_a_withholding_only_entry_makes_no_receipt(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    invoice_id = await big_invoice(harness, sales, owner, client, admin_db)
    await recorded(sales, invoice_id, "9800000")
    slip = await recorded(sales, invoice_id, "0", "200000", withholding_ref="BP-7")
    done = await verified(finance.client, slip, "BP-7")  # the slip number is the reference
    assert (done["status"], done["receipt"]) == ("VERIFIED", None)
    assert await receipt_row(admin_db, slip["id"]) is None
    assert (await finance.client.get(RECEIPTS, params={"payment_id": slip["id"]})).json()["items"] == []


async def test_the_withholding_slip_is_added_once_by_finance(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    invoice_id = await big_invoice(harness, sales, owner, client, admin_db)
    payment = await recorded(sales, invoice_id, "9800000", "200000")
    assert payment["withholding_ref"] is None
    await verified(finance.client, payment)  # a slip that comes later does not hold verification up

    assert error_of(await act(sales.client, payment, "withholding-ref", withholding_ref="BP-9")) == (
        403,
        "PERMISSION_DENIED",
    )
    slip = await upload_proof(finance, "WITHHOLDING_PROOF")
    response = await act(
        finance.client,
        payment,
        "withholding-ref",
        withholding_ref="BP-9",
        withholding_proof_file_id=slip["id"],
    )
    assert response.status_code == 200, response.text
    added = response.json()
    assert (added["withholding_ref"], added["withholding_ref_added_by"]["id"]) == (
        "BP-9",
        str(finance.user.id),
    )
    assert added["withholding_proof"]["id"] == slip["id"]
    assert added["withholding_ref_added_at"] is not None

    assert error_of(await act(finance.client, payment, "withholding-ref", withholding_ref="BP-10")) == (
        409,
        "WITHHOLDING_REF_SET",
    )
    no_tax = await recorded(sales, await big_invoice(harness, sales, owner, client, admin_db), "1000")
    assert error_of(await act(finance.client, no_tax, "withholding-ref", withholding_ref="BP-11")) == (
        409,
        "NO_WITHHOLDING",
    )
    assert await client_events(
        admin_db, "client_payment", payment["id"], "client.payment.withholding_ref_added"
    ) == [("client.payment.withholding_ref_added", finance.user.id, {"with_proof": True})]


async def test_a_slip_file_recorded_without_its_number_still_gets_the_number(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    slip = await upload_proof(sales, "WITHHOLDING_PROOF")
    payment = await recorded(
        sales,
        await big_invoice(harness, sales, owner, client, admin_db),
        "9800000",
        "200000",
        withholding_proof_file_id=slip["id"],
    )
    await verified(finance.client, payment, "TRF-FILE-ONLY")

    response = await act(finance.client, payment, "withholding-ref", withholding_ref="BP-21")
    assert response.status_code == 200, response.text
    added = response.json()
    assert (added["withholding_ref"], added["withholding_proof"]["id"]) == ("BP-21", slip["id"])

    second_slip = await upload_proof(sales, "WITHHOLDING_PROOF")
    other = await recorded(
        sales,
        await big_invoice(harness, sales, owner, client, admin_db),
        "9800000",
        "200000",
        withholding_proof_file_id=second_slip["id"],
    )
    replacement = await upload_proof(finance, "WITHHOLDING_PROOF")
    assert error_of(
        await act(
            finance.client,
            other,
            "withholding-ref",
            withholding_ref="BP-22",
            withholding_proof_file_id=replacement["id"],
        )
    ) == (409, "WITHHOLDING_PROOF_SET")


async def test_finance_lists_the_withholding_slips_still_missing(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    slip_later = await recorded(
        sales, await big_invoice(harness, sales, owner, client, admin_db), "9800000", "200000"
    )
    no_tax = await recorded(sales, await big_invoice(harness, sales, owner, client, admin_db), "1000")
    with_slip = await recorded(
        sales,
        await big_invoice(harness, sales, owner, client, admin_db),
        "9800000",
        "200000",
        withholding_ref="BP-1",
    )
    for number, payment in enumerate((slip_later, no_tax, with_slip)):
        await verified(finance.client, payment, f"TRF-{number}")

    async def missing() -> list[str]:
        response = await finance.client.get(
            "/api/v1/client-payments", params={"status": "VERIFIED", "withholding_ref_missing": "true"}
        )
        assert response.status_code == 200, response.text
        return [item["id"] for item in response.json()["items"]]

    assert await missing() == [slip_later["id"]]
    response = await act(finance.client, slip_later, "withholding-ref", withholding_ref="BP-9")
    assert response.status_code == 200, response.text
    assert await missing() == []


# ---------------------------------------------------------------------- verification
async def test_another_person_verifies_with_a_step_up(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    invoice, _ = await dp_invoice(harness, sales, owner, client)
    by_sales = await recorded(sales, invoice["id"], "400000")

    assert error_of(await verify(sales.client, by_sales)) == (403, "PERMISSION_DENIED")
    assert await last_denial(admin_db, sales.user.id) == (
        "permission_denied",
        "client.payment.verify",
        "clients.payments.verify",
    )
    assert error_of(await verify(await stale(harness, finance), by_sales)) == (401, "STEP_UP_REQUIRED")
    assert field_errors(await verify(finance.client, by_sales, "  ")) == [("bank_reference", "too_short")]
    assert field_errors(await verify(finance.client, by_sales, "x" * 101)) == [("bank_reference", "too_long")]
    assert (await verified(finance.client, by_sales))["status"] == "VERIFIED"
    assert error_of(await verify(finance.client, by_sales, "TRF-0002")) == (409, "PAYMENT_NOT_PENDING")

    by_finance = await recorded(finance, invoice["id"], "300000")
    assert error_of(await verify(finance.client, by_finance, "TRF-0003")) == (409, "SELF_APPROVAL")
    assert (await last_denial(admin_db, finance.user.id))[:2] == (
        "self_approval_forbidden",
        "client.payment.verify",
    )
    assert (await finance.client.get(f"{PAYMENTS}/{by_finance['id']}")).json()[
        "status"
    ] == "PENDING_VERIFICATION"

    by_owner = await recorded(owner, invoice["id"], "200000")
    assert (await verified(owner.client, by_owner, "TRF-0004"))["status"] == "VERIFIED"
    events = await client_events(admin_db, "client_payment", by_owner["id"], "client.payment.verified")
    assert [(actor, meta["own_request"]) for _, actor, meta in events] == [(owner.user.id, True)]


async def test_a_rejected_payment_counts_for_nothing(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    invoice, _ = await dp_invoice(harness, sales, owner, client)
    payment = await recorded(sales, invoice["id"], "1462500")

    assert error_of(await act(sales.client, payment, "reject", reason="Tidak ada di mutasi")) == (
        403,
        "PERMISSION_DENIED",
    )
    assert field_errors(await act(finance.client, payment, "reject", reason="")) == [("reason", "too_short")]
    # Rejecting is the other outcome of verification: it needs a fresh MFA too (Global Constraints).
    assert error_of(
        await act(await stale(harness, finance), payment, "reject", reason="Tidak ada di mutasi")
    ) == (401, "STEP_UP_REQUIRED")
    response = await act(finance.client, payment, "reject", reason="Tidak ada di mutasi")
    assert response.status_code == 200, response.text
    rejected = response.json()
    assert (rejected["status"], rejected["reject_reason"], rejected["rejected_by"]["id"]) == (
        "REJECTED",
        "Tidak ada di mutasi",
        str(finance.user.id),
    )
    assert error_of(await act(finance.client, payment, "reject", reason="Lagi")) == (
        409,
        "PAYMENT_NOT_PENDING",
    )
    assert error_of(await verify(finance.client, payment)) == (409, "PAYMENT_NOT_PENDING")
    assert (await invoice_of(sales.client, invoice["id"]))["payment_status"] == "UNPAID"
    assert [
        action
        for action, _, _ in await client_events(
            admin_db, "client_payment", payment["id"], "client.payment.rejected"
        )
    ] == ["client.payment.rejected"]


# Both verifications wait to read the payment, then go on together: only the lock under test keeps the second
# from judging before the first is committed.
_HOLD_PAYMENTS = "LOCK TABLE app.client_payments IN ACCESS EXCLUSIVE MODE"


async def test_two_verifications_cannot_pay_more_than_the_invoice(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    test_database: TestDatabase,
) -> None:
    """Each payment pays the whole DP; verified at the same time, the invoice lock lets one through."""
    invoice, _ = await dp_invoice(harness, sales, owner, client)
    first = await recorded(sales, invoice["id"], "1462500")
    second = await recorded(sales, invoice["id"], "1462500")

    responses = await released_together(
        test_database.admin_url,
        admin_db,
        _HOLD_PAYMENTS,
        [],
        [verify(finance.client, first, "TRF-A"), verify(owner.client, second, "TRF-B")],
    )
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert [error_of(response) for response in responses if response.status_code == 409] == [
        (409, "OVERPAYMENT")
    ]
    paid = await invoice_of(sales.client, invoice["id"])
    assert (paid["paid_amount"], paid["payment_status"]) == ("1462500", "PAID")


async def test_a_bank_reference_is_used_once_unless_acknowledged(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    """Review Focus 1: the same bank transfer verified for two payments counts the money twice."""
    quote, _ = await accepted_project(harness, sales, owner, client)
    dp, final = await issue(sales.client, quote, "DP"), await issue(sales.client, quote, "FINAL")
    first = await recorded(sales, dp["id"], "1462500")
    second = await recorded(sales, final["id"], "1000000")
    await verified(finance.client, first, "TRF 0001")

    refused = await verify(finance.client, second, "trf0001")  # case and spaces do not make another transfer
    assert error_of(refused) == (409, "DUPLICATE_BANK_REFERENCE")
    assert refused.json()["details"] == {"invoice_numbers": [dp["number"]]}

    response = await verify(finance.client, second, "trf0001", acknowledge=True)
    assert response.status_code == 200, response.text
    assert response.json()["duplicate_reference_acknowledged"] is True
    events = await client_events(admin_db, "client_payment", second["id"], "client.payment.verified")
    assert [meta["duplicate_reference"] for _, _, meta in events] == [True]


async def test_one_bank_transfer_verified_twice_at_once_is_refused_once(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
    test_database: TestDatabase,
) -> None:
    """Two invoices, one transfer: verified at the same time, the advisory lock on the reference serialises
    them and the second sees the first."""
    quote, _ = await accepted_project(harness, sales, owner, client)
    dp, final = await issue(sales.client, quote, "DP"), await issue(sales.client, quote, "FINAL")
    first = await recorded(sales, dp["id"], "1462500")
    second = await recorded(sales, final["id"], "1000000")

    responses = await released_together(
        test_database.admin_url,
        admin_db,
        _HOLD_PAYMENTS,
        [],
        [verify(finance.client, first, "TRF SAMA 01"), verify(owner.client, second, "trfsama01")],
    )
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert [error_of(response) for response in responses if response.status_code == 409] == [
        (409, "DUPLICATE_BANK_REFERENCE")
    ]


# ---------------------------------------------------------------------- reversal
async def test_reversal_by_another_person_voids_the_receipt(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    invoice, project = await dp_invoice(harness, sales, owner, client)
    payment = await recorded(sales, invoice["id"], "1462500")
    done = await verified(finance.client, payment)
    receipt = done["receipt"]
    assert (await owner.client.get(f"{CLIENT_PROJECTS}/{project['id']}")).json()["money"]["dp_paid"] is True

    assert error_of(await act(sales.client, payment, "reverse", reason="Dana ditarik")) == (
        403,
        "PERMISSION_DENIED",
    )
    assert error_of(await act(finance.client, payment, "reverse", reason="Dana ditarik")) == (
        409,
        "SELF_APPROVAL",
    )
    assert (await last_denial(admin_db, finance.user.id))[:2] == (
        "self_approval_forbidden",
        "client.payment.reverse",
    )
    stale_owner = await stale(harness, owner)
    assert error_of(
        await stale_owner.post(f"{PAYMENTS}/{payment['id']}/reverse", json={"reason": "Dana ditarik"})
    ) == (
        401,
        "STEP_UP_REQUIRED",
    )
    assert field_errors(await act(owner.client, payment, "reverse", reason=" ")) == [("reason", "too_short")]

    response = await act(owner.client, payment, "reverse", reason="Dana ditarik bank")
    assert response.status_code == 200, response.text
    reversed_ = response.json()
    assert (reversed_["status"], reversed_["reverse_reason"], reversed_["reversed_by"]["id"]) == (
        "REVERSED",
        "Dana ditarik bank",
        str(owner.user.id),
    )
    assert reversed_["receipt"] == {"id": receipt["id"], "number": receipt["number"], "status": "VOID"}
    unpaid = await invoice_of(sales.client, invoice["id"])
    assert (unpaid["payment_status"], unpaid["outstanding"]) == ("UNPAID", "1462500")
    # The project's money gate (Task 8) reads verified payments only: production and delivery wait again.
    assert (await owner.client.get(f"{CLIENT_PROJECTS}/{project['id']}")).json()["money"]["dp_paid"] is False
    assert error_of(await act(owner.client, payment, "reverse", reason="Lagi")) == (
        409,
        "PAYMENT_NOT_VERIFIED",
    )

    row = await receipt_row(admin_db, payment["id"])
    assert row is not None
    assert (row["status"], row["number"], row["voided_by"]) == ("VOID", receipt["number"], owner.user.id)
    assert await client_events(admin_db, "client_receipt", receipt["id"], "client.receipt.voided") == [
        ("client.receipt.voided", owner.user.id, {"number": receipt["number"], "payment_id": payment["id"]})
    ]
    events = await client_events(admin_db, "client_payment", payment["id"], "client.payment.reversed")
    assert [(actor, meta["step_up"], meta["own_request"]) for _, actor, meta in events] == [
        (owner.user.id, True, False)
    ]

    again = await recorded(sales, invoice["id"], "1462500")
    year = jakarta_today(harness.clock).year
    assert (await verified(finance.client, again, "TRF-0009"))["receipt"]["number"] == f"KWT/{year}/0002"


# ---------------------------------------------------------------------- proofs
async def test_a_proof_that_is_being_removed_is_not_linked(
    harness: Harness,
    sales: Member,
    owner: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    """The media worker removes a proof nobody used in a week; a payment at that moment waits for it."""
    invoice_id = await big_invoice(harness, sales, owner, client, admin_db)
    proof = await upload_proof(sales)
    file = uuid.UUID(proof["id"])
    await admin_db.execute(
        "UPDATE app.client_document_files SET scan_status = 'CLEAN', scanned_at = now() WHERE id = $1", file
    )
    async with admin_db.transaction():
        await admin_db.execute("SELECT 1 FROM app.client_document_files WHERE id = $1 FOR UPDATE", file)
        payment = asyncio.create_task(
            record(sales, invoice_id, "9800000", "0", payment_proof_file_id=proof["id"])
        )
        await asyncio.sleep(0.5)
        assert not payment.done()
        await admin_db.execute(
            "UPDATE app.client_document_files SET scan_status = 'PURGED' WHERE id = $1", file
        )
    assert error_of(await payment) == (409, "PROOF_NOT_CLEAN")


async def test_proofs_are_linked_by_the_person_who_sent_them(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    invoice_id = await big_invoice(harness, sales, owner, client, admin_db)
    transfer = await upload_proof(sales)
    slip = await upload_proof(sales, "WITHHOLDING_PROOF")

    assert field_errors(
        await record(sales, invoice_id, "9800000", "200000", payment_proof_file_id=slip["id"])
    ) == [("payment_proof_file_id", "wrong_purpose")]
    assert field_errors(await record(sales, invoice_id, "1000", withholding_proof_file_id=slip["id"])) == [
        ("withholding_proof_file_id", "no_withholding")
    ]
    finance_proof = await upload_proof(finance)
    assert field_errors(
        await record(sales, invoice_id, "1000", payment_proof_file_id=finance_proof["id"])
    ) == [("payment_proof_file_id", "not_found")]
    assert field_errors(await record(sales, invoice_id, "1000", payment_proof_file_id=str(uuid.uuid4()))) == [
        ("payment_proof_file_id", "not_found")
    ]
    infected = await upload_proof(sales)
    await admin_db.execute(
        "UPDATE app.client_document_files SET scan_status = 'INFECTED', scanned_at = now() WHERE id = $1",
        uuid.UUID(infected["id"]),
    )
    assert error_of(await record(sales, invoice_id, "1000", payment_proof_file_id=infected["id"])) == (
        409,
        "PROOF_NOT_CLEAN",
    )

    payment = await recorded(
        sales,
        invoice_id,
        "9800000",
        "200000",
        payment_proof_file_id=transfer["id"],
        withholding_proof_file_id=slip["id"],
    )
    assert payment["payment_proof"] == {
        "id": transfer["id"],
        "purpose": "PAYMENT_PROOF",
        "mime_type": "application/pdf",
        "scan_status": "SCANNING",
    }
    assert payment["withholding_proof"]["id"] == slip["id"]
    # Verification rests on the bank statement: a proof still being scanned does not hold it up.
    assert (await verified(finance.client, payment))["status"] == "VERIFIED"


# ---------------------------------------------------------------------- reading
async def test_who_reads_payments_and_receipts(
    harness: Harness,
    sales: Member,
    owner: Member,
    finance: Member,
    creative: Member,
    outsider: Member,
    client: dict[str, Any],
    admin_db: asyncpg.Connection,
) -> None:
    invoice, _ = await dp_invoice(harness, sales, owner, client)
    first = await recorded(sales, invoice["id"], "462500")
    second = await recorded(sales, invoice["id"], "1000000")
    done = await verified(finance.client, second)
    receipt_id = done["receipt"]["id"]

    for reader in (sales, finance, owner):
        listed = (await reader.client.get(PAYMENTS, params={"invoice_id": invoice["id"]})).json()
        assert [item["id"] for item in listed["items"]] == [second["id"], first["id"]]  # newest first
        assert (await reader.client.get(f"{PAYMENTS}/{first['id']}")).json()[
            "status"
        ] == "PENDING_VERIFICATION"
        receipts = (await reader.client.get(RECEIPTS)).json()["items"]
        assert [item["id"] for item in receipts] == [receipt_id]

    pending = (await sales.client.get(PAYMENTS, params={"status": "PENDING_VERIFICATION"})).json()["items"]
    assert [item["id"] for item in pending] == [first["id"]]
    page = (await sales.client.get(PAYMENTS, params={"limit": 1})).json()
    rest = (await sales.client.get(PAYMENTS, params={"limit": 1, "cursor": page["next_cursor"]})).json()
    assert [item["id"] for item in page["items"] + rest["items"]] == [second["id"], first["id"]]

    pdf = await finance.client.get(f"{RECEIPTS}/{receipt_id}/pdf")
    assert pdf.status_code == 200, pdf.text
    row = await receipt_row(admin_db, second["id"])
    assert row is not None
    assert pdf.content == row["content"]
    assert pdf.headers["content-type"] == "application/pdf"
    assert (
        pdf.headers["content-disposition"] == f'attachment; filename="{row["number"].replace("/", "-")}.pdf"'
    )
    assert (pdf.headers["x-content-type-options"], pdf.headers["cache-control"]) == ("nosniff", "no-store")

    for path in (PAYMENTS, f"{PAYMENTS}/{first['id']}", RECEIPTS, f"{RECEIPTS}/{receipt_id}/pdf"):
        assert error_of(await creative.client.get(path)) == (403, "PERMISSION_DENIED"), path
    assert await last_denial(admin_db, creative.user.id) == (
        "permission_denied",
        "client.receipt.pdf",
        "clients.invoices.read",
    )
    assert error_of(await record(creative, invoice["id"], "1000")) == (403, "PERMISSION_DENIED")
    assert (await outsider.client.get(PAYMENTS)).json()["items"] == []
    assert (await outsider.client.get(RECEIPTS)).json()["items"] == []
    assert error_of(await outsider.client.get(f"{PAYMENTS}/{first['id']}")) == (404, "NOT_FOUND")
    assert error_of(await outsider.client.get(f"{RECEIPTS}/{receipt_id}/pdf")) == (404, "NOT_FOUND")
    assert error_of(await verify(outsider.client, first)) == (404, "NOT_FOUND")
    assert error_of(await record(outsider, invoice["id"], "1000")) == (404, "NOT_FOUND")
